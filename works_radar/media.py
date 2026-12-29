"""One media job at a time. Keep credentials and short-lived media addresses out of SQLite."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .links import SourceError, require_author, work_url
from .metadata import fetch_item, request
from .model import digest, dump, exclusive, now_s, string

MiB = 1024 * 1024


def budget():
    return tuple(
        max(0, int(os.environ.get(key, default))) * MiB
        for key, default in [
            ("RADAR_MAX_FILE_MB", 256),
            ("RADAR_QUOTA_MB", 2048),
            ("RADAR_RESERVE_MB", 2048),
        ]
    )


def media_path(root, key, wid):
    work_url(wid)
    path = Path(root) / "videos" / require_author(key) / (wid + ".mp4")
    if path.resolve() != path:
        raise SourceError("unsafe_file")
    return path


def clear_abandoned_scratch(archive):
    """Only remove unfinished input copies in this archive's isolated job directories."""
    import re

    scratch = archive.root / "scratch"
    if not scratch.is_dir() or scratch.resolve() != scratch:
        return
    with exclusive(archive.root / "worker.lock"):
        for job in scratch.iterdir():
            if not re.fullmatch(r"job-[a-z0-9_]{8}", job.name) or not job.is_dir() or job.resolve() != job:
                continue
            media = job / "input.mp4"
            if list(job.iterdir()) == [media] and media.is_file() and not media.is_symlink():
                media.unlink()
            if not any(job.iterdir()):
                job.rmdir()


def quota(archive, size, keep=True, *, free_needed=True):
    cap, total, reserve = budget()
    if size < 0 or size > cap:
        raise SourceError("file_too_large")
    if keep:
        used = archive.db.execute("SELECT coalesce(sum(media_bytes),0) FROM works").fetchone()[0]
        if used + size > total:
            raise SourceError("quota")
    if shutil.disk_usage(archive.root).free < reserve + (size if free_needed else 0):
        raise SourceError("low_disk")


def copy_media(src, target, archive, keep, advertised=0):
    quota(archive, advertised, keep)
    size = 0
    sha = hashlib.sha256()
    with target.open("xb") as dst:
        while True:
            block = src.read(256 * 1024)
            if not block:
                break
            if not size and b"ftyp" not in block[:48]:
                raise SourceError("invalid_mp4")
            size += len(block)
            if size > budget()[0]:
                raise SourceError("file_too_large")
            if size % (4 * MiB) == 0 or not advertised:
                quota(archive, size, keep, free_needed=False)
            dst.write(block)
            sha.update(block)
        dst.flush()
        os.fsync(dst.fileno())
    if size == 0 or advertised and size != advertised:
        raise SourceError("short_file")
    quota(archive, size, keep, free_needed=False)
    return sha.hexdigest(), size


def download(url, target, archive, keep):
    for _ in range(4):
        with request(url, media=True) as res:
            if res.status in (301, 302, 303, 307, 308):
                url = res.getheader("Location", "")
                continue
            if res.status != 200 or res.headers.get_content_type() not in (
                "video/mp4",
                "application/octet-stream",
            ):
                raise SourceError("media_unavailable")
            size = res.getheader("Content-Length", "0")
            if not size.isdecimal():
                raise SourceError("invalid_mp4")
            return copy_media(res, target, archive, keep, int(size))
    raise SourceError("unexpected_destination")


def validate_mp4(path):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-f",
        "mov",
        "-show_entries",
        "format=duration:stream=codec_type",
        "-of",
        "json",
        str(path),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30, check=True)
        info = json.loads(r.stdout)
        duration = float(info["format"]["duration"])
        if not 0 < duration <= 10800 or not any(x.get("codec_type") == "video" for x in info["streams"]):
            raise SourceError("invalid_mp4")
    except FileNotFoundError:
        raise SourceError("ffmpeg_missing") from None
    except (ValueError, KeyError, subprocess.SubprocessError):
        raise SourceError("invalid_mp4") from None


