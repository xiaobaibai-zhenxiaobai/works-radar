import tempfile
import unittest

from works_radar.core import Archive

URL = "https://www.douyin.com/user/fixture_author"
NOW = 1700000000


def item(i, published, title="简介文本", pinned=False):
    # 只构造契约字段，不生成口播字段
    return {
        "id": "7000000000000000%03d" % i,
        "published": published,
        "title": title,
        "pinned": pinned,
        "kind": "video",
    }


def page(items, nxt=None, end=True):
    return {"items": items, "displayed": len(items), "next": nxt, "end": end}


class ArchiveContractTest(unittest.TestCase):
    def test_first_round_silent_and_restart_classification(self):
        with tempfile.TemporaryDirectory() as d:
            a = Archive(d)
            try:
                key = a.add(URL, mode="text")
                base = [item(1, 1699990000, pinned=True), item(2, 1699998000)]
                r = a.sync(key, [page(base)], now=NOW)
                self.assertEqual(r["status"], "traversed")
                self.assertEqual(r["unique"], 2)
                # 首轮只建账，不把存量当新作或补录推送
                self.assertEqual((r["new"], r["backfill"], r["unknown"]), (0, 0, 0))
            finally:
                a.close()

            # 关闭后重新打开，验证持久化账本与分类边界
            b = Archive(d)
            try:
                key2 = b.add(URL, mode="text")
                batch = [
                    item(1, 1699990000, pinned=True),
                    item(2, 1699998000),
                    item(3, NOW + 100),
                    item(4, 1600000000),
                    item(5, None),
                ]
                r2 = b.sync(key2, [page(batch)], now=NOW + 1000)
                self.assertEqual(r2["status"], "traversed")
                self.assertEqual(r2["unique"], 5)
                self.assertEqual((r2["new"], r2["backfill"], r2["unknown"]), (1, 1, 1))
                # 完全相同的批次重跑必须幂等
                r3 = b.sync(key2, [page(batch)], now=NOW + 1000)
                self.assertEqual((r3["new"], r3["backfill"], r3["unknown"]), (0, 0, 0))
            finally:
                b.close()

    def test_repeated_cursor_never_reports_new(self):
        with tempfile.TemporaryDirectory() as d:
            a = Archive(d)
            try:
                key = a.add(URL, mode="text")
                a.sync(key, [page([item(1, 1699998000)])], now=NOW)
                # 非末页游标原地不动，即使夹带新ID也不算完成遍历，更不能报新作
                pages = [
                    page([item(1, 1699998000)], nxt="same-cursor", end=False),
                    page([item(99, NOW + 50)], nxt="same-cursor", end=False),
                ]
                r = a.sync(key, pages, now=NOW + 100)
                self.assertNotEqual(r["status"], "traversed")
                self.assertEqual(r["new"], 0)
            finally:
                a.close()

    def test_fake_empty_page_is_not_full_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            a = Archive(d)
            try:
                key = a.add(URL, mode="text")
                a.sync(key, [page([item(1, 1699998000)])], now=NOW)
                # 已有非空首页和后续游标，却出现无内容收尾页：不得宣称全量遍历
                pages = [
                    page([item(1, 1699998000)], nxt="next-page", end=False),
                    page([], nxt=None, end=True),
                ]
                r = a.sync(key, pages, now=NOW + 100)
                self.assertNotEqual(r["status"], "traversed")
            finally:
                a.close()

    def test_title_never_fills_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            a = Archive(d)
            try:
                key = a.add(URL, mode="text")
                raw = item(7, 1699998000, title="这只是标题或简介，不是口播")
                a.sync(key, [page([raw])], now=NOW)
                found = [x for x in a.items(key) if x["id"] == raw["id"]]
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["transcript"], "")
                self.assertNotEqual(found[0]["transcript"], found[0]["title"])
            finally:
                a.close()


if __name__ == "__main__":
    unittest.main()
