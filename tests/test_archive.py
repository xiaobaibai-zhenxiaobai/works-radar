import io
import json
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from works_radar.core import Archive
from works_radar.export import render
from works_radar.links import SourceError, resolve, work_url
from works_radar.metadata import public_item
from works_radar.sources import tick

K = "fixture_author"
HOME = "https://www.douyin.com/user/" + K
T = 1700000000


def item(i, t=T - 1000, **kwargs):
    return {
        "author": K,
        "id": str(7000000000000000000 + i),
        "published": t,
        "title": "item " + str(i),
        **kwargs,
    }


def page(rows, total=None, cursor=None, **kwargs):
    return {
        "author": K,
        "items": rows,
        "displayed": len(rows) if total is None else total,
        "next": cursor,
        "end": cursor is None,
        **kwargs,
    }


class LinkTests(unittest.TestCase):
    def test_shortlink(self):
        def f(_):
            return "https://www.iesdouyin.com/share/user/" + K + "?discard=1"

        self.assertEqual(
            resolve("看看 https://v.douyin.com/demo123/ 主页", expand=f),
            (K, "https://v.douyin.com/demo123/"),
        )
        self.assertEqual(resolve(HOME + "?do_not_save=token"), (K, HOME))

    def test_unsafe_target(self):
        for raw in (
            "http://127.0.0.1",
            "https://localhost/user/" + K,
            "https://evil.invalid@www.douyin.com/user/" + K,
            HOME + "/../data",
            HOME + ":2222",
            HOME + " " + HOME,
            "https://www.douyin.com.evil.invalid/user/" + K,
            "https://www.douyin.com/video/123",
            "https://www.douyin.com:444/user/" + K,
        ):
            with self.assertRaises(ValueError):
                resolve(raw)
            with self.assertRaises(ValueError):
                resolve("https://v.douyin.com/share1/", expand=lambda _: raw)
        with self.assertRaises(ValueError):
            work_url(7000000000000000032)

    def test_author_match_and_risk(self):
        row = dict(
            aweme_id=item(1)["id"],
            author={"unique_id": "fixture", "sec_uid": K},
            create_time=T,
            desc="title",
        )

        def read():
            info = {"loaderData": {"video": {"videoInfoRes": {"status_code": 0, "item_list": [row]}}}}
            return public_item(
                "<script>window._ROUTER_DATA = " + json.dumps(info) + "</script>",
                K,
                item(1)["id"],
                "fixture",
            )

        self.assertEqual(read()[0]["published"], T)
        row["risk_infos"] = {"warn": True}
        with self.assertRaisesRegex(SourceError, "verification_required"):
            read()
        row["risk_infos"] = {}
        row["author"]["sec_uid"] = "someone_else"
        with self.assertRaisesRegex(SourceError, "wrong_author"):
            read()


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.a = Archive(t.name)
        self.addCleanup(self.a.close)
        self.a.add(HOME, source="inbox", interval=900)

    def sync(self, pages, delta=0, **kw):
        return self.a.sync(K, pages, now=T + delta, strict=True, **kw)

    def test_pending_page_is_not_a_publication(self):
        self.sync([page([item(1)])])

        def broken(_):
            yield page([item(2, T + 2)], 2, "p2")
            raise TimeoutError

        r = self.sync(broken, 4)
        self.assertEqual(r["new"], 0)
        self.assertEqual(len(self.a.items(K)), 1)
        self.assertEqual(self.a.checkpoint(K)["following"], "p2")
        with Archive(self.a.root) as second:

            def rest(cursor):
                self.assertEqual(cursor, "p2")
                return [page([item(1)], 2)]

            r = second.sync(K, rest, now=T + 6, resume=True, strict=True)
        self.assertEqual((r["pages"], r["unique"], r["new"]), (2, 2, 1))
        self.assertIsNone(self.a.checkpoint(K))

    def test_window_is_not_full(self):
        rows = [item(1), item(2)]

        def window(values):
            return page(values, 800, end=False, scope="window")

        r = self.sync([window(rows)])
        self.assertEqual((r["status"], r["committed"], r["gap"]), ("incomplete", True, 798))
        r = self.sync([window([item(3, None), item(1)])], 2)
        self.assertEqual((r["new"], r["unknown"], r["overlap"]), (0, 1, 1))
        r = self.sync([window([item(3, T + 1), item(1)])], 15)
        self.assertEqual((r["new"], r["confirmed"]), (1, 1))
        self.assertEqual(self.sync([window([item(3, T + 1), item(1)])], 16)["new"], 0)
        self.assertEqual(len(self.a.items(K)), 3)
        self.assertTrue(all(x["missing_streak"] == 0 for x in self.a.items(K)))

    def test_changed_count_and_wrong_owner(self):
        r = self.sync([page([item(1)], 2, "p2"), page([item(2)], 3)])
        self.assertEqual(r["reason"], "count_changed")
        r = self.sync([page([item(1, author="other_user")])], 1)
        self.assertEqual((r["paused"], r["committed"]), ("wrong_author", False))
        self.assertFalse(self.a.items(K))

    def test_empty_and_missing_review(self):
        self.sync([page([item(1), item(2)])])
        r = self.sync([page([item(1)])], 5)
        self.assertFalse(r["missing_review"])
        self.assertEqual(self.sync([page([item(1)])], 6)["missing_review"], 1)
        self.assertEqual(len(self.a.items(K)), 2)
        self.assertEqual(self.sync([page([item(1), item(2)])], 7)["missing_review"], 0)
        self.assertEqual(self.sync([page([], 3)], 8)["reason"], "empty_grid")

    def test_reference_disagrees(self):
        r = self.sync([page([item(3)])], reference=[item(4)["id"]])
        self.assertEqual(r["status"], "mismatch")
        self.assertEqual((r["missing"], r["extra"]), ([item(4)["id"]], [item(3)["id"]]))
        self.assertFalse(self.a.items(K))

    def test_archive_large_with_duplicates(self):
        rows = [item(i, pinned=(i == 1)) for i in range(748)]
        pages = [
            page(rows[i : i + 20], 748, str(i + 20) if i + 20 < 748 else None) for i in range(0, 748, 20)
        ]
        pages[1]["items"].insert(0, item(1))
        r = self.sync(pages, reference=[row["id"] for row in rows])
        self.assertEqual((r["unique"], r["duplicates"], r["pages"], r["status"]), (748, 1, 38, "verified"))
        self.assertEqual(self.a.events(K), [])
        offline = [item(n, T + n) for n in range(1001, 1026)]
        r = self.sync(
            [page([rows[1]] + offline[:17], 773, "continued"), page(offline[17:] + rows, 773)], 2000
        )
        self.assertEqual((r["new"], r["duplicates"], r["unique"]), (25, 1, 773))
        self.assertEqual(len(self.a.events(K)), 25)
        self.assertEqual(self.sync([page(offline + rows)], 2010)["new"], 0)
        self.assertEqual(len(self.a.events(K)), 25)

    def test_inbox_scheduler_lease(self):
        path = self.a.root / "inbox" / (K + ".json")
        path.parent.mkdir()
        path.write_text(json.dumps({"author": K, "pages": [page([item(1)])]}))
        r = self.sync([page([item(1)])])
        self.assertIsNone(tick(self.a, now=T + 899))
        path.write_text(json.dumps({"author": K, "pages": [page([item(2, T + 1), item(1)])]}))
        with patch("works_radar.core.now_s", return_value=T + 901):
            r = tick(self.a, now=T + 901)
            self.assertEqual(r["new"], 1)
            self.assertIsNone(tick(self.a, now=T + 901))
            self.assertEqual(self.a.sync(K, [], lease_due=T + 900)["status"], "skipped")
        self.assertEqual(len(self.a.events(K)), 1)

    def test_mismatched_total_is_quarantined(self):
        r = self.sync([page([item(1)], 99)])
        self.assertFalse(r["committed"])
        ev = self.a.evidence(K, r["run"])
        self.assertEqual(ev["pages"][0]["ids"], [item(1)["id"]])
        self.assertFalse(self.a.items(K))

    def test_no_duplicate_or_formula_in_exports(self):
        self.sync([page([item(8, kind="note", title="=1+1"), item(9, title="<title>")])])
        for fmt in ("xlsx", "jsonl", "csv", "txt", "md"):
            stream = io.BytesIO()
            render(self.a, K, fmt, stream)
            if fmt == "xlsx":
                with ZipFile(stream) as z:
                    for n in z.namelist():
                        ET.fromstring(z.read(n))
                    xml = z.read("xl/worksheets/sheet1.xml").decode()
                    self.assertIn("inlineStr", xml)
                    self.assertNotIn("<f>", xml)
                    self.assertIn(item(8)["id"], xml)
                    self.assertIn("/note/", z.read("xl/worksheets/_rels/sheet1.xml.rels").decode())
            else:
                data = stream.getvalue().decode("utf-8-sig")
                self.assertIn("/note/" + item(8)["id"], data)
                if fmt == "csv":
                    self.assertIn("'=1+1", data)
                if fmt == "txt":
                    self.assertEqual(len(data.splitlines()), 2)
                if fmt == "jsonl":
                    self.assertEqual(len([json.loads(x) for x in data.splitlines()]), 2)

    def test_count_only_preserves_data_and_never_alerts(self):
        self.sync([page([item(1)])])
        obs = {
            "author": K,
            "handle": "example",
            "nickname": "demo",
            "items": [],
            "displayed": 3,
            "scope": "count",
        }
        for i in (1, 2, 3):
            r = self.sync([obs], i)
            self.assertEqual(r["reason"], "count_only")
            self.assertFalse(r["committed"])
            self.assertIsNone(r["gap"])
            self.assertEqual(r["count_delta"], 2 if i == 1 else 0)
            self.assertEqual(self.a.profile(K)["last_good"], T)
            self.assertEqual(len(self.a.items(K)), 1)
            self.assertEqual(self.a.events(K), [])
            self.assertEqual(bool(r["paused"]), i == 3)

    def test_swapping_source_does_not_clear_verification(self):
        def stop(cursor):
            raise SourceError("verification_required")

        self.sync(stop)
        self.sync([page([item(1)])], 2, source="feed")
        self.assertEqual(self.a.profile(K)["paused"], "verification_required")

    def test_no_nickname_is_not_enough_for_count_only(self):
        r = self.sync([page([], 0, end=False, scope="count")])
        self.assertFalse(r["committed"])
        self.assertEqual(r["paused"], "invalid_page")

    def test_author_scope_and_stop(self):
        for row in [{"id": item(1)["id"]}, item(1, transcript="unattributed")]:
            self.assertFalse(self.sync([page([row])])["committed"])

        def blocked(_):
            raise SourceError("verification_required")

        self.assertEqual(self.sync(blocked)["paused"], "verification_required")
        self.assertIsNone(tick(self.a, now=T + 86400))
