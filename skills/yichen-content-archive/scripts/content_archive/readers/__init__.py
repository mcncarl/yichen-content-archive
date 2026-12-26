"""Which platform a link belongs to and which work it names."""

import re
import urllib.parse
from types import ModuleType
from typing import Dict, List, Tuple

from ..files import SaveError
from ..net import MOBILE, Session, allowed
from ..posts import Work, usable
from . import facebook, linkedin, reddit, wechat_channels, youtube, zhihu
from . import bilibili, douyin, instagram, kuaishou, threads, tiktok, wechat, weibo, x, xiaohongshu

READERS: Dict[str, ModuleType] = {
    "douyin": douyin, "xiaohongshu": xiaohongshu, "x": x, "wechat": wechat, "weibo": weibo, "bilibili": bilibili,
    "kuaishou": kuaishou, "tiktok": tiktok, "instagram": instagram, "threads": threads,
    "youtube": youtube, "facebook": facebook, "linkedin": linkedin, "reddit": reddit, "zhihu": zhihu, "wechat_channels": wechat_channels,
}
NOT_A_WORK = {
    "wechat": "公众号只支持单篇文章链接，账号主页、历史消息和合集不行。",
    "bilibili": "B 站支持视频和专栏文章，动态和番剧不行。",
    "weibo": "微博支持单条微博和头条文章，视频频道页不行。",
}
# Links often stand right before Chinese words or inside brackets of a share text. None of these platforms needs more than ASCII.
LINK = re.compile(r"(?i:https?)://[^\s<>\"'`\u0080-\U0010ffff]+")


def _belongs(host: str, suffixes: Tuple[str, ...]) -> bool:
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


def identify(url: str) -> Work:
    """The work a link names, without any request. Raise SaveError when it cannot be saved."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        raise SaveError("invalid_url", "这个链接看不懂。") from None
    host = (parts.hostname or "").lower().rstrip(".")
    for platform, reader in READERS.items():
        if not _belongs(host, reader.HOSTS):
            continue
        if allowed(url, reader.HOSTS) is None:
            raise SaveError("invalid_url", "这个链接看不懂。")
        if host in reader.SHORT:
            code = re.match(r"/((?:[a-z]/)?[A-Za-z0-9_-]+)", parts.path)
            if code:
                return Work(platform, "", f"https://{host}/{code[1]}" + ("/" if platform == "douyin" else ""))
        else:
            query = {name: values[0] for name, values in urllib.parse.parse_qs(parts.query).items()}
            found = reader.match(parts, query)
            if found:
                return Work(platform, *found)
        raise SaveError("wrong_link_type", NOT_A_WORK.get(platform, f"这不是单条{reader.NAME}内容的链接。请打开那条内容再复制链接。"))
    raise SaveError("unsupported", f"不在支持的 {len(READERS)} 个平台里。")


def ready(work: Work) -> None:
    """Raise SaveError when it is clear without any request that this link cannot be opened."""
    getattr(READERS[work.platform], "check", lambda _: None)(work)


def follow(work: Work, session: Session) -> Work:
    """Resolve a short link step by step until it names a work of the same platform."""
    for _ in range(4):
        if work.id:
            return work
        answer = session.get(work.url, {"User-Agent": MOBILE}, follow=False)
        place = answer.headers.get("location")
        if not place:
            usable(answer, READERS[work.platform].NAME)
            if re.search("captcha|jschallenge|验证", answer.text()[:20000]):
                raise SaveError("rate_limited", "短链接打开后要求先做验证。这里不会绕过它，过一阵再接着存。")
            raise SaveError("not_available", "这个短链接没有带到任何内容，多半已经失效。")
        found = identify(urllib.parse.urljoin(work.url, place))
        if found.platform != work.platform:
            raise SaveError("unexpected_redirect", "短链接跳到了别的网站，已停下。")
        work = found
    raise SaveError("unexpected_redirect", "短链接跳转次数太多，已停下。")


def read_links(text: str) -> Tuple[List[str], int]:
    """(every link in reading order without repetitions, number of links in comments).

    A comment starts with # and a space. A share text may well start with #topic.
    """
    found, commented = [], 0
    for line in text.splitlines():
        links = [link.rstrip(".,;:!?)]}") for link in LINK.findall(line)]
        if re.match(r"\s*#(?:\s|$)", line):
            commented += len(links)
        else:
            found += links
    return list(dict.fromkeys(found)), commented
