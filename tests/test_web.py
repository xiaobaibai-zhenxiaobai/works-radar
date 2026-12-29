import hashlib
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from works_radar.__main__ import DEMO_KEY, example
from works_radar.core import Archive
from works_radar.web import Server, Worker, access_key


class Access(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        with Archive(self.root) as a:
            example(a)
        self.worker = Worker(self.root)
        self.web = Server(self.root, 0, self.worker)
        self.addCleanup(self.web.server_close)
        self.port = self.web.server_port
        self.thread = threading.Thread(target=self.web.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        self.addCleanup(self.web.shutdown)
        self.cookie = ""
        self.key = (self.root / "access.key").read_text().strip()

    def request(self, url, body=None, headers=None, *, simple=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json", "Cookie": self.cookie}
        if not simple:
            h["X-Works-Radar"] = "1"
        h.update(headers or {})
        conn.request(
            "POST" if body is not None else "GET", url, json.dumps(body) if body is not None else None, h
        )
        response = conn.getresponse()
        raw = response.read()
        cookie = response.getheader("Set-Cookie")
        if cookie:
            self.cookie = cookie.split(";")[0]
        conn.close()
        return response.status, raw

    def login(self):
        self.assertEqual(self.request("/api/login", {"key": self.key})[0], 200)

    def test_private(self):
        self.assertEqual(self.request("/healthz")[0], 200)
        for name in (
            "/api/state",
            "/api/video",
            "/api/export",
            "/api/item",
            "/api/evidence",
            "/../../access.key",
        ):
            self.assertEqual(self.request(name)[0], 401)
        self.assertEqual(self.request("/api/login", {"key": "invalid"})[0], 401)
        self.assertEqual(self.request("/api/login", {"key": self.key}, simple=True)[0], 403)
        self.assertEqual(
            self.request("/api/login", {"key": self.key}, {"Origin": "http://other.example"})[0], 403
        )
        self.assertEqual(self.request("/healthz", headers={"Host": "other.example"})[0], 403)
        self.login()
        status, raw = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["items"]), 8)
        self.assertNotIn(self.key.encode(), raw)
        self.assertEqual(self.request("/api/logout", {})[0], 200)
        self.assertEqual(self.request("/api/state")[0], 401)

    def test_subscription_export_and_idempotency(self):
        self.login()
        data = {"url": "https://www.douyin.com/user/" + DEMO_KEY, "mode": "text_video", "consent": True}
        r = self.request("/api/add", data)
        self.assertTrue(json.loads(r[1])["existed"])
        state = json.loads(self.request("/api/state")[1])
        self.assertEqual(state["profiles"][0]["mode"], "text")
        self.assertEqual(self.request("/api/check", {"author": DEMO_KEY})[0], 409)
        self.assertEqual(self.request("/api/configure", {"author": DEMO_KEY, "mode": "text_video"})[0], 200)
        self.assertEqual(self.request("/api/configure", {"author": DEMO_KEY, "minutes": 1})[0], 400)
        self.assertEqual(self.request("/api/export?author=" + DEMO_KEY + "&format=xlsx")[1][:2], b"PK")
        self.assertEqual(self.request("/api/video?author=" + DEMO_KEY + "&id=../")[0], 400)
        self.assertEqual(self.request("/api/add", {"url": "http://localhost/"})[0], 400)

    def test_verifier_only(self):
        d = self.root / "verified"
        d.mkdir()
        p = d / "access.sha256"
        p.write_text(hashlib.sha256(self.key.encode()).hexdigest())
        p.chmod(0o600)
        self.assertEqual(access_key(d), access_key(self.root))
        self.assertFalse((d / "access.key").exists())


class Background(unittest.TestCase):
    def test_real_worker_with_offline_authorised_inbox(self):
        """Drive the real polling loop with synthetic changes. No platform access."""
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "inbox").mkdir()
            now = int(time.time())
            with Archive(d) as a:
                key = a.add("https://www.douyin.com/user/test_inbox", source="inbox")
                target = d / "inbox" / (key + ".json")

                def update(n):
                    rows = [
                        {
                            "author": key,
                            "id": str(7000000000000000000 + i),
                            "published": now - 60 if i == 0 else now + 1,
                            "title": "synthetic",
                        }
                        for i in range(n)
                    ]
                    tmp = target.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps({"author": key, "pages": [{"items": rows, "displayed": n, "end": True}]})
                    )
                    tmp.replace(target)

                update(1)
                w = Worker(d, poll_seconds=0.04)
                th = threading.Thread(target=w.run, daemon=True)
                th.start()
                try:
                    for iteration in range(3):
                        if iteration:
                            update(2)
                            with a.db:
                                a.db.execute("UPDATE profiles SET next_due=0 WHERE key=?", (key,))
                        deadline = time.monotonic() + 6
                        while time.monotonic() < deadline:
                            if (a.profile(key)["last_run"] or 0) >= iteration + 1:
                                break
                            time.sleep(0.025)
                        r = next(a.reports(key))
                        self.assertEqual(r["run"], iteration + 1)
                        self.assertEqual(r["new"], int(iteration == 1))
                    self.assertEqual(len(a.events(key)), 1)
                    self.assertFalse(w.issue)
                finally:
                    w.stop.set()
                    w.wake.set()
                    th.join(5)