def recognize(path):
    folder = os.environ.get("RADAR_MODEL", "")
    if not folder or not all((Path(folder) / f).is_file() for f in ("model.int8.onnx", "tokens.txt")):
        raise SourceError("asr_missing")
    python = os.environ.get("RADAR_ASR_PYTHON") or sys.executable
    cmd = [python, "-B", "-I", str(Path(__file__).with_name("asr.py")), str(path), folder]
    clean = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "HOME", "TEMP", "TMP", "TMPDIR", "SYSTEMROOT", "LANG", "LD_LIBRARY_PATH"}
    }
    clean.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    try:
        result = subprocess.run(cmd, capture_output=True, env=clean, timeout=1500, check=True)
        payload = json.loads(result.stdout)
        if not payload["text"].strip():
            raise ValueError
        return payload
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise SourceError("asr_failed") from None


def queue(a, key, *, wid=None, limit=25):
    p = a.profile(key)
    if not p["consent"]:
        raise ValueError("请先确认拥有媒体处理权限")
    if wid:
        work_url(wid)
    if not 1 <= limit <= 10000:
        raise ValueError("排队数量超出范围")
    params = [key, int(p["mode"] == "text_video")]
    sql = """SELECT id FROM works WHERE owner=? AND kind='video' AND
      (transcript='' OR (?=1 AND media=''))"""
    if wid:
        sql += " AND id=?"
        params.append(wid)
    items = list(a.db.execute(sql + " ORDER BY id DESC LIMIT ?", params + [limit]))
    with a.db:
        for item in items:
            a.db.execute(
                """INSERT INTO jobs(owner,id,state,changed) VALUES(?,?,'queued',?)
                ON CONFLICT(owner,id) DO UPDATE SET state='queued',reason='',changed=excluded.changed
                WHERE jobs.state!='working'""",
                (key, item["id"], now_s()),
            )
    return len(items)


