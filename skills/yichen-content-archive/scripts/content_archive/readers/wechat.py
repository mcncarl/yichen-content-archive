"""WeChat Official Account articles and image posts, read from the public article page."""

import re
from collections import defaultdict, deque

from .. import article
from ..files import SaveError
from ..posts import Post, clean
from . import wechat_card, wechat_channels, wechat_video
from .wechat_video import VIDEO_HOSTS, save_video

NAME = "公众号"
FILMS = wechat_channels.FILMS
HOSTS = ("mp.weixin.qq.com",)
MEDIA = ("mmbiz.qpic.cn", "mmecoa.qpic.cn", "res.wx.qq.com")
REFERER = "https://mp.weixin.qq.com/"
SHORT = ()
GAP = 2.0  # faster reading ends in a verification page


def match(parts, query):
    try:
        known = article.normalize_article_url(parts.geturl())
    except SaveError:
        return None
    return "_".join(known.identity), known.canonical_url


def _link_embeds(page, url):
    """Link placeholders back to the sanitized public article, never to temporary media URLs."""
    links = defaultdict(deque)
    for video in page.videos:
        label = video.get("title") or video.get("vid")
        marker = f"[视频：{article.escape_md(label)}，未下载]" if label else "[视频，未下载]"
        account = clean(video.get("account")) if video["kind"] == "channels_video" else None
        suffix = f" 视频号「{article.escape_md(account)}」" if account else ""
        if video.get("other_card"):
            suffix += "（非普通视频卡片）"
        if video.get("share_url"):
            suffix += f" [视频号分享页]({video['share_url']})"
        elif video.get("reference"):
            reference = video["reference"]
            origin = {"body": "原文所列", "lookup": "按卡片编号查到的"}.get(reference["source"], "另附")
            suffix += f" [{origin}视频号（账号和说明相符）]({reference['url']})"
        target = wechat_video.link(video) or video.get("film")
        note = marker
        if target:
            name = {"tencent_video": "腾讯视频", "channels_video": "视频号"}.get(video["kind"], "微信视频")
            note = f"[{name}：{article.escape_md(label)}]({target})"
        links[marker].append(note + suffix + f" [回到原文查看视频]({url})")
    for label in page.audios:
        marker = f"[音频：{article.escape_md(label)}，未下载]" if label else "[音频，未下载]"
        links[marker].append(marker + f" [回到原文查看音频]({url})")
    if links:
        lines = page.markdown.split("\n")
        for index, line in enumerate(lines):
            plain = line.rstrip()
            marker = re.sub(r"^(?:[ >]|#{1,6} )+", "", plain)  # authors put cards into quotes and headings as well
            if links.get(marker):
                lines[index] = plain[:-len(marker)] + links[marker].popleft() + line[len(plain):]
        page.markdown = "\n".join(lines)


def read(work, session):
    def remember(html, videos):
        wechat_video.remember(session, html, videos)

    known, page = article.read(work.url, session, on_verified=remember)
    other = None
    if page.page_canonical_url:
        try:
            other = "_".join(article.normalize_article_url(page.page_canonical_url).identity)
        except SaveError:
            pass
    memory = session.memory
    reference = memory["article_reference"] = wechat_card.match_share(
        page, memory.get("channels_preview"), memory.get("channels_share"), memory.get("channels_lookup"), memory.get("channels_known"))
    film = wechat_channels.FILM + reference["url"].rsplit("/", 1)[1] if reference else None
    if film and (memory.get("channels_resolver") or film in memory.get("channels_kept", ())):
        card = next(video for video in page.videos if video.get("reference") is reference)
        card["film"] = film
        memory["channels_film"] = (film, reference["url"], card["account"], card["title"])
    notes, videos = list(page.problems), []
    for video in page.videos:
        target = wechat_video.link(video) or video.get("film")
        if target:
            if target not in videos:
                videos.append(target)
        else:
            notes.append("video:embedded")
            if video["kind"] == "channels_video" or video.get("restricted") or video["kind"] == "tencent_video":
                notes.append("video:unavailable")
    if page.audios:
        notes.append("audio:unavailable")
    if memory.get("channels_resolver") and "video:unavailable" in notes:
        notes.append("resolver:failed")  # an embed stays missing, and asking for it again is up to the user
    _link_embeds(page, known.canonical_url)

    def localize(stored):
        body = article.localized(page, stored)
        for target in videos:
            if target in stored:
                body = body.replace(f"]({target})", f"]({stored[target]})")
        return body

    return Post(
        id=work.id, url=known.canonical_url, kind="article" if page.content_type == "article" else "images",
        title=clean(page.title), author=clean(page.account_name or page.author),
        handle=clean(page.author) if page.author != page.account_name else None, published_at=_utc(page.published_at),
        body=page.markdown, images=page.images, videos=videos, localize=localize,
        aliases=[other] if other and other != work.id else [], notes=list(dict.fromkeys(notes)))


def _utc(value):
    """The parser gives an ISO time or, for some old pages, only a day."""
    return value if value and re.match(r"\d{4}-\d{2}-\d{2}", value) else None
