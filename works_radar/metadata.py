"""Inspect public share documents. No credentials, private endpoints or URL rewriting."""

import contextlib
import http.client
import json
import re
import time
from html.parser import HTMLParser

from .links import AGENT, SourceError, parts, require_author, work_url

MAX_HTML = 3_500_000


class PublicDocument(HTMLParser):
    def __init__(self):
        super().__init__()
        self.field = ""
        self.title = ""
        self.state = None

    def handle_starttag(self, tag, attrs):
        if tag in ("title", "script"):
            self.field = tag

    def handle_endtag(self, tag):
        if tag == self.field:
            self.field = ""

    def handle_data(self, data):
        if self.field == "title":
            self.title += data
        if self.field == "script" and self.state is None:
            start = re.match(r"\s*window\._ROUTER_DATA\s*=\s*", data)
            if start:
                try:
                    self.state, _ = json.JSONDecoder().raw_decode(data, start.end())
                except (ValueError, RecursionError):
                    raise SourceError("format_changed") from None


def public_item(html, key, item_id, handle=None):
    require_author(key)
    work_url(item_id)
    doc = PublicDocument()
    doc.feed(html)
    if re.search("登录|验证|风险|受限|频繁", doc.title):
        raise SourceError("verification_required")
    if not isinstance(doc.state, dict):
        raise SourceError("detail_unavailable")
    loaders = doc.state.get("loaderData")
    if not isinstance(loaders, dict):
        raise SourceError("detail_unavailable")
    matches = []
    for value in loaders.values():
        if not isinstance(value, dict):
            continue
        result = value.get("videoInfoRes")
        if not isinstance(result, dict) or result.get("status_code") != 0:
            continue
        matches += [
            x
            for x in result.get("item_list") or []
            if isinstance(x, dict) and str(x.get("aweme_id")) == item_id
        ]
    if len(matches) != 1:
        raise SourceError("detail_unavailable")
    row = matches[0]
    if any(
        (row.get("risk_infos") or {}).get(k)
        for k in ("warn", "risk_sink", "disagree", "risk_code", "sink", "vote")
    ):
        raise SourceError("verification_required")
    author = row.get("author") or {}
    uid = author.get("sec_uid") or ""
    name = author.get("unique_id") or ""
    if uid and uid != key or handle and name and handle != name:
        raise SourceError("wrong_author")
    if uid != key and not (handle and name == handle):
        raise SourceError("unconfirmed_author")
    stamp = row.get("create_time")
    if type(stamp) is not int or not (0 < stamp < time.time() + 300):
        stamp = None
    meta = {
        "id": item_id,
        "author": key,
        "handle": name,
        "nickname": author.get("nickname", ""),
        "title": str(row.get("desc") or "")[:30000],
        "published": stamp,
        "kind": "note" if row.get("images") else "video",
        "proof": "detail_id" if uid == key else "detail_handle",
    }
    # Only return the original playback location to the in-memory media worker.
    available = ((row.get("video") or {}).get("play_addr") or {}).get("url_list") or []
    return meta, (available[0] if available and isinstance(available[0], str) else "")


@contextlib.contextmanager
def request(url, *, media=False):
    p = parts(url)
    if media:
        allowed = (p.hostname == "aweme.snssdk.com" and p.path.startswith("/aweme/v1/playwm/")) or (
            re.fullmatch(r"v[0-9]+(?:-[a-z0-9]+)*\.(?:douyinvod|zjcdn)\.com", p.hostname)
        )
    else:
        allowed = p.hostname == "www.iesdouyin.com" and re.fullmatch(r"/share/video/\d{16,22}/", p.path)
    if not allowed:
        raise SourceError("unexpected_destination")
    conn = http.client.HTTPSConnection(p.hostname, timeout=30 if media else 16)
    try:
        conn.request(
            "GET",
            p.path + ("?" + p.query if p.query else ""),
            headers={"User-Agent": AGENT, "Accept": "video/mp4" if media else "text/html"},
        )
        with conn.getresponse() as response:
            if response.status in (401, 403, 412, 418, 429, 451):
                raise SourceError("verification_required")
            yield response
    except (http.client.HTTPException, OSError, UnicodeError) as exc:
        raise SourceError("network_error") from exc
    finally:
        conn.close()


def fetch_item(key, item_id, handle=None):
    require_author(key)
    work_url(item_id)
    with request("https://www.iesdouyin.com/share/video/" + item_id + "/") as response:
        if response.status != 200 or response.headers.get_content_type() != "text/html":
            raise SourceError("detail_unavailable")
        body = response.read(MAX_HTML + 1)
        if len(body) > MAX_HTML:
            raise SourceError("document_too_large")
    return public_item(body.decode("utf-8", "replace"), key, item_id, handle)
