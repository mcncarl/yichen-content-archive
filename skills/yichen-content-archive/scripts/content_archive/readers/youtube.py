"""One public YouTube video. No playlist, channel or search expansion."""

import re
import urllib.parse

from ..files import SaveError
from ..net import allowed
from ..posts import Post, clean, dig, usable
from .external_video import preview_gap, read_timeout, save_video, video

NAME = "YouTube"
HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
MEDIA = ("ytimg.com", "googlevideo.com")
REFERER = "https://www.youtube.com/"
SHORT = ()  # youtu.be carries the complete video ID


def match(parts, query):
    path = parts.path.rstrip("/")
    if parts.hostname in ("youtu.be", "www.youtu.be"):
        code = path[1:]
    elif path == "/watch":
        code = query.get("v", "")
    else:
        found = re.fullmatch(r"/(?:shorts|embed|live|v)/([^/]+)", path)
        code = found[1] if found else ""
    if re.fullmatch(r"[a-zA-Z0-9_-]{11}", code):
        return code, REFERER + "watch?v=" + code
    return None


def read(work, session):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", work.id) or work.url != REFERER + "watch?v=" + work.id:
        raise SaveError("target_mismatch", "YouTube 链接与视频编号不符。")
    try:
        post = video(work, session, MEDIA, ("youtube.com",))
    except SaveError as exc:
        if exc.code not in ("missing_dependency", "tool_unavailable", "not_available"):
            raise
        # With only the public embed preview, do not promise video or full text.
        endpoint = REFERER + "oembed?" + urllib.parse.urlencode({"url": work.url, "format": "json"})
        data = usable(session.get(endpoint, timeout=read_timeout(session, 20)), NAME).json()
        title = clean(dig(data, "title"))
        if not title or dig(data, "type") != "video":
            raise
        post = Post(id=work.id, url=work.url, title=title, kind="video", author=clean(data.get("author_name")),
                    notes=["text:preview_only", preview_gap(exc)], cover=allowed(data.get("thumbnail_url"), MEDIA))
    post.cover = post.cover or f"https://i.ytimg.com/vi/{work.id}/hqdefault.jpg"
    return post
