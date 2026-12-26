"""Douyin videos and picture posts. The share page keeps the text of long articles to itself."""

import re

from ..files import SaveError
from ..net import MOBILE
from ..posts import Post, addresses, assigned, clean, counts, dig, first_url, prose, rows, stamp, usable

try:
    from . import douyin_article
except ImportError:  # this build cannot read visible pages
    douyin_article = None

NAME = "抖音"
HOSTS = ("douyin.com", "iesdouyin.com")
MEDIA = ("douyinpic.com", "byteimg.com", "douyinvod.com", "snssdk.com", "douyincdn.com", "zjcdn.com")
REFERER = "https://www.douyin.com/"
SHORT = ("v.douyin.com",)
GAP = 4.0  # faster reading ends in a browser check that lasts for a while


def match(parts, query):
    found = re.search(r"/(video|note|slides|article)/([0-9]{6,24})(?:/|$)", parts.path)
    number = found[2] if found else query.get("modal_id", "")
    if not re.fullmatch(r"[0-9]{6,24}", number):
        return None
    kind = found[1].replace("slides", "note") if found else "video"
    return number, f"https://www.douyin.com/{kind}/{number}"


def read(work, session):
    if "/article/" in work.url and douyin_article and session.memory.get("douyin_browser") is True:
        return douyin_article.read(work, session)
    page = usable(session.get(f"https://www.iesdouyin.com/share/video/{work.id}/", {"User-Agent": MOBILE}), NAME).text()
    if "waf-jschallenge" in page or "captcha" in page and "_ROUTER_DATA" not in page:
        raise SaveError("rate_limited", "抖音嫌访问太快，要求先做浏览器验证。这里不会绕过它，过一阵再接着存。")
    state = assigned(page, "window._ROUTER_DATA")
    for part in (dig(state, "loaderData") or {}).values():
        info = dig(part, "videoInfoRes")
        for row in rows(dig(info, "filter_list")):
            if str(row.get("aweme_id")) == work.id:
                why = str(row.get("filter_reason") or "")
                if re.search("self_see|not_exist|delete|private|friend|audit|review", why, re.I) or not why:
                    raise SaveError("not_found", "这条抖音已删除、设为私密或不公开。")
                if why.lower() == "long_article_low_version":
                    return _article(work, session)
                raise SaveError("not_available", "抖音的分享页没有提供这条作品。")
        for item in rows(dig(info, "item_list")):
            if str(item.get("aweme_id")) == work.id:
                return _post(work, item, session)
    raise SaveError("unexpected_response", "抖音的分享页里没有这条作品，页面可能改版了，也可能这次没有放行。")


def _article(work, session):
    if douyin_article:
        return douyin_article.read(work, session)
    raise SaveError("unsupported", "这是抖音的“文章”，分享页不给正文，免费读不到。")


def _post(work, item, session=None):
    # A long article can have video.play_addr pointing only to background music.
    if "/article/" in work.url or str(item.get("aweme_type")) == "163" or item.get("article_info"):
        details = item.get("article_info")
        for flags in (item, details, item.get("status")):
            if isinstance(flags, dict) and any(flags.get(k) in (True, 1, "1") for k in (
                    "is_private", "is_delete", "is_pay", "is_paid", "is_locked", "need_login")):
                raise SaveError("not_available", "抖音没有公开这篇文章的完整正文，已停止。")
        return _article(work, session)
    images = [found for row in rows(item.get("images")) for found in [addresses(row.get("url_list"))] if found]
    video, stats = item.get("video") or {}, item.get("statistics") or {}
    clips = addresses(dig(video, "play_addr", "url_list"))
    # Now and then the first address ends at a server that does not answer. The site has a second line and a smaller picture.
    lighter = [url for url in (re.sub(r"([?&]ratio)=720p\b", r"\1=540p", clip) for clip in clips) if url not in clips]
    clips = addresses(clips, [re.sub(r"([?&]line)=0\b", r"\1=1", url) for url in clips])
    if not images and not clips:
        raise SaveError("unexpected_response", "抖音没有给出这条作品的视频或图片。")
    return Post(
        id=work.id, url=work.url, kind="images" if images else "video", body=prose(item.get("desc")) or "",
        mirrors={found[0]: found[1:] for found in images or [clips]}, smaller={} if images or not lighter else {clips[0]: lighter},
        author=clean(dig(item, "author", "nickname")), handle=clean(dig(item, "author", "unique_id")),
        published_at=stamp(item.get("create_time")), images=[found[0] for found in images],
        videos=[] if images else clips[:1], cover=None if images else first_url(dig(video, "cover", "url_list")),
        duration=None if images else int(video.get("duration") or 0) // 1000 or None,
        metrics=counts(likes=stats.get("digg_count"), comments=stats.get("comment_count"),
                       shares=stats.get("share_count"), bookmarks=stats.get("collect_count")),
        tags=[row["hashtag_name"] for row in rows(item.get("text_extra")) if clean(row.get("hashtag_name"))])
