"""Instagram and Threads posts, read from the data their public pages carry."""

import re
from urllib.parse import urlsplit

from ..files import SaveError
from ..net import allowed
from ..posts import Post, addresses, clean, counts, dig, embedded, prose, rows, search, stamp, usable

HEADERS = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9",
           "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}
MEDIA = ("cdninstagram.com", "fbcdn.net")


def fetch(work, session, name):
    """(the fullest description of exactly the requested post, everything the page carries)."""
    page = usable(session.get(work.url, HEADERS), name)
    if re.search(r"/(?:accounts/)?login", page.url):
        raise SaveError("login_required", f"{name} 这次要求登录才能看，没有取到内容。")
    keys = ("caption", "carousel_media", "image_versions2", "video_versions", "taken_at", "user", "like_count", "text_post_app_info")
    data = embedded(page.text())
    found = list(search(data, lambda d: d.get("code") == work.id and any(k in d for k in keys)))
    if not found:
        raise SaveError("not_available", f"{name} 没有给出这条内容，可能已删除、不公开，也可能是暂时没有放行。")
    return max(found, key=lambda row: sum(row.get(key) is not None for key in keys)), data


def _photos(piece):
    """Keep full-frame alternatives only. Feeds also include unrelated square thumbnail crops."""
    choices = []
    ratio = None
    for row in rows(dig(piece, "image_versions2", "candidates")):
        url = allowed(row.get("url"), MEDIA)
        if not url:
            continue
        width, height = row.get("width"), row.get("height")
        size = all(type(n) is int and 0 < n <= 100000 for n in (width, height))
        if not choices:
            choices.append(url)
            ratio = width / height if size else None
        elif size and ratio and abs((width / height) / ratio - 1) < 0.01 and max(width, height) >= 640:
            choices.append(url)
    # Instagram carousels can omit every candidate's dimensions. The piece's own display
    # image can still serve as a backup when it names the very same asset.
    display = allowed(piece.get("display_uri"), MEDIA)
    if display and (not choices or urlsplit(display).path == urlsplit(choices[0]).path):
        choices.append(display)
    return addresses(choices)[:3]


def media(row, mirrors, gaps):
    """Pictures, videos and covers of one post in their own order."""
    images, videos, covers = [], [], []
    carousel = rows(row.get("carousel_media"))
    for piece in carousel or [row]:
        clips = addresses([allowed(one.get("url"), MEDIA) for one in rows(piece.get("video_versions"))])
        photos = _photos(piece)
        if clips or piece.get("media_type") == 2:
            if clips:
                videos.append(clips[0])
                if len(clips) > 1:
                    mirrors[clips[0]] = clips[1:3]
            else:
                gaps.append("video:unavailable")
            covers.extend(photos[:1])
        elif photos:
            images.append(photos[0])
            if len(photos) > 1:
                mirrors[photos[0]] = photos[1:]
        elif carousel:
            gaps.append("images:partial")
    return images, videos, covers


def text(row):
    caption = row.get("caption")
    return prose(caption.get("text") if isinstance(caption, dict) else caption)


def post(work, row, url, **changes):
    mirrors, gaps = {}, []
    images, videos, covers = media(row, mirrors, gaps)
    info = row.get("text_post_app_info") if work.platform == "threads" else None
    replies = row.get("comment_count")
    if replies is None:
        replies = dig(info, "direct_reply_count")
    views = row.get("play_count") if row.get("play_count") is not None else row.get("view_count")
    if not (text(row) or images or videos or covers):
        raise SaveError("not_available", "页面只给出了作者，没有给出内容。")
    fields = dict(
        id=work.id, url=url, kind="video" if videos or covers else "images" if images else "post", body=text(row) or "",
        author=clean(dig(row, "user", "full_name")) or clean(dig(row, "user", "username")),
        handle=clean(dig(row, "user", "username")), published_at=stamp(row.get("taken_at")), images=images, videos=videos,
        cover=covers[0] if covers else None, duration=int(row.get("video_duration") or 0) or None,
        mirrors=mirrors, notes=list(dict.fromkeys(gaps)),
        metrics=counts(likes=row.get("like_count"), comments=replies, views=views,
                       shares=dig(info, "repost_count"), quotes=dig(info, "quote_count")))
    fields.update(changes)
    return Post(**fields)
