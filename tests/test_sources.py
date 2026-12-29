import json
import tempfile
import unittest
from unittest.mock import patch

from tests.test_archive import HOME, K, T, item, page
from works_radar.core import Archive
from works_radar.sources import collect, import_snapshot


class Sources(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.a = Archive(t.name)
        self.addCleanup(self.a.close)
        self.a.add(HOME, source="inbox")
        self.path = self.a.root / "sample.json"

    def load(self, pages, resume=False):
        self.path.write_text(json.dumps({"author": K, "pages": pages}))
        return import_snapshot(self.a, K, self.path, resume=resume, now=T + 20)

    def test_new_contents_with_a_reused_cursor_are_rejected(self):
        first = page([item(1)], 2, "p2")
        self.assertFalse(self.load([first])["committed"])
        middle = page([item(1, title="not the same")], 2, "p2")
        r = self.load([middle, page([item(2)], 2)], True)
        self.assertEqual((r["reason"], r["committed"]), ("source_changed", False))
        self.assertFalse(self.a.items(K))

    def test_resume_same_prefix_works(self):
        first = page([item(1)], 2, "p2")
        self.load([first])
        r = self.load([first, page([item(2)], 2)], True)
        self.assertEqual((r["status"], r["unique"], r["resumed_from"]), ("traversed", 2, 1))

    def test_mixed_scopes_or_wrong_echo(self):
        r = self.load([page([item(1)], 2, "p2"), page([item(2)], 2, cursor="other", end=False)])
        self.assertFalse(r["committed"])
        r = self.load([page([item(1)], 2, scope="window", end=False), page([item(2)], 2)])
        self.assertEqual(r["reason"], "invalid_page")
        self.assertFalse(self.a.items(K))

    def test_no_feed_redirect_and_no_secret_in_report(self):
        from unittest.mock import MagicMock

        target = "https://feed.example.invalid/works"
        client = MagicMock()
        res = client.return_value.getresponse.return_value.__enter__.return_value
        res.status = 302
        with (
            patch.dict("os.environ", RADAR_FEED_URL=target, RADAR_FEED_TOKEN="mock-private-field"),
            patch("works_radar.sources.http.client.HTTPSConnection", client),
        ):
            r = collect(self.a, K, source="feed")
        self.assertEqual(r["reason"], "feed_error")
        self.assertNotIn("mock-private-field", json.dumps(r))
        self.assertEqual(client.call_count, 1)

    def test_feed_auth_rejection_suspends(self):
        from unittest.mock import MagicMock

        target = "https://feed.example.invalid/works"
        client = MagicMock()
        res = client.return_value.getresponse.return_value.__enter__.return_value
        res.status = 403
        with (
            patch.dict("os.environ", RADAR_FEED_URL=target),
            patch("works_radar.sources.http.client.HTTPSConnection", client),
        ):
            r = collect(self.a, K, source="feed")
        self.assertEqual(r["paused"], "feed_denied")
        self.assertFalse(self.a.items(K))
