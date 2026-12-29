"""Only explicit Douyin home pages enter the library. Never store share parameters."""

import http.client
import re
import ssl
from urllib.parse import urlsplit

AUTHOR = re.compile(r"[A-Za-z0-9_-]{6,128}\Z")
WORK = re.compile(r"[0-9]{16,22}\Z")
SHORT = re.compile(r"/[A-Za-z0-9_-]{4,64}/?\Z")
HOME = re.compile(r"/(?:share/)?user/([A-Za-z0-9_-]{6,128})/?\Z")
AGENT = "WorksRadar/0.1 (Mobile; public archive)"


class SourceError(Exception):
    """Only a short, safe reason may reach a log or the dashboard."""


def require_author(key):
    if not isinstance(key, str) or not AUTHOR.fullmatch(key):
        raise ValueError("无效的主页标识")
    return key


def canonical(key):
    return "https://www.douyin.com/user/" + require_author(key)


def work_url(item_id, kind="video"):
    if not isinstance(item_id, str) or not WORK.fullmatch(item_id) or kind not in ("video", "note"):
        raise ValueError("作品 ID 必须是 16–22 位数字字符串，类型须为 video 或 note")
    return f"https://www.douyin.com/{kind}/{item_id}"


def parts(url):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\\\x7f]", url):
        raise ValueError("链接格式不合法")
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError("仅支持 HTTPS 主页链接")
    if p.port not in (443, None) or p.netloc.lower() not in (p.hostname, p.hostname + ":443"):
        raise ValueError("异常域名或端口")
    return p


def short_target(path):
    if not SHORT.fullmatch(path):
        raise ValueError("分享短链格式错误")
    conn = http.client.HTTPSConnection("v.douyin.com", timeout=18, context=ssl.create_default_context())
    try:
        conn.request("GET", path, headers={"User-Agent": AGENT})
        resp = conn.getresponse()
        if resp.status not in (301, 302, 303, 307, 308):
            raise SourceError("share_unresolved")
        return resp.getheader("Location") or ""
    except (OSError, http.client.HTTPException) as exc:
        raise SourceError("share_network") from exc
    finally:
        conn.close()


def resolve(text, *, expand=short_target):
    """Return stable profile id, plus a tracking-free original link."""
    if not isinstance(text, str) or len(text) > 5000:
        raise ValueError("请输入一个主页链接")
    found = re.findall(r"https?://[^\s，。！？、<>【】）]+", text)
    if len(found) != 1 or text.count("://") != 1:
        raise ValueError("请一次粘贴一个主页链接")
    p = parts(found[0])
    original = f"https://{p.hostname}{p.path}"
    if p.hostname == "v.douyin.com" and SHORT.fullmatch(p.path):
        p = parts(expand(p.path))
    if p.hostname not in {"douyin.com", "www.douyin.com", "www.iesdouyin.com", "iesdouyin.com"}:
        raise ValueError("链接未指向抖音主页")
    match = HOME.fullmatch(p.path)
    if not match:
        raise ValueError("需要博主主页，不能使用单条作品、搜索或直播链接")
    return require_author(match[1]), original
