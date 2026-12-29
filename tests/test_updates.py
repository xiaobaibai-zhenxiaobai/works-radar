"""Partial windows, pin-only overlap and idempotent incremental export."""

import io
import json
import tempfile
import unittest

from tests.test_archive import HOME, K, T, item, page
from works_radar.core import Archive
from works_radar.export import render


def window(rows, count=700):
    return page(rows, count, scope="window", end=False)


class Updates(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.a = Archive(work.name)
        self.addCleanup(self.a.close)
        self.a.add(HOME, source="inbox", interval=900)
        self.t = T

    def load(self, block):
        self.t += 10
        return self.a.sync(K, [block], now=self.t, strict=True)

    def lines(self, scope="all", after=0, fmt="txt"):
        s = io.BytesIO()
        render(self.a, K, fmt, s, scope=scope, after=after)
        return s.getvalue().decode().splitlines()

    def test_first_discovery_only_once_even_after_confirmation(self):
        self.load(window([item(1)]))
        self.load(window([item(2, None), item(1), item(3)]))
        events = self.a.events(K)
        cursor = events[-1]["seq"]
        self.assertEqual(events[0]["url"], HOME.replace("user/" + K, "video/" + item(2)["id"]))
        self.assertEqual(len(self.lines("updates")), 2)
        self.assertEqual(len(self.lines("unknown")), 1)
        self.assertEqual(len(self.lines("backfill")), 1)
        self.assertEqual(self.lines("new"), [])
        self.load(window([item(2, T + 15), item(1, title="edited"), item(3)]))
        self.assertEqual(len(self.lines("new", cursor)), 1)
        self.assertEqual(self.lines("updates", cursor), [])
        self.assertEqual(self.lines("unknown"), [])
        self.assertEqual(len(self.lines("changed")), 1)
        self.assertEqual(len(self.lines("updates")), 2)
        self.assertEqual(len(self.lines()), 3)
        data = json.loads(self.lines("new", fmt="jsonl")[0])
        self.assertEqual((data["author_url"], data["original_url"]), (HOME, HOME))
        with self.assertRaises(ValueError):
            self.lines("other")
        with self.assertRaises(ValueError):
            self.lines("all", after=1)

    def test_only_pins_are_shared(self):
        self.load(window([item(1, pinned=True), item(2), item(3)]))
        r = self.load(window([item(1), item(4), item(5)], 705))
        self.assertEqual((r["overlap"], r["unpinned_overlap"], r["uninterrupted"]), (1, 0, 0))
        self.assertEqual(r["unseen_growth"], 3)
        self.assertFalse(r["continuous"])
        self.assertTrue(r["committed"])

    def test_reordering_and_ordered_run(self):
        self.load(window([item(i) for i in range(1, 5)]))
        r = self.load(window([item(i) for i in (4, 3, 2, 1)]))
        self.assertFalse(r["continuous"])
        self.assertEqual(r["uninterrupted"], 1)
        r = self.load(window([item(i) for i in (7, 4, 3, 2)]))
        self.assertTrue(r["continuous"])
        self.assertEqual(r["uninterrupted"], 3)
        self.assertEqual((r["videos_seen"], r["notes_seen"]), (4, 0))

    def test_smaller_window_does_not_replace_the_last_list(self):
        self.load(window([item(i) for i in range(5)]))
        r = self.load(window([item(7)]))
        self.assertEqual(r["paused"], "window_narrowed")
        self.assertFalse(r["committed"])
        self.assertEqual(len(self.a.items(K)), 5)
        self.assertFalse(self.a.events(K))

    def test_do_not_silently_migrate_an_id_to_another_type_or_date(self):
        self.load(page([item(1)]))
        for bad in (item(1, kind="note"), item(1, T - 300)):
            r = self.load(page([bad]))
            self.assertEqual(r["reason"], "conflicting_item")
            self.assertFalse(r["committed"])
        self.assertFalse(self.a.events(K))
        self.assertEqual(self.a.items(K)[0]["kind"], "video")

    def test_opt_in_does_not_enqueue_old_catalogue(self):
        self.load(page([item(1)]))
        self.a.configure(K, consent=True, mode="text_video")
        self.load(page([item(1), item(2), item(3, kind="note")]))
        self.assertEqual(self.a.profiles()[0]["queued"], 1)
        self.assertEqual(self.a.db.execute("SELECT id FROM jobs").fetchone()[0], item(2)["id"])
