"""Loopback-only dashboard. It does not forward caller-provided URLs or expose file paths."""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import sqlite3
import tempfile
import threading
import time
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .core import Archive
from .export import MIME, render
from .links import SourceError, work_url
from .media import budget, media_path, queue, work_once
from .model import dump, exclusive, now_s
from .sources import tick

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
HOST = re.compile(r"(127\.0\.0\.1|localhost)(:\d{1,5})?\Z")
COOKIE = "wr_session"
TOKEN = re.compile(r"[a-zA-Z0-9_-]{32,96}\Z")


def access_key(root):
    # An operator may provision a verifier of a random 256-bit token instead of placing it on the host.
    verifier = root / "access.sha256"
    if verifier.exists():
        if verifier.is_symlink() or (os.name != "nt" and verifier.stat().st_mode & 0o077):
            raise ValueError("密钥校验文件权限过宽")
        line = verifier.read_text(encoding="ascii").strip()
        if not re.fullmatch("[0-9a-f]{64}", line):
            raise ValueError("面板密钥校验文件无效")
        return bytes.fromhex(line)
    path = root / "access.key"
    if not path.is_file():
        with open(
            path, "x", encoding="ascii", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as dest:
            dest.write(secrets.token_urlsafe(32) + "\n")
    if path.is_symlink() or (os.name != "nt" and path.stat().st_mode & 0o077):
        raise ValueError("访问密钥只能由文件所有者读取")
    value = path.read_text(encoding="ascii").strip()
    if not TOKEN.fullmatch(value):
        raise ValueError("无效的面板密钥")
    return hashlib.sha256(value.encode("ascii")).digest()


class Worker:
    def __init__(self, root, poll_seconds=10):
        self.root = root
        self.delay = poll_seconds
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.busy = ""
        self.issue = ""
        self.next_media = 0.0

    def run(self):
        with Archive(self.root) as a:
            from .media import clear_abandoned_scratch

            try:
                clear_abandoned_scratch(a)
            except (SourceError, OSError):
                self.issue = "scratch_busy"
            # Interrupted external reads require a review.
            with a.db:
                a.db.execute("""UPDATE profiles SET media_paused='interrupted'
                    WHERE key IN (SELECT owner FROM jobs WHERE state='working')""")
                a.db.execute("UPDATE jobs SET state='paused',reason='interrupted' WHERE state='working'")
                a.db.execute("""UPDATE profiles SET paused='interrupted'
                    WHERE key IN (SELECT owner FROM runs WHERE status='running')""")
                a.db.execute("UPDATE runs SET status='incomplete' WHERE status='running'")
            while not self.stop.is_set():
                try:
                    self.busy = "sync"
                    r = tick(a)
                    if r is None and time.monotonic() >= self.next_media:
                        self.busy = "media"
                        job = work_once(a)
                        if job:
                            self.next_media = time.monotonic() + 60
                    self.issue = ""
                except (SourceError, sqlite3.Error, ValueError, OSError) as err:
                    self.issue = "busy" if str(err) == "busy" else type(err).__name__
                except Exception:
                    self.issue = "worker_error"
                finally:
                    self.busy = ""
                self.wake.wait(self.delay)
                self.wake.clear()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 12

    def __init__(self, root, port, worker):
        self.root = root
        self.worker = worker
        self.secret = access_key(root)
        self.sessions = {}
        self.lock = threading.Lock()
        self.failed = deque()
        self.slots = threading.BoundedSemaphore(14)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(20)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Never log request headers, form data or the archive.
        return


def compact(report):
    return {k: v for k, v in report.items() if not isinstance(v, list)}


def numeric(data, name, default=0, limit=1000000):
    value = data.get(name, default)
    if not str(value).isdecimal() or len(str(value)) > 14 or not 0 <= int(value) <= limit:
        raise ValueError("参数超出范围")
    return int(value)


def flag(data, name, default=None):
    if name not in data:
        return default
    if type(data[name]) is not bool:
        raise ValueError("开关参数无效")
    return data[name]


class Handler(BaseHTTPRequestHandler):
    server_version = "WorksRadar"
    sys_version = ""

    def log_message(self, *_):
        pass

    def reply(
        self,
        status,
        body=None,
        *,
        mime="application/json; charset=utf-8",
        headers=None,
        stream=None,
        size=None,
    ):
        if stream is None:
            data = body if isinstance(body, bytes) else dump(body).encode("utf8")
            size = len(data)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        )
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if stream is not None:
            shutil.copyfileobj(stream, self.wfile, 128 * 1024)
        else:
            self.wfile.write(data)

    def deny(self, status=403, why="请求被拒绝"):
        self.reply(status, {"error": why})

    def do_GET(self):
        self.request_handler(False)

    def do_POST(self):
        self.request_handler(True)

    def request_handler(self, post):
        try:
            h = self.headers.get("Host", "")
            if len(self.headers.get_all("Host", [])) != 1 or not HOST.fullmatch(h) or len(self.path) > 2048:
                return self.deny()
            target = urlsplit(self.path)
            if target.scheme or target.netloc or self.headers.get("Sec-Fetch-Site", "") == "cross-site":
                return self.deny()
            path = target.path
            if not post and path in ASSETS:
                f, mime = ASSETS[path]
                return self.reply(200, (STATIC / f).read_bytes(), mime=mime)
            if not post and path == "/healthz":
                return self.reply(200, {"ok": True, "version": __version__})
            payload = {}
            if post:
                origin = self.headers.get("Origin")
                if (origin and origin not in ("http://" + h, "https://" + h)) or self.headers.get(
                    "X-Works-Radar"
                ) != "1":
                    return self.deny()
                if self.headers.get_content_type() != "application/json" or self.headers.get(
                    "Transfer-Encoding"
                ):
                    return self.deny()
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384:
                    return self.deny(413)
                payload = json.loads(self.rfile.read(size).decode("utf8"))
                if not isinstance(payload, dict):
                    return self.deny(400)
                if path == "/api/login":
                    return self.login(payload.get("key", ""))
            jar = SimpleCookie()
            jar.load(self.headers.get("Cookie", ""))
            session = jar[COOKIE].value if COOKIE in jar else ""
            with self.server.lock:
                valid = self.server.sessions.get(session, 0) > time.monotonic()
            if not valid:
                return self.deny(401, "需要面板密钥")
            if post and path == "/api/logout":
                with self.server.lock:
                    self.server.sessions.pop(session, None)
                return self.reply(
                    200,
                    {"ok": True},
                    headers={"Set-Cookie": COOKIE + "=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"},
                )
            with Archive(self.server.root) as a:
                if post:
                    return self.modify(a, path, payload)
                params = {k: v[0] for k, v in parse_qs(target.query, max_num_fields=12).items()}
                return self.read_data(a, path, params)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (TypeError, ValueError, KeyError, RecursionError, UnicodeError):
            self.deny(400, "请检查主页地址、作者、保存模式与参数")
        except SourceError as e:
            self.deny(409, "任务处理中，请稍后再试" if str(e) == "busy" else "读取停止，请检查身份和来源")
        except Exception:
            self.deny(500, "操作未完成，已保留原有记录")

    def login(self, key):
        s = self.server
        now = time.monotonic()
        with s.lock:
            while s.failed and s.failed[0] + 60 < now:
                s.failed.popleft()
            if len(s.failed) >= 10:
                return self.deny(429, "请稍后再试")
            if (
                not isinstance(key, str)
                or not TOKEN.fullmatch(key)
                or not hmac.compare_digest(hashlib.sha256(key.encode("utf8")).digest(), s.secret)
            ):
                s.failed.append(now)
                return self.deny(401, "面板密钥不正确")
            s.sessions = {k: v for k, v in s.sessions.items() if v > now}
            if len(s.sessions) >= 16:
                s.sessions.pop(next(iter(s.sessions)))
            sid = secrets.token_urlsafe(32)
            s.sessions[sid] = now + 43200
        self.reply(
            200,
            {"ok": True},
            headers={
                "Set-Cookie": COOKIE + "=" + sid + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200"
            },
        )

    def read_data(self, a, path, data):
        key = data.get("author", "")
        if path == "/api/state":
            profiles = a.profiles()
            for p in profiles:
                p["summary"] = compact(p["summary"])
            if not key and profiles:
                key = profiles[0]["key"]
            w = self.server.worker
            result = {
                "profiles": profiles,
                "key": key,
                "version": __version__,
                "worker": w.busy,
                "issue": w.issue,
                "quota": budget()[1],
                "used": sum(x["video_bytes"] for x in profiles),
                "free": shutil.disk_usage(a.root).free,
                "model": bool(
                    os.environ.get("RADAR_MODEL")
                    and (Path(os.environ["RADAR_MODEL"]) / "model.int8.onnx").is_file()
                ),
                "feed": bool(os.environ.get("RADAR_FEED_URL")),
            }
            if key:
                offset = numeric(data, "offset", 0, 1000000)
                entries = a.items(key, limit=26, offset=offset, q=data.get("q", "")[:160])
                result["more"] = len(entries) > 25
                result["items"] = entries[:25]
                for x in result["items"]:
                    x["has_media"] = bool(x.pop("media"))
                    x["has_transcript"] = bool(x.pop("transcript"))
                    x["title"] = x["title"][:200]
                result["reports"] = [compact(r) for r in a.reports(key, 15)]
                result["events"] = [
                    dict(x)
                    for x in a.db.execute(
                        """SELECT e.seq,e.id,e.event,e.stamp,w.kind,
                   substr(w.title,1,100) AS title FROM events e JOIN works w USING(owner,id)
                   WHERE owner=? ORDER BY seq DESC LIMIT 40""",
                        (key,),
                    )
                ]
            return self.reply(200, result)
        if path == "/api/evidence":
            run = numeric(data, "run", limit=100000000)
            return self.reply(
                200,
                a.evidence(key, run),
                headers={"Content-Disposition": f'attachment; filename="evidence-{run}.json"'},
            )
        if path == "/api/item" or path == "/api/video":
            wid = data["id"]
            work_url(wid)
            a.profile(key)
            row = a.db.execute("SELECT * FROM works WHERE owner=? AND id=?", (key, wid)).fetchone()
            if not row:
                return self.deny(404)
            if path == "/api/item":
                data = dict(row)
                data["has_media"] = bool(data.pop("media"))
                part = a.db.execute(
                    "SELECT parts FROM segments WHERE owner=? AND id=?", (key, wid)
                ).fetchone()
                data["segments"] = json.loads(part[0]) if part else []
                data["url"] = work_url(wid, row["kind"])
                return self.reply(200, data)
            f = media_path(a.root, key, wid)
            if not row["media"] or not f.is_file() or f.stat().st_size != row["media_bytes"]:
                return self.deny(404, "视频未保存或需要复核")
            with f.open("rb") as source:
                return self.reply(
                    200,
                    stream=source,
                    size=f.stat().st_size,
                    mime="video/mp4",
                    headers={"Content-Disposition": 'attachment; filename="' + wid + '.mp4"'},
                )
        if path == "/api/export":
            fmt = data.get("format", "txt")
            if fmt not in MIME:
                return self.deny(400)
            with tempfile.TemporaryFile() as out:
                render(
                    a,
                    key,
                    fmt,
                    out,
                    data.get("q", "")[:160],
                    scope=data.get("scope", "all"),
                    after=numeric(data, "after", limit=99999999999999),
                )
                length = out.tell()
                out.seek(0)
                return self.reply(
                    200,
                    stream=out,
                    size=length,
                    mime=MIME[fmt],
                    headers={"Content-Disposition": f'attachment; filename="works-{now_s()}.{fmt}"'},
                )
        return self.deny(404)

    def modify(self, a, path, b):
        worker = self.server.worker
        existed = False
        if path == "/api/add":
            present = {row[0] for row in a.db.execute("SELECT key FROM profiles")}
            key = a.add(
                b["url"],
                mode=b.get("mode", "text"),
                source=b.get("source", "mobile"),
                handle=b.get("handle", ""),
                nickname=b.get("nickname", ""),
                interval=numeric(b, "minutes", 360, 10080) * 60,
                consent=flag(b, "consent", False),
            )
            existed = key in present
            if not existed and flag(b, "weekly", False):
                a.configure(key, weekly=True)
        else:
            key = b["author"]
            p = a.profile(key)
            if path == "/api/configure":
                changes = {name: flag(b, name) for name in ("pause", "consent", "weekly", "media_pause")}
                for name, field in (("pause", "paused"), ("media_pause", "media_paused")):
                    if changes[name] is not None and changes[name] == bool(p[field]):
                        changes[name] = None
                if b.get("minutes") == p["interval_s"] // 60:
                    b.pop("minutes")
                if "minutes" in b:
                    changes["interval"] = numeric(b, "minutes", limit=10080) * 60
                a.configure(key, source=b.get("source"), mode=b.get("mode"), **changes)
            elif path == "/api/check":
                if p["paused"]:
                    return self.deny(409, "来源已暂停，请核查原因后手动恢复")
                latest = a.db.execute("SELECT max(stamp) FROM runs WHERE owner=?", (key,)).fetchone()[0]
                if latest and now_s() - latest < 60:
                    return self.deny(409, "本轮刚检查过，请稍后查询")
                with a.db:
                    a.db.execute("UPDATE profiles SET next_due=? WHERE key=?", (now_s(), key))
            elif path == "/api/queue":
                if not b.get("id") or p["media_paused"] or p["paused"]:
                    return self.deny(409, "请核查媒体读取状态和授权")
                queue(a, key, wid=b["id"], limit=1)
            else:
                return self.deny(404)
        worker.wake.set()
        self.reply(200, {"ok": True, "key": key, "existed": existed})


def serve(root, port=18747):
    with Archive(root) as a:
        root = a.root
    with exclusive(root / "server.lock"):
        w = Worker(root)
        with Server(root, port, w) as server:
            thread = threading.Thread(target=w.run, name="archive-worker", daemon=True)
            thread.start()

            def stop(*_):
                w.stop.set()
                w.wake.set()
                threading.Thread(target=server.shutdown, daemon=True).start()

            if threading.current_thread() is threading.main_thread():
                signal.signal(signal.SIGTERM, stop)
            print(f"Works Radar http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                w.stop.set()
                w.wake.set()
                thread.join(35)
