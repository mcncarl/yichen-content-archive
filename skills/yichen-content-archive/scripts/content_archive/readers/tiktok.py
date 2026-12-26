"""TikTok videos and photo posts, read from the public page. The file needs the anonymous cookies of that page."""

import json
import re

from ..files import SaveError
from ..net import TRANSIENT, allowed
from ..posts import Post, addresses, clean, counts, dig, prose, rows, spoken, stamp, usable

NAME = "TikTok"
HOSTS = ("tiktok.com",)
MEDIA = ("tiktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com", "tiktokv.us")
REFERER = "https://www.tiktok.com/"
SHORT = ("vm.tiktok.com", "vt.tiktok.com")


def match(parts, query):
    player = re.fullmatch(r"/(?:player/v1|embed(?:/v2)?)/([0-9]{8,24})/?", parts.path)
    if player:
        return player[1], f"{REFERER}@/video/{player[1]}"
    if re.fullmatch(r"/t/[\w-]+/?", parts.path):
        return "", f"https://www.tiktok.com{parts.path}"
    found = re.fullmatch(r"/(@[\w.-]*)/(video|photo)/(\d{8,24})/?", parts.path)
    return (found[3], f"https://www.tiktok.com/{found[1]}/{found[2]}/{found[3]}") if found else None


def read(work, session):
    # A photo post has no data under its own /photo/ address, but the same page under /video/ does.
    page = usable(session.get(work.url.replace("/photo/", "/video/"), {"Accept-Language": "en-US,en;q=0.9"}), NAME)
    source = re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', page.text(), re.S)
    try:
        detail = dig(json.loads(source[1]) if source else None, "__DEFAULT_SCOPE__", "webapp.video-detail")
    except ValueError:
        detail = None
    item = dig(detail, "itemInfo", "itemStruct")
    if not isinstance(item, dict) or not item.get("id"):
        if dig(detail, "statusCode") in {10204, 10215, 10216, 10222, 10231}:  # removed, under review, private, blocked region
            raise SaveError("not_found", "这条 TikTok 已删除、设为私密或在当前地区不可看。")
        raise SaveError("unexpected_response", "TikTok 的页面里没有这条作品，可能这次没有放行。")
    if str(item["id"]) != work.id:
        raise SaveError("target_mismatch", "TikTok 返回了另一条作品，没有保存。")
    video, stats = item.get("video") or {}, item.get("statsV2") or item.get("stats") or {}
    # Keep all official CDN alternatives per slide. A missing slide is not a complete gallery.
    slides = dig(item, "imagePost", "images")
    gallery = isinstance(slides, list) and bool(slides)
    images, mirrors, notes = [], {}, []
    for row in slides if gallery else []:
        links = [allowed(u, MEDIA) for u in addresses(dig(row, "imageURL", "urlList"))]
        links = [url for url in links if url]
        if links:
            images.append(links[0])
            mirrors[links[0]] = links[1:]
    if gallery and len(images) < len(slides):
        notes.append("images:partial")
    address = next((url for url in (video.get("playAddr"), video.get("downloadAddr")) if isinstance(url, str) and url), None)
    if not gallery and not address:
        notes.append("video:login_required")
    handle = clean(dig(item, "author", "uniqueId"))
    return Post(
        id=work.id, url=f"https://www.tiktok.com/@{handle or ''}/{'photo' if gallery else 'video'}/{work.id}",
        kind="images" if gallery else "video", title=clean(dig(item, "imagePost", "title")), body=prose(item.get("desc")) or "",
        author=clean(dig(item, "author", "nickname")), handle=handle, published_at=stamp(item.get("createTime")),
        images=images, mirrors=mirrors, videos=[address] if address and not gallery else [],
        cover=None if gallery else video.get("cover"), duration=None if gallery else video.get("duration") or None,
        captions=None if gallery else _captions(video, session), notes=notes,
        metrics=counts(views=stats.get("playCount"), likes=stats.get("diggCount"), comments=stats.get("commentCount"),
                       shares=stats.get("shareCount"), bookmarks=stats.get("collectCount")))


def _captions(video, session):
    """The spoken language first. TikTok marks its own speech recognition as ASR."""
    tracks = sorted(rows(video.get("subtitleInfos")), key=lambda row: row.get("Source") != "ASR")
    for row in tracks[:2]:
        try:
            answer = session.get(str(row.get("Url") or ""), {"Referer": REFERER}, hosts=MEDIA)
        except SaveError as exc:
            if exc.code in TRANSIENT:  # worth another run. Without a word the captions would be lost for good
                raise
            continue
        words = spoken(answer.text()) if answer.status == 200 else None
        if words:
            return words
    return None
