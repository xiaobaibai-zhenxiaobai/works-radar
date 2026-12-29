"""SQLite archive with staged page commits, explicit finish evidence and durable events."""

import json
import sqlite3
from pathlib import Path

from .links import SourceError, canonical, require_author, resolve, work_url
from .model import (
    HANDLE,
    HARD_STOPS,
    MODES,
    SOURCES,
    check_page,
    digest,
    dump,
    exclusive,
    normal_item,
    now_s,
    string,
)
from .reconcile import reconcile

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS profiles(
 key TEXT PRIMARY KEY, original TEXT NOT NULL, url TEXT NOT NULL,
 nickname TEXT NOT NULL, handle TEXT NOT NULL,
 mode TEXT NOT NULL CHECK(mode IN ('text','text_video')),
 source TEXT NOT NULL, interval_s INTEGER NOT NULL,
 created INTEGER NOT NULL, baseline INTEGER, last_good INTEGER, last_full INTEGER,
 next_due INTEGER NOT NULL, paused TEXT NOT NULL DEFAULT '', last_run INTEGER,
 media_paused TEXT NOT NULL DEFAULT '', consent INTEGER NOT NULL DEFAULT 0,
 previous_ids TEXT NOT NULL DEFAULT '[]', weekly INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY, owner TEXT NOT NULL REFERENCES profiles(key),
 stamp INTEGER NOT NULL, finished INTEGER, source TEXT NOT NULL,
 status TEXT NOT NULL, summary TEXT, continuation INTEGER,
 displayed INTEGER, handle TEXT NOT NULL DEFAULT '', nickname TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS by_run ON runs(owner,id DESC);
CREATE TABLE IF NOT EXISTS pages(
 run INTEGER REFERENCES runs(id), idx INTEGER, proof TEXT NOT NULL, incoming TEXT,
 following TEXT, ids TEXT NOT NULL, terminal INTEGER NOT NULL,
 PRIMARY KEY(run,idx));
CREATE TABLE IF NOT EXISTS staging(
 run INTEGER REFERENCES runs(id), id TEXT, data TEXT NOT NULL, PRIMARY KEY(run,id));
CREATE TABLE IF NOT EXISTS works(
 owner TEXT REFERENCES profiles(key), id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL,
 published INTEGER, pinned INTEGER, first_seen INTEGER, last_seen INTEGER,
 transcript TEXT NOT NULL DEFAULT '', transcript_source TEXT NOT NULL DEFAULT '',
 proof TEXT, content_hash TEXT, missing_streak INTEGER NOT NULL DEFAULT 0,
 classification TEXT NOT NULL, media TEXT NOT NULL DEFAULT '', media_hash TEXT NOT NULL DEFAULT '',
 media_bytes INTEGER NOT NULL DEFAULT 0, media_status TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(owner,id));
CREATE INDEX IF NOT EXISTS works_by_date ON works(owner,published DESC,id DESC);
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY, run INTEGER, owner TEXT NOT NULL, id TEXT NOT NULL,
 stamp INTEGER NOT NULL, event TEXT NOT NULL, UNIQUE(run,owner,id,event));
CREATE INDEX IF NOT EXISTS by_event ON events(owner,seq DESC);
CREATE TABLE IF NOT EXISTS segments(
 owner TEXT, id TEXT, parts TEXT NOT NULL, PRIMARY KEY(owner,id));
CREATE TABLE IF NOT EXISTS jobs(
 owner TEXT, id TEXT, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
 changed INTEGER NOT NULL, PRIMARY KEY(owner,id));
