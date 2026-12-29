"""A rendered public page, a local authorised snapshot, or an administrator-selected feed."""

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

from .links import SourceError, parts, require_author
from .model import CURSOR, check_page, digest, normal_item, now_s

MAX_DOC = 12 * 1024 * 1024


def decode(buf):
    if not buf or len(buf) > MAX_DOC:
        raise SourceError("invalid_page")
    try:
        obj = json.loads(buf)
    except (TypeError, UnicodeError, ValueError, RecursionError):
        raise SourceError("format_changed") from None
    if not isinstance(obj, dict):
        raise SourceError("invalid_page")
    return obj


def read_file(path):
    with Path(path).open("rb") as fp:
        return decode(fp.read(MAX_DOC + 1))


def pages_from_document(doc, key):
    """An import must explicitly identify the owner on its envelope and every item."""
    if doc.get("author") != key:
        raise SourceError("wrong_author")
    if not isinstance(doc.get("pages"), list) or not doc["pages"]:
        raise SourceError("invalid_page")
    incoming = None
    for idx, page in enumerate(doc["pages"]):
        if not isinstance(page, dict):
            raise SourceError("invalid_page")
        if page.get("cursor", incoming) != incoming:
            raise SourceError("source_changed")
        incoming = page.get("next")
        if page.get("scope", "history") != "history" and len(doc["pages"]) != 1:
            raise SourceError("invalid_page")
        if page.get("end") and idx != len(doc["pages"]) - 1:
            raise SourceError("invalid_page")
        data = {k: doc[k] for k in ("author", "handle", "nickname", "displayed") if k in doc}
        data.update(page)
        if doc.get("displayed") is not None and data.get("displayed") != doc["displayed"]:
            raise SourceError("count_changed")
        yield data


def inbox_pages(archive, document, key, cursor):
    """Before resuming a local snapshot, verify the whole prefix held at the checkpoint."""
    pages = pages_from_document(document, key)
    if cursor is not None:
        previous = archive.db.execute(
            """SELECT p.following,p.proof,r.displayed,r.handle FROM pages p JOIN runs r ON r.id=p.run
               WHERE p.run=(SELECT max(id) FROM runs WHERE owner=?) ORDER BY p.idx""",
            (key,),
        )
        following = None
        for expected in previous:
            page = next(pages, None)
            if not page:
                raise SourceError("source_changed")
            _, _, count, following = check_page(page, key, expected["handle"], strict=True)
            if (
                following != expected["following"]
                or page.get("scope", "history") != "history"
                or count is not None
                and count != expected["displayed"]
            ):
                raise SourceError("source_changed")
            rows = [normal_item(x, key, now_s(), require_owner=True) for x in page["items"]]
            for row in rows:
                row["proof"] = "authorized_feed"
            if digest(rows) != expected["proof"]:
                raise SourceError("source_changed")
        if following != cursor:
            raise SourceError("source_changed")
    yield from pages


