"""Small, strict data boundary shared by the page reader and authorised feeds."""

import contextlib
import hashlib
import json
import os
import re
import time
from pathlib import Path

from .links import SourceError, work_url

MODES = ("text", "text_video")
SOURCES = ("mobile", "desktop", "inbox", "feed")
HARD_STOPS = {
    "verification_required",
    "wrong_author",
    "unconfirmed_author",
    "page_error",
    "format_changed",
    "unmatched_grid",
    "window_narrowed",
    "empty_grid",
    "bad_input",
    "invalid_page",
    "browser_missing",
    "browser_start",
    "cursor_cycle",
    "duplicate_page",
    "unexpected_destination",
    "unsupported_feed",
    "feed_denied",
    "conflicting_item",
    "count_changed",
    "source_changed",
    "signature_invalid",
    "author_required",
}
PROOF = ("detail_id", "detail_handle", "card_author", "profile_grid", "authorized_feed", "import")
ALLOWED_TRANSCRIPTS = ("subtitle", "transcript", "asr", "manual")
HANDLE = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")
CURSOR = re.compile(r"[a-zA-Z0-9_.:+/=-]{1,512}\Z")


def now_s():
    return int(time.time())


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(dump(value).encode("utf-8")).hexdigest()


def string(value, limit, *, multiline=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or any(ord(c) < 32 and (not multiline or c not in "\t\n\r") for c in value)
    ):
        raise SourceError("invalid_page")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SourceError("invalid_page") from None
    return value.strip()


def normal_item(row, key, now, *, require_owner=False):
    if not isinstance(row, dict):
        raise SourceError("invalid_page")
    if row.get("author", key) != key or require_owner and row.get("author") != key:
        raise SourceError("wrong_author")
    wid, kind = row.get("id"), row.get("kind", "video")
    try:
        work_url(wid, kind)
    except ValueError:
        raise SourceError("invalid_page") from None
    published = row.get("published")
    if published is not None and (type(published) is not int or published <= 0 or published > now + 300):
        raise SourceError("invalid_page")
    pinned = row.get("pinned", False)
    if type(pinned) is not bool:
        raise SourceError("invalid_page")
    title = string(row.get("title", ""), 30000, multiline=True)
    transcript = string(row.get("transcript", ""), 500000, multiline=True)
    source = row.get("transcript_source", "") if transcript else ""
    if transcript and source not in ALLOWED_TRANSCRIPTS:
        raise SourceError("invalid_page")
    proof = row.get("proof", "authorized_feed" if require_owner else "import")
    if proof not in PROOF:
        raise SourceError("invalid_page")
    return dict(
        id=wid,
        kind=kind,
        title=title,
        published=published,
        pinned=pinned,
        transcript=transcript,
        transcript_source=source,
        proof=proof,
    )


def check_page(page, key, expected="", *, strict=False):
    if not isinstance(page, dict):
        raise SourceError("invalid_page")
    if page.get("author", key) != key or strict and page.get("author") != key:
        raise SourceError("wrong_author")
    handle = page.get("handle", "")
    if handle and (not isinstance(handle, str) or not HANDLE.fullmatch(handle)):
        raise SourceError("invalid_page")
    if expected and handle and expected != handle:
        raise SourceError("wrong_author")
    if "items" not in page or not isinstance(page["items"], list) or len(page["items"]) > 10000:
        raise SourceError("invalid_page")
    count = page.get("displayed")
    if count is not None and (type(count) is not int or not 0 <= count <= 100000000):
        raise SourceError("invalid_page")
    if type(page.get("end", False)) is not bool:
        raise SourceError("invalid_page")
    cursor = page.get("next")
    if cursor is not None and (not isinstance(cursor, str) or not CURSOR.fullmatch(cursor)):
        raise SourceError("invalid_page")
    if page.get("end") and cursor is not None:
        raise SourceError("invalid_page")
    if page.get("scope", "history") not in ("history", "window", "count"):
        raise SourceError("invalid_page")
    return handle, string(page.get("nickname", ""), 160), count, cursor


@contextlib.contextmanager
def exclusive(path):
    """A crash automatically releases the writer lock. Reads keep using WAL."""
    path = Path(path)
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                if path.stat().st_size == 0:
                    stream.write(b".")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SourceError("busy") from None
        yield
