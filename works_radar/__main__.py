"""Command-line interface. One data root can hold many subscriptions."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from . import __version__
from .core import Archive
from .export import MIME, render
from .links import SourceError
from .media import attach, queue
from .model import MODES, SOURCES, dump, now_s
from .sources import collect, import_snapshot

DEMO_KEY = "demo_creator"


def example(a):
    if a.profiles():
        raise ValueError("演示只能用于空目录")
    key = a.add(
        "https://www.douyin.com/user/" + DEMO_KEY,
        source="inbox",
        nickname="山有小记（演示）",
        handle="fictional_demo",
        paused=True,
    )
    titles = [
        "在街角的修理铺里，看见手艺传下去的方式",
        "雨后的步道，一段被树影分开的路",
        "给租来的书房装一盏灯，照亮桌上的一个角落",
        "周末散步路线，收藏三处安静的河岸",
        "一个人的工作台，从抽屉整理开始",
        "旅行回来以后，给纸质车票做个小相册",
        "厨房的小改变，把常用餐具放在伸手就能够到的地方",
        "如何安排一天里的两小时阅读",
    ]
    now = now_s()
    records = []
    for index, title in enumerate(titles):
        row = {
            "id": str(1000000000000000010 - index),
            "author": key,
            "kind": "note" if index == 3 else "video",
            "published": now - 4800 - index * 30000,
            "title": title,
            "pinned": index == 4,
        }
        if index in (0, 2, 4, 6):
            row.update(
                transcript="这是一段虚构的演示口播，用于展示标题与正文的分栏、检索和导出。",
                transcript_source="manual",
            )
        records.append(row)

    def body(items):
        return [{"author": key, "items": items, "displayed": 28, "scope": "window", "end": False}]

    a.sync(key, body(records[1:]), now=now - 6000, strict=True)
    a.sync(key, body(records), now=now, strict=True)
    return {"key": key, "synthetic": True, "paused": True}


def parser():
    p = argparse.ArgumentParser(prog="works-radar", description="作品雷达 · 单机作品归档")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--data", type=Path, default=Path(os.getenv("RADAR_DATA", "./state")))
    commands = p.add_subparsers(dest="command", required=True)

    def action(name, help_text, author=True):
        sub = commands.add_parser(name, help=help_text)
        if author:
            sub.add_argument("author", help="添加后返回的主页标识")
        return sub

    for name, desc in [("demo", "生成离线演示库"), ("list", "列出作者"), ("init", "生成私有面板密钥文件")]:
        action(name, desc, False)
    serve = action("serve", "在本机回环地址运行面板和追更进程", False)
    serve.add_argument("--port", type=int, default=18747)
    add = action("add", "添加主页或分享名片", False)
    add.add_argument("url")
    add.add_argument("--handle", default="")
    add.add_argument("--nickname", default="")
    add.add_argument("--paused", action="store_true")
    cfg = action("config", "设置保存和同步策略")
    for cmd in (add, cfg):
        creating = cmd is add
        cmd.add_argument("--mode", choices=MODES, default="text" if creating else None)
        cmd.add_argument("--source", choices=SOURCES, default="mobile" if creating else None)
        cmd.add_argument("--minutes", type=int, default=360 if creating else None)
        cmd.add_argument(
            "--consent",
            action=argparse.BooleanOptionalAction,
            default=False if creating else None,
            help="已确认媒体处理权限。开启后新视频可自动排队",
        )
    for name in ("pause", "media-pause", "weekly"):
        cfg.add_argument("--" + name, action=argparse.BooleanOptionalAction)
    sync = action("sync", "手动检查一次")
    sync.add_argument("--source", choices=SOURCES)
    imp = action("import", "导入授权清单，保留独立核验结果")
    imp.add_argument("path", type=Path)
    for cmd in (sync, imp):
        cmd.add_argument("--reference", type=Path, help="一行一个独立参照 ID")
        cmd.add_argument("--resume", action="store_true")
    action("history", "列出最近检查")
    action("events", "列出变化").add_argument("--after", type=int, default=0)
    action("evidence", "查看证据").add_argument("run", type=int)
    out = action("export", "导出作品清单")
    out.add_argument("output", type=Path)
    out.add_argument("--search", default="")
    out.add_argument(
        "--scope", choices=("all", "updates", "new", "backfill", "unknown", "changed"), default="all"
    )
    out.add_argument("--after", type=int, default=0, help="增量导出只读此事件序号之后的记录")
    out.add_argument("--replace", action="store_true")
    att = action("attach", "为已归档作品关联本地授权视频或正文")
    att.add_argument("id")
    att.add_argument("--file", type=Path)
    att.add_argument("--text", type=Path)
    att.add_argument("--text-source", choices=["manual", "subtitle", "transcript"], default="manual")
    jobs = action("queue", "为已授权的作品安排处理")
    jobs.add_argument("--id")
    jobs.add_argument("--limit", type=int, default=25)
    return p


def dispatch(a, args):
    op = args.command
    if op == "demo":
        return example(a)
    if op == "init":
        from .web import access_key

        access_key(a.root)
        return {
            "key_file": str(
                a.root / ("access.sha256" if (a.root / "access.sha256").exists() else "access.key")
            )
        }
    if op == "list":
        return a.profiles()
    if op == "add":
        key = a.add(
            args.url,
            mode=args.mode,
            source=args.source,
            handle=args.handle,
            nickname=args.nickname,
            interval=args.minutes * 60,
            consent=args.consent,
            paused=args.paused,
        )
        return {"key": key, "mode": a.profile(key)["mode"], "source": a.profile(key)["source"]}
    key = args.author
    p = a.profile(key)
    if op == "config":
        a.configure(
            key,
            mode=args.mode,
            source=args.source,
            interval=args.minutes * 60 if args.minutes is not None else None,
            pause=args.pause,
            media_pause=args.media_pause,
            weekly=args.weekly,
            consent=args.consent,
        )
        return {"ok": True}
    if op in ("sync", "import"):
        ref = (
            None
            if not args.reference
            else [
                v.strip() for v in args.reference.read_text(encoding="utf-8-sig").splitlines() if v.strip()
            ]
        )
        if op == "import":
            return import_snapshot(a, key, args.path, reference=ref, resume=args.resume)
        if p["paused"]:
            raise ValueError("已暂停，请核实原因，解决后使用 config --no-pause 恢复")
        return collect(a, key, source=args.source, resume=args.resume, reference=ref)
    if op == "history":
        return list(a.reports(key))
    if op == "events":
        return a.events(key, after=args.after)
    if op == "evidence":
        return a.evidence(key, args.run)
    if op == "export":
        fmt = args.output.suffix[1:].lower()
        if fmt not in MIME:
            raise ValueError("输出扩展名应为 " + ", ".join(MIME))
        if args.output.is_symlink():
            raise ValueError("拒绝覆盖符号链接")
        if not args.replace and args.output.exists():
            raise ValueError("目标文件已存在")
        with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
            ready = Path(temp) / "export"
            with ready.open("xb") as dest:
                render(a, key, fmt, dest, args.search, scope=args.scope, after=args.after)
            if args.replace:
                os.replace(ready, args.output)
            else:
                os.link(ready, args.output)
        return {"output": str(args.output), "bytes": args.output.stat().st_size}
    if op == "attach":
        text = args.text.read_text(encoding="utf-8-sig") if args.text else ""
        return attach(a, key, args.id, file=args.file, transcript=text, source=args.text_source)
    if op == "queue":
        return {"queued": queue(a, key, wid=args.id, limit=args.limit)}


def main():
    args = parser().parse_args()
    if os.name == "posix":
        os.umask(0o077)
    try:
        if args.command == "serve":
            from .web import serve

            serve(args.data, args.port)
            return 0
        with Archive(args.data) as a:
            result = dispatch(a, args)
        print(dump(result))
        if isinstance(result, dict) and "committed" in result and not result["committed"]:
            return 2
        return 0
    except (ValueError, SourceError, OSError) as e:
        print(
            dump({"error": str(e) if isinstance(e, (ValueError, SourceError)) else type(e).__name__}),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
