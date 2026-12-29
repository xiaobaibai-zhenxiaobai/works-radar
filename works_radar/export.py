"""Exports use canonical work URLs, textual IDs and no formulas."""

import csv
import datetime as dt
import json
import re
from io import StringIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .links import work_url

HEADERS = (
    "作品 ID",
    "作品页链接",
    "类型",
    "发布时间（北京时间）",
    "标题和发布说明",
    "口播正文",
    "正文来源",
    "置顶",
    "首次发现",
    "最近可见",
    "归类",
    "核验来源",
    "视频字节",
    "视频 SHA-256",
    "待确认缺失",
)
MIME = {
    "txt": "text/plain",
    "csv": "text/csv",
    "md": "text/markdown",
    "jsonl": "application/x-ndjson",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
TYPES = {"baseline": "历史基线", "new": "新作", "unknown": "发布时间待核", "backfill": "旧作补录"}
PROOF = {
    "profile_grid": "主页作品区",
    "card_author": "卡片作者",
    "detail_id": "单条作者 ID",
    "detail_handle": "单条抖音号",
    "authorized_feed": "授权数据",
    "import": "单独导入",
}


def stamp(value):
    if value is None:
        return ""
    return dt.datetime.fromtimestamp(value, dt.timezone(dt.timedelta(hours=8))).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def cells(x):
    return (
        x["id"],
        work_url(x["id"], x["kind"]),
        "图文" if x["kind"] == "note" else "视频",
        stamp(x["published"]),
        x["title"],
        x["transcript"],
        x["transcript_source"],
        "待核" if x["pinned"] is None else ("是" if x["pinned"] else "否"),
        stamp(x["first_seen"]),
        stamp(x["last_seen"]),
        TYPES[x["classification"]],
        PROOF[x["proof"]],
        str(x["media_bytes"]),
        x["media_hash"],
        "是" if x["missing_streak"] >= 2 else "否",
    )


def safe(value):
    if value.lstrip(" \t\r\n\ufeff").startswith(("=", "-", "+", "@")) or value.startswith(
        ("\t", "\r", "\n")
    ):
        return "'" + value
    return value


def csvline(values):
    line = StringIO()
    csv.writer(line, quoting=csv.QUOTE_ALL).writerow([safe(v) for v in values])
    return line.getvalue()


def xml(value):
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", value)
    # Excel's cell limit is measured in UTF-16 code units.
    if len(value.encode("utf-16-le")) > 65534:
        value = (
            value.encode("utf-16-le")[:65340].decode("utf-16-le", "ignore")
            + "\n[单元格已截短，完整内容见 JSONL]"
        )
    return escape(value)


def worksheet(stream, rows):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    start = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    with ZipFile(stream, "w", ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            start
            + """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Default Extension="xml" ContentType="application/xml"/>
          <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
          <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
          <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>""",
        )
        z.writestr(
            "_rels/.rels",
            start
            + f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        z.writestr(
            "xl/workbook.xml",
            start
            + f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets><sheet name="作品清单" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            start
            + f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="{rel}/styles" Target="styles.xml"/></Relationships>',
        )
        z.writestr(
            "xl/styles.xml",
            start
            + f"""<styleSheet xmlns="{ns}"><fonts count="3">
        <font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/></font>
        <font><u/><color rgb="FF146757"/><sz val="11"/></font></fonts>
        <fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
        <fill><patternFill patternType="solid"><fgColor rgb="FF143F3A"/><bgColor indexed="64"/></patternFill></fill></fills>
        <borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
        <cellXfs count="3"><xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0"><alignment vertical="center"/></xf>
        <xf numFmtId="49" fontId="1" fillId="2" borderId="0" xfId="0"><alignment vertical="center"/></xf>
        <xf numFmtId="49" fontId="2" fillId="0" borderId="0" xfId="0"/></cellXfs>
        <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>""",
        )
        links = []
        with z.open("xl/worksheets/sheet1.xml", "w") as sheet:

            def put(s):
                sheet.write(s.encode("utf-8"))

            put(
                start
                + f'<worksheet xmlns="{ns}" xmlns:r="{rel}"><sheetViews><sheetView workbookViewId="0"><pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><cols>'
            )
            for j, width in enumerate([24, 49, 10, 24, 52, 60, 16, 9, 23, 23, 16, 18, 16, 28, 16], 1):
                put(f'<col min="{j}" max="{j}" width="{width}" customWidth="1"/>')
            put("</cols><sheetData>")
            from itertools import chain

            i = 0
            for i, values in enumerate(chain([HEADERS], (cells(row) for row in rows)), 1):
                put(f'<row r="{i}" ht="{29 if i == 1 else 22}" customHeight="1">')
                for j, v in enumerate(values):
                    style = 1 if i == 1 else (2 if j == 1 else 0)
                    put(
                        f'<c r="{chr(65 + j)}{i}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{xml(v)}</t></is></c>'
                    )
                put("</row>")
                if i > 1 and len(links) < 65530:
                    links.append(values[1])
            put(f'</sheetData><autoFilter ref="A1:O{i}"/>')
            if links:
                put("<hyperlinks>")
                for idx in range(1, len(links) + 1):
                    put(f'<hyperlink ref="B{idx + 1}" r:id="rId{idx}"/>')
                put("</hyperlinks>")
            put("</worksheet>")
        if links:
            z.writestr(
                "xl/worksheets/_rels/sheet1.xml.rels",
                start
                + f'<Relationships xmlns="{pkg}">'
                + "".join(
                    f'<Relationship Id="rId{k}" Type="{rel}/hyperlink" Target="{u}" TargetMode="External"/>'
                    for k, u in enumerate(links, 1)
                )
                + "</Relationships>",
            )


def render(a, key, fmt, stream, q="", *, scope="all", after=0):
    if fmt not in MIME:
        raise ValueError("不支持的导出格式")
    p = a.profile(key)
    author_url, original_url = p["url"], p["original"]
    rows = a.iter_items(key, q=q, scope=scope, after=after)
    if fmt == "xlsx":
        worksheet(stream, rows)
        return
    if fmt == "csv":
        stream.write(("\ufeff" + csvline(HEADERS)).encode("utf-8"))
    for row in rows:
        if fmt == "txt":
            text = row["url"] + "\n"
        elif fmt == "jsonl":
            text = (
                json.dumps(
                    {**row, "author_url": author_url, "original_url": original_url}, ensure_ascii=False
                )
                + "\n"
            )
        elif fmt == "md":
            # Indentation keeps user-controlled titles, tags and URLs out of Markdown syntax.
            desc = row["title"] or "（暂无发布说明）"
            speech = row["transcript"] or "（暂无口播正文）"

            def indent(s):
                return "\n".join("    " + line for line in s.splitlines())

            text = (
                f"## [{row['id']}]({row['url']})\n\n{stamp(row['published']) or '发布时间待核'}"
                f"\n\n### 发布说明\n\n{indent(desc)}\n\n### 口播正文\n\n{indent(speech)}\n\n"
            )
        else:
            text = csvline(cells(row))
        stream.write(text.encode("utf-8"))