def attach(a, key, wid, *, file=None, transcript="", source="manual", allow_online=False):
    """Attach a local input, or use a public original only with two explicit opt-ins."""
    work_url(wid)
    with exclusive(a.root / "worker.lock"):
        p = a.profile(key)
        row = a.db.execute("SELECT * FROM works WHERE owner=? AND id=?", (key, wid)).fetchone()
        if not row or row["kind"] != "video":
            raise ValueError("作品不在当前博主的视频目录")
        if file is None and not transcript and not allow_online:
            raise ValueError("需要本地视频或文案")
        if not p["consent"] and (file or allow_online):
            raise SourceError("consent_required")
        if allow_online and p["media_paused"]:
            raise SourceError("media_paused")
        if source not in ("manual", "subtitle", "transcript"):
            raise ValueError("文案来源无效")
        keep = p["mode"] == "text_video" and not row["media"]
        local = Path(file).resolve(strict=True) if file else None
        published, proof = row["published"], row["proof"]
        target = media_path(a.root, key, wid)
        media_hash, media_size = row["media_hash"], row["media_bytes"]
        segments = None
        body = string(transcript, 500000, multiline=True) if transcript else row["transcript"]
        kind = source if transcript else row["transcript_source"]
        scratch = a.root / "scratch"
        if scratch.resolve() != scratch:
            raise SourceError("unsafe_file")
        scratch.mkdir(exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=scratch, prefix="job-") as tmp:
            copy = Path(tmp) / "input.mp4"
            if local and (keep or not body):
                with local.open("rb") as src:
                    h, size = copy_media(src, copy, a, keep, local.stat().st_size)
            elif not body and row["media"]:
                if not target.is_file():
                    raise SourceError("missing_media")
                copy = target
                h, size = media_hash, media_size
            elif allow_online and (keep or not body):
                if not body and not os.environ.get("RADAR_MODEL"):
                    raise SourceError("asr_missing")
                meta, url = fetch_item(key, wid, p["handle"])
                if meta["kind"] != "video" or not url:
                    raise SourceError("media_unavailable")
                published, proof = meta["published"] or published, meta["proof"]
                h, size = download(url, copy, a, keep)
            if copy.is_file():
                validate_mp4(copy)
                if not body:
                    result = recognize(copy)
                    body = string(result["text"], 500000, multiline=True)
                    segments = result["segments"]
                    kind = "asr"
            if not body:
                raise SourceError("speech_missing")
            # Check mode a second time so a mid-task opt-out never leaves a new video.
            latest = a.profile(key)
            if allow_online and (not latest["consent"] or latest["media_paused"]):
                raise SourceError("media_paused")
            installed = False
            try:
                with a.db:
                    current = a.db.execute(
                        "SELECT * FROM works WHERE owner=? AND id=?", (key, wid)
                    ).fetchone()
                    media = current["media"]
                    if keep and copy.is_file() and latest["mode"] == "text_video" and latest["consent"]:
                        quota(a, size, True, free_needed=False)
                        target.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
                        if target.exists():
                            with target.open("rb") as check:
                                existing = hashlib.sha256()
                                for chunk in iter(lambda: check.read(262144), b""):
                                    existing.update(chunk)
                            if existing.hexdigest() != h:
                                raise SourceError("media_conflict")
                        else:
                            os.replace(copy, target)
                            installed = True
                        media = str(target.relative_to(a.root).as_posix())
                        media_hash, media_size = h, size
                    category = current["classification"]
                    if published and category == "unknown" and latest["baseline"]:
                        category = "new" if published > latest["baseline"] else "backfill"
                        a.db.execute(
                            """INSERT OR IGNORE INTO events(run,owner,id,stamp,event)
                                      VALUES(?,?,?,?,?)""",
                            (latest["last_run"], key, wid, now_s(), category),
                        )
                    content_hash = digest([current["kind"], current["title"], body])
                    status = "saved" if media else "text"
                    a.db.execute(
                        """UPDATE works SET transcript=?,transcript_source=?,content_hash=?,media=?,
                         media_hash=?,media_bytes=?,media_status=?,published=COALESCE(published,?),proof=?,
                         classification=? WHERE owner=? AND id=?""",
                        (
                            body,
                            kind,
                            content_hash,
                            media,
                            media_hash,
                            media_size,
                            status,
                            published,
                            proof,
                            category,
                            key,
                            wid,
                        ),
                    )
                    if segments is not None or transcript:
                        a.db.execute(
                            """INSERT OR REPLACE INTO segments(owner,id,parts) VALUES(?,?,?)""",
                            (key, wid, dump(segments or [])),
                        )
                    a.db.execute(
                        "UPDATE jobs SET state='done',reason='',changed=? WHERE owner=? AND id=?",
                        (now_s(), key, wid),
                    )
            except Exception:
                if installed and target.is_file():
                    target.unlink()
                raise
        return {
            "id": wid,
            "transcript_source": kind,
            "characters": len(body),
            "video_bytes": media_size,
            "retained": bool(media),
            "media_hash": media_hash,
        }


def work_once(a):
    """Never resume a verification stop automatically. Only queued authorised works are eligible."""
    row = a.db.execute("""SELECT j.owner,j.id FROM jobs j JOIN profiles p ON p.key=j.owner
        WHERE j.state='queued' AND p.paused='' AND p.media_paused='' AND p.consent=1
        ORDER BY j.changed,j.id DESC LIMIT 1""").fetchone()
    if not row:
        return None
    key, wid = row
    with a.db:
        claim = a.db.execute(
            """UPDATE jobs SET state='working',changed=? WHERE owner=? AND id=? AND state='queued'""",
            (now_s(), key, wid),
        )
    if not claim.rowcount:
        return None
    try:
        return attach(a, key, wid, allow_online=True)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, SourceError) else "media_failed"
        with a.db:
            a.db.execute(
                "UPDATE jobs SET state='paused',reason=?,changed=? WHERE owner=? AND id=?",
                (reason, now_s(), key, wid),
            )
            a.db.execute("UPDATE profiles SET media_paused=? WHERE key=?", (reason, key))
        return {"id": wid, "reason": reason}