def browser_page(key, mode):
    require_author(key)
    node = shutil.which("node")
    if not node or mode not in ("mobile", "desktop"):
        raise SourceError("browser_missing")
    # Keep administrator credentials, proxies with passwords and service tokens out of child processes.
    allowed = {
        "PATH",
        "HOME",
        "LANG",
        "SYSTEMROOT",
        "LOCALAPPDATA",
        "NODE_PATH",
        "PLAYWRIGHT_BROWSERS_PATH",
        "TMP",
        "TEMP",
        "TMPDIR",
        "RADAR_CHROME",
        "RADAR_SCROLLS",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    try:
        with tempfile.TemporaryDirectory(prefix="radar-page-") as temp:
            with tempfile.TemporaryFile() as output:
                res = subprocess.run(
                    [node, str(Path(__file__).with_name("browser.cjs")), key, mode],
                    env=env,
                    cwd=temp,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    timeout=390,
                )
                output.seek(0)
                buf = output.read(MAX_DOC + 1)
    except (OSError, subprocess.TimeoutExpired):
        raise SourceError("browser_timeout") from None
    if not buf:
        raise SourceError("browser_start")
    result = decode(buf)
    if result.get("error") or res.returncode:
        reason = str(result.get("error", "page_error"))
        error = SourceError(reason if re.fullmatch(r"[a-z_]{1,40}", reason) else "page_error")
        diag = result.get("diagnostics") or {}
        error.diagnostics = {
            k: diag[k]
            for k in ("displayed", "rows", "batches", "cards")
            if type(diag.get(k)) is int and 0 <= diag[k] <= 100000000
        }
        raise error
    return result


def feed_pages(key, cursor=None):
    """The administrator configures one trusted HTTPS endpoint. No UI-supplied network targets."""
    require_author(key)
    try:
        endpoint = parts(os.environ.get("RADAR_FEED_URL", ""))
        if endpoint.query or endpoint.fragment or not endpoint.path.startswith("/"):
            raise ValueError
    except ValueError:
        raise SourceError("unsupported_feed") from None
    token = os.environ.get("RADAR_FEED_TOKEN", "")
    headers = {"Accept": "application/json", "User-Agent": "WorksRadar/0.1"}
    if token:
        if not re.fullmatch(r"[\x21-\x7e]{1,4096}", token):
            raise SourceError("unsupported_feed")
        headers["Authorization"] = "Bearer " + token
    for index in range(500):
        if cursor is not None and not CURSOR.fullmatch(cursor):
            raise SourceError("source_changed")
        connection = http.client.HTTPSConnection(endpoint.hostname, timeout=25)
        try:
            query = urlencode({"author": key, "cursor": cursor or ""})
            connection.request("GET", endpoint.path + "?" + query, headers=headers)
            with connection.getresponse() as response:
                if response.status in (401, 403, 429):
                    raise SourceError("feed_denied")
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    raise SourceError("feed_error")
                page = decode(response.read(MAX_DOC + 1))
        finally:
            connection.close()
        if page.get("author") != key:
            raise SourceError("wrong_author")
        if page.get("cursor", cursor) != cursor:
            raise SourceError("source_changed")
        yield page
        if page.get("end") or not page.get("next"):
            return
        cursor = page["next"]
        time.sleep(1)
    raise SourceError("page_limit")


def collect(archive, key, *, source=None, resume=False, due=None, reference=None):
    p = archive.profile(key)
    src = source or p["source"]
    if src in ("mobile", "desktop") and resume:
        raise ValueError("公开网页每次从最新作品开始核对")

    def reader(cursor):
        if src == "inbox":
            path = archive.root / "inbox" / (key + ".json")
            if path.resolve() != path or not path.is_file():
                raise SourceError("inbox_missing")
            yield from inbox_pages(archive, read_file(path), key, cursor)
        elif src == "feed":
            yield from feed_pages(key, cursor)
        else:
            yield browser_page(key, src)

    return archive.sync(
        key, reader, source=src, resume=resume, strict=True, reference=reference, lease_due=due
    )


def import_snapshot(archive, key, path, *, reference=None, resume=False, now=None):
    document = read_file(path)
    return archive.sync(
        key,
        lambda cursor: inbox_pages(archive, document, key, cursor),
        source="inbox",
        strict=True,
        resume=resume,
        reference=reference,
        now=now,
    )


def tick(archive, *, now=None, collector=collect):
    """Run at most one due profile. The sync lease is checked again after taking the lock."""
    now = now_s() if now is None else now
    row = archive.db.execute(
        """SELECT * FROM profiles WHERE paused='' AND next_due<=?
                           ORDER BY next_due,key LIMIT 1""",
        (now,),
    ).fetchone()
    if row is None:
        return None
    src = row["source"]
    if (
        row["weekly"]
        and src == "mobile"
        and row["last_good"]
        and now - (row["last_full"] or row["created"]) >= 604800
    ):
        last = archive.db.execute(
            "SELECT max(stamp) FROM runs WHERE owner=? AND source='desktop'", (row["key"],)
        ).fetchone()[0]
        if not last or now - last >= 604800:
            src = "desktop"
    return collector(archive, row["key"], source=src, due=row["next_due"])