PRAGMA user_version=1;
"""


class Archive:
    def __init__(self, directory):
        self.root = Path(directory).expanduser().resolve()
        self.root.mkdir(exist_ok=True, parents=True, mode=0o700)
        self.db = sqlite3.connect(self.root / "archive.sqlite3", timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            self.close()
            raise ValueError("数据版本不兼容")
        if (
            version == 0
            or not self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='segments'"
            ).fetchone()
        ):
            self.db.executescript(SCHEMA)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    def add(
        self,
        url,
        mode="text",
        *,
        source="mobile",
        nickname="",
        handle="",
        interval=21600,
        consent=False,
        paused=False,
    ):
        if (
            mode not in MODES
            or source not in SOURCES
            or type(interval) is not int
            or not 900 <= interval <= 604800
        ):
            raise ValueError("无效的模式、来源或检查间隔")
        if handle and not HANDLE.fullmatch(handle):
            raise ValueError("抖音号格式错误")
        nickname = string(nickname, 160)
        key, original = resolve(url)
        with self.db:
            self.db.execute(
                """INSERT INTO profiles(key,original,url,nickname,handle,mode,source,
                 interval_s,created,next_due,consent,paused) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(key) DO NOTHING""",
                (
                    key,
                    original,
                    canonical(key),
                    nickname,
                    handle,
                    mode,
                    source,
                    interval,
                    now_s(),
                    now_s(),
                    int(bool(consent)),
                    "manual" if paused else "",
                ),
            )
        current = self.profile(key)
        if handle and current["handle"] and handle != current["handle"]:
            raise SourceError("wrong_author")
        return key

    def profile(self, key):
        row = self.db.execute("SELECT * FROM profiles WHERE key=?", (require_author(key),)).fetchone()
        if row is None:
            raise ValueError("找不到这个博主")
        return dict(row)

    def configure(
        self,
        key,
        *,
        mode=None,
        source=None,
        interval=None,
        consent=None,
        pause=None,
        media_pause=None,
        weekly=None,
    ):
        with exclusive(self.root / "sync.lock"), self.db:
            p = self.profile(key)
            if mode is not None:
                if mode not in MODES:
                    raise ValueError("无效保存模式")
                p["mode"] = mode
            if source is not None:
                if source not in SOURCES:
                    raise ValueError("无效来源")
                p["source"] = source
            if interval is not None:
                if type(interval) is not int or not 900 <= interval <= 604800:
                    raise ValueError("检查间隔须为 15 分钟至 7 天")
                p["interval_s"] = interval
                p["next_due"] = (p["last_good"] or now_s()) + interval
            if consent is not None:
                p["consent"] = int(bool(consent))
            if weekly is not None:
                p["weekly"] = int(bool(weekly))
            if pause is not None:
                p["paused"] = "manual" if pause else ""
                if not pause:
                    p["next_due"] = now_s()
            if media_pause is not None:
                p["media_paused"] = "manual" if media_pause else ""
            self.db.execute(
                """UPDATE profiles SET mode=:mode,source=:source,consent=:consent,
              paused=:paused,interval_s=:interval_s,next_due=:next_due,
              weekly=:weekly,media_paused=:media_paused WHERE key=:key""",
                p,
            )

    def profiles(self):
        result = []
        for row in self.db.execute("""SELECT p.*, (SELECT count(*) FROM works WHERE owner=p.key) AS saved,
             (SELECT count(*) FROM works WHERE owner=p.key AND transcript!='') AS transcripts,
             (SELECT count(*) FROM works WHERE owner=p.key AND media!='') AS videos,
             (SELECT coalesce(sum(media_bytes),0) FROM works WHERE owner=p.key) AS video_bytes,
             (SELECT count(*) FROM works WHERE owner=p.key AND missing_streak>=2) AS missing,
             (SELECT count(*) FROM jobs WHERE owner=p.key AND state!='done') AS queued,
             r.summary AS summary FROM profiles p LEFT JOIN runs r ON p.last_run=r.id ORDER BY p.created,p.key"""):
            p = dict(row)
            p.pop("previous_ids")
            p["summary"] = json.loads(p["summary"] or "{}")
            result.append(p)
        return result

    def iter_items(self, key, *, q="", limit=None, offset=0, scope="all", after=0):
        self.profile(key)
        sql = "SELECT * FROM works WHERE owner=?"
        params = [key]
        if scope not in ("all", "updates", "new", "unknown", "backfill", "changed"):
            raise ValueError("无效的导出范围")
        if type(after) is not int or not 0 <= after <= 2**63 - 1 or scope == "all" and after:
            raise ValueError("事件序号需要与增量范围一起使用")
        if scope != "all":
            # Only first discoveries consume an updates cursor. A later date confirmation is a
            # separate event, but it must not make the same link look newly discovered twice.
            params.append(key)
            selector = "e.event=? AND e.seq>?"
            if scope == "updates":
                selector = """e.event IN ('unknown','new','backfill') GROUP BY e.id HAVING MIN(e.seq)>?"""
                params.append(after)
            else:
                if scope == "unknown":
                    sql += " AND classification='unknown'"
                params.extend([scope, after])
            sql += " AND id IN (SELECT e.id FROM events e WHERE e.owner=? AND " + selector + ")"
        if q:
            sql += " AND (instr(title,?)>0 OR instr(transcript,?)>0 OR instr(id,?)>0)"
            params.extend([q] * 3)
        sql += " ORDER BY COALESCE(published,0) DESC,id DESC"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        for row in self.db.execute(sql, params):
            item = dict(row)
            item["url"] = work_url(item["id"], item["kind"])
            item["pinned"] = bool(item["pinned"])
            yield item

    def items(self, key, **kw):
        return list(self.iter_items(key, **kw))

    def events(self, key, *, after=0, limit=200):
        self.profile(key)
        return [
            {**dict(x), "url": work_url(x["id"], x["kind"])}
            for x in self.db.execute(
                """SELECT e.*,w.kind,w.title,w.published
           FROM events e JOIN works w USING(owner,id) WHERE e.owner=? AND e.seq>?
           ORDER BY e.seq ASC LIMIT ?""",
                (key, after, limit),
            )
        ]

    def reports(self, key, limit=20):
        self.profile(key)
        for row in self.db.execute(
            "SELECT * FROM runs WHERE owner=? ORDER BY id DESC LIMIT ?", (key, limit)
        ):
            yield (
                json.loads(row["summary"])
                if row["summary"]
                else {
                    "run": row["id"],
                    "stamp": row["stamp"],
                    "status": row["status"],
                    "source": row["source"],
                }
            )

    def evidence(self, key, run):
        row = self.db.execute(
            "SELECT summary FROM runs WHERE owner=? AND id=?", (require_author(key), run)
        ).fetchone()
        if row is None:
            raise ValueError("核验批次不存在")
        return {
            "report": json.loads(row[0] or "{}"),
            "pages": [
                {
                    "index": v["idx"],
                    "ids": json.loads(v["ids"]),
                    "sha256": v["proof"],
                    "end": bool(v["terminal"]),
                    "cursor_hash": digest(v["following"]) if v["following"] else None,
                }
                for v in self.db.execute("SELECT * FROM pages WHERE run=? ORDER BY idx", (run,))
            ],
        }

    def checkpoint(self, key):
        self.profile(key)
        row = self.db.execute(
            """SELECT r.id,r.source,r.status,r.stamp,p.following,p.idx
              FROM runs r JOIN pages p ON p.run=r.id WHERE r.owner=? AND
              r.id=(SELECT MAX(id) FROM runs WHERE owner=?) ORDER BY p.idx DESC LIMIT 1""",
            (key, key),
        ).fetchone()
        if row and row["status"] in ("running", "incomplete") and row["following"]:
            return dict(row)
        return None

    def _continuity(self, profile, run, ids, displayed):
        """Compute ordered overlap against the previous accepted observation, ignoring known pins."""
        result = {"uninterrupted": 0, "unpinned_overlap": 0, "window_narrowed": False, "unseen_growth": 0}
        if not profile["last_good"]:
            return result
        prev = next(
            (
                r
                for r in self.db.execute(
                    """SELECT id,summary,source,displayed FROM runs WHERE owner=? AND stamp=? AND id<?
                   ORDER BY id DESC""",
                    (profile["key"], profile["last_good"], run),
                )
                if json.loads(r["summary"] or "{}").get("committed")
            ),
            None,
        )
        if prev is None:
            return result
        previous = list(
            dict.fromkeys(
                wid
                for page in self.db.execute("SELECT ids FROM pages WHERE run=? ORDER BY idx", (prev["id"],))
                for wid in json.loads(page[0])
            )
        )
        current = list(dict.fromkeys(ids))
        prior = json.loads(prev["summary"])
        source = self.db.execute("SELECT source FROM runs WHERE id=?", (run,)).fetchone()[0]
        if prev["source"] == source and prior.get("scope") == "window":
            result["window_narrowed"] = len(current) < len(previous) and (
                displayed is None or displayed > len(current)
            )
            if displayed is not None and prev["displayed"] is not None:
                result["unseen_growth"] = max(
                    0, displayed - prev["displayed"] - len(set(current) - set(previous))
                )
        pins = {
            x[0]
            for x in self.db.execute("SELECT id FROM works WHERE owner=? AND pinned=1", (profile["key"],))
        }
        pins.update(
            x[0]
            for x in self.db.execute("SELECT id,data FROM staging WHERE run=?", (run,))
            if json.loads(x[1])["pinned"]
        )
        positions = {wid: i for i, wid in enumerate(w for w in previous if w not in pins)}
        last, consecutive = None, 0
        for wid in current:
            if wid in pins:
                continue
            pos = positions.get(wid)
            if pos is None:
                last, consecutive = None, 0
                continue
            result["unpinned_overlap"] += 1
            consecutive = consecutive + 1 if last is not None and last + 1 == pos else 1
            result["uninterrupted"] = max(consecutive, result["uninterrupted"])
            last = pos
        return result

    def sync(
        self,
        key,
        pages,
        *,
        now=None,
        reference=None,
        resume=False,
        strict=False,
        source=None,
        max_pages=500,
        lease_due=None,
    ):
        with exclusive(self.root / "sync.lock"):
            p = self.profile(key)
            stamp = now_s() if now is None else now
            if type(stamp) is not int or stamp < 1 or p["last_good"] and stamp < p["last_good"]:
                raise ValueError("同步时间不得早于上一次有效观察")
            if lease_due is not None and (
                lease_due != p["next_due"] or p["paused"] or p["next_due"] > stamp
            ):
                return {"status": "skipped"}
            source = source or p["source"]
            if source not in SOURCES:
                raise ValueError("无效来源")
            if reference is not None:
                reference = list(reference)
                for wid in reference:
                    work_url(wid)
            prior = self.checkpoint(key) if resume else None
            if resume and (not prior or prior["source"] != source):
                raise ValueError("找不到同一来源可用的断点")
            with self.db:
                self.db.execute(
                    "UPDATE runs SET status='incomplete' WHERE owner=? AND status='running'", (key,)
                )
                run = self.db.execute(
                    """INSERT INTO runs(owner,stamp,source,status,continuation)
                           VALUES(?,?,?,'running',?)""",
                    (key, stamp, source, prior["id"] if prior else None),
                ).lastrowid
                if prior:
                    old = prior["id"]
                    self.db.execute(
                        """INSERT INTO pages SELECT ?,idx,proof,incoming,following,ids,terminal
                         FROM pages WHERE run=?""",
                        (run, old),
                    )
                    self.db.execute(
                        "INSERT INTO staging SELECT ?,id,data FROM staging WHERE run=?", (run, old)
                    )
                    self.db.execute(
                        """UPDATE runs SET (displayed,handle,nickname)=
                         (SELECT displayed,handle,nickname FROM runs WHERE id=?) WHERE id=?""",
                        (old, run),
                    )
                self.db.execute(
                    "DELETE FROM staging WHERE run IN (SELECT id FROM runs WHERE owner=? AND id!=?)",
                    (key, run),
                )
            saved = self.db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
            displayed, handle, nickname = (
                saved["displayed"],
                saved["handle"] or p["handle"],
                saved["nickname"],
            )
            seen, hashes, ids = set(), set(), []
            cursor, idx = None, 0
            for row in self.db.execute("SELECT * FROM pages WHERE run=? ORDER BY idx", (run,)):
                cursor, idx = row["following"], row["idx"]
                seen.add(cursor)
                page_ids = json.loads(row["ids"])
                hashes.add(digest(page_ids))
                ids.extend(page_ids)
            reason, ended, window = "no_terminal", False, False
            diagnostics = {}
            try:
                incoming = pages(cursor) if callable(pages) else pages
                for page in incoming:
                    if idx >= max_pages:
                        raise SourceError("page_limit")
                    h, n, count, following = check_page(page, key, handle, strict=strict)
                    if count is not None:
                        if displayed is not None and displayed != count:
                            raise SourceError("count_changed")
                        displayed = count
                    handle, nickname = h or handle, n or nickname
                    end = page.get("end", False)
                    is_window = page.get("scope") == "window"
                    if page.get("scope") == "count":
                        if not h or not n or count is None or page["items"] or end or following or idx:
                            raise SourceError("invalid_page")
                        reason = "count_only"
                        break
                    if is_window and (end or following or idx):
                        raise SourceError("invalid_page")
                    if following and following in seen:
                        raise SourceError("cursor_cycle")
                    items = [normal_item(x, key, stamp, require_owner=strict) for x in page["items"]]
                    if strict and source in ("inbox", "feed"):
                        for item in items:
                            item["proof"] = "authorized_feed"
                    if not items and not (end and displayed == 0 and not ids):
                        raise SourceError("empty_grid")
                    page_ids = [x["id"] for x in items]
                    if digest(page_ids) in hashes:
                        raise SourceError("duplicate_page")
                    if len(ids) + len(page_ids) > 150000:
                        raise SourceError("item_limit")
                    with self.db:
                        for x in items:
                            previous = self.db.execute(
                                "SELECT data FROM staging WHERE run=? AND id=?", (run, x["id"])
                            ).fetchone()
                            if previous:
                                old = json.loads(previous[0])
                                if old["kind"] != x["kind"] or (
                                    old["published"]
                                    and x["published"]
                                    and old["published"] != x["published"]
                                ):
                                    raise SourceError("conflicting_item")
                                x = {k: v or old[k] for k, v in x.items()}
                            self.db.execute(
                                "INSERT OR REPLACE INTO staging VALUES(?,?,?)", (run, x["id"], dump(x))
                            )
                        self.db.execute(
                            "INSERT INTO pages VALUES(?,?,?,?,?,?,?)",
                            (run, idx + 1, digest(items), cursor, following, dump(page_ids), int(end)),
                        )
                        self.db.execute(
                            "UPDATE runs SET displayed=?, handle=?, nickname=? WHERE id=?",
                            (displayed, handle, nickname, run),
                        )
                    cursor, idx = following, idx + 1
                    ids.extend(page_ids)
                    hashes.add(digest(page_ids))
                    if end:
                        reason, ended = "end", True
                        break
                    if is_window:
                        reason, window = "visible_window", True
                        break
                    if not cursor:
                        reason = (
                            page.get("reason")
                            if page.get("reason") in ("no_progress", "page_limit")
                            else "no_cursor"
                        )
                        break
                    seen.add(cursor)
                    if idx >= max_pages:
                        reason = "page_limit"
                        break
            except SourceError as e:
                diagnostics = getattr(e, "diagnostics", {})
                if "displayed" in diagnostics and displayed is None:
                    displayed = diagnostics["displayed"]
                cause = str(e)
                reason = cause if cause.isidentifier() and len(cause) <= 50 else "source_error"
            except (OSError, TimeoutError):
                reason = "network_error"
            except (TypeError, ValueError, KeyError, RecursionError):
                reason = "invalid_page"
            except Exception:
                reason = "source_error"

            old_ids = json.loads(p["previous_ids"])
            rep = reconcile(old_ids, ids, displayed, end_proof=ended, reference=reference)
            rep["diagnostics"] = diagnostics
            last_count = self.db.execute(
                """SELECT displayed FROM runs WHERE owner=? AND id<?
                         AND displayed IS NOT NULL ORDER BY id DESC LIMIT 1""",
                (key, run),
            ).fetchone()
            rep["count_delta"] = displayed - last_count[0] if last_count and displayed is not None else None
            if reason == "count_only":
                rep["gap"] = None
            overlap = len(set(old_ids).intersection(ids))
            rep["videos_seen"] = 0
            rep["notes_seen"] = 0
            conflict = False
            for staged in self.db.execute(
                """SELECT s.data,w.kind,w.published FROM staging s LEFT JOIN works w ON
                   w.owner=? AND s.id=w.id WHERE s.run=?""",
                (key, run),
            ):
                it = json.loads(staged["data"])
                rep["videos_seen" if it["kind"] == "video" else "notes_seen"] += 1
                if staged["kind"] and (
                    staged["kind"] != it["kind"]
                    or (staged["published"] and it["published"] and staged["published"] != it["published"])
                ):
                    conflict = True
            if window:
                rep.update(self._continuity(p, run, ids, displayed))
            partial = window and bool(ids) and (displayed is None or len(set(ids)) <= displayed)
            # A changing mobile window proves only what is visible. Never infer removals from it.
            if not ended:
                rep["absent"] = None
            if window and not partial:
                reason = "count_changed"
            committed = (ended and rep["status"] in ("verified", "traversed")) or (
                partial and reference is None
            )
            if ended and rep["status"] == "mismatch":
                reason = "mismatch"
            if conflict and (window or ended):
                reason, committed, rep["status"] = "conflicting_item", False, "mismatch"
            if window and partial and rep["window_narrowed"] and not conflict:
                reason, committed = "window_narrowed", False
            rep.update(
                run=run,
                stamp=stamp,
                source=source,
                displayed=displayed,
                end=ended,
                pages=idx,
                reason=reason,
                overlap=overlap,
                committed=committed,
                scope="count" if reason == "count_only" else ("window" if window else "history"),
                first=p["baseline"] is None,
                continuous=committed
                and (rep["uninterrupted"] >= 2 and not rep["unseen_growth"] if window else ended),
                new=0,
                backfill=0,
                unknown=0,
                changed=0,
                confirmed=0,
                missing_review=0,
                baseline=0,
                resumed_from=prior["id"] if prior else None,
            )
            with self.db:
                if committed:
                    self._commit(p, run, stamp, rep)
                    self.db.execute(
                        """UPDATE profiles SET handle=?, nickname=?, previous_ids=?,
                         baseline=COALESCE(baseline,?),last_good=?,last_full=CASE WHEN ? THEN ? ELSE last_full END
                         WHERE key=?""",
                        (
                            handle,
                            nickname or p["nickname"],
                            dump(sorted(set(ids))),
                            stamp,
                            stamp,
                            int(ended),
                            stamp,
                            key,
                        ),
                    )
                    self.db.execute("DELETE FROM staging WHERE run=?", (run,))
                pause = reason if reason in HARD_STOPS else p["paused"]
                if reason == "count_only":
                    # Keep the previous ID baseline. No immediate re-request or media job.
                    prior_reports = self.db.execute(
                        """SELECT summary FROM runs WHERE owner=? AND id<?
                        ORDER BY id DESC LIMIT 2""",
                        (key, run),
                    ).fetchall()
                    prior_misses = sum(
                        json.loads(r[0] or "{}").get("reason") == "count_only" for r in prior_reports
                    )
                    if prior_misses == 2:
                        pause = "listing_unavailable"
                    self.db.execute(
                        "UPDATE profiles SET handle=?,nickname=? WHERE key=?", (handle, nickname, key)
                    )
                # A successful offline import must never silently resume another source.
                rep["paused"] = pause
                self.db.execute(
                    """UPDATE runs SET status=?,summary=?,finished=?,displayed=? WHERE id=?""",
                    (rep["status"], dump(rep), now_s(), displayed, run),
                )
                self.db.execute(
                    "UPDATE profiles SET next_due=?,last_run=?,paused=? WHERE key=?",
                    (
                        stamp + (max(p["interval_s"], 3600) if reason == "count_only" else p["interval_s"]),
                        run,
                        pause,
                        key,
                    ),
                )
            return rep

    def _commit(self, profile, run, stamp, rep):
        key = profile["key"]
        first = profile["baseline"]

        def event(wid, kind):
            self.db.execute(
                "INSERT OR IGNORE INTO events(run,owner,id,stamp,event) VALUES(?,?,?,?,?)",
                (run, key, wid, stamp, kind),
            )
            rep[kind] += 1

        for row in self.db.execute("SELECT data FROM staging WHERE run=? ORDER BY rowid", (run,)):
            item = json.loads(row[0])
            wid = item["id"]
            old = self.db.execute("SELECT * FROM works WHERE owner=? AND id=?", (key, wid)).fetchone()
            if not old:
                if first is None:
                    group = "baseline"
                    rep["baseline"] += 1
                else:
                    if item["published"] is None:
                        group = "unknown"
                    elif item["published"] > first:
                        group = "new"
                    else:
                        group = "backfill"
                    event(wid, group)
                item.update(owner=key, first_seen=stamp, classification=group)
            else:
                for field in ("title", "published", "transcript", "transcript_source"):
                    if not item[field]:
                        item[field] = old[field]
                if old["transcript_source"] == "manual":
                    item["transcript"], item["transcript_source"] = old["transcript"], "manual"
                if old["proof"] in ("detail_id", "detail_handle"):
                    item["proof"] = old["proof"]
                item.update(owner=key, first_seen=old["first_seen"], classification=old["classification"])
                if old["classification"] == "unknown" and item["published"]:
                    item["classification"] = "new" if item["published"] > first else "backfill"
                    event(wid, item["classification"])
                    rep["confirmed"] += 1
            item["last_seen"] = stamp
            item["content_hash"] = digest([item["kind"], item["title"], item["transcript"]])
            if old and item["content_hash"] != old["content_hash"]:
                event(wid, "changed")
            self.db.execute(
                """INSERT INTO works(owner,id,kind,title,published,pinned,first_seen,last_seen,
              transcript,transcript_source,proof,content_hash,classification)
              VALUES(:owner,:id,:kind,:title,:published,:pinned,:first_seen,:last_seen,
              :transcript,:transcript_source,:proof,:content_hash,:classification)
              ON CONFLICT(owner,id) DO UPDATE SET kind=excluded.kind,title=excluded.title,
              published=excluded.published,pinned=excluded.pinned,last_seen=excluded.last_seen,
              transcript=excluded.transcript,transcript_source=excluded.transcript_source,proof=excluded.proof,
              content_hash=excluded.content_hash,classification=excluded.classification,missing_streak=0""",
                item,
            )
            # Only explicit rights opt-in creates automatic media work. New jobs never erase old files.
            if (
                profile["consent"]
                and not old
                and item["kind"] == "video"
                and (
                    not item["transcript"] or profile["mode"] == "text_video" and not (old and old["media"])
                )
            ):
                self.db.execute(
                    """INSERT OR IGNORE INTO jobs(owner,id,state,changed)
                     VALUES(?,?,'queued',?)""",
                    (key, wid, stamp),
                )
        if rep["end"]:
            self.db.execute(
                """UPDATE works SET missing_streak=missing_streak+1
              WHERE owner=? AND NOT EXISTS(SELECT 1 FROM staging s WHERE s.run=? AND s.id=works.id)""",
                (key, run),
            )
        rep["missing_review"] = self.db.execute(
            "SELECT count(*) FROM works WHERE owner=? AND missing_streak>=2", (key,)
        ).fetchone()[0]
