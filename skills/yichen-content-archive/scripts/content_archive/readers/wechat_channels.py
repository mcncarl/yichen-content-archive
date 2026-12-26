"""WeChat Channels cards, with opt-in ways to the film of a single work."""

import json
import re
import sys
from itertools import chain
from urllib.parse import parse_qs

from .. import media
from ..files import SaveError
from ..net import Session, allowed, recorded
from ..posts import Post, clean, counts, dig, prose, stamp, usable

try:
    from . import channels_film
except ImportError:  # left out of this build
    channels_film = None

NAME = "视频号"
HOSTS = ("weixin.qq.com",)
MEDIA = ("finder.video.qq.com", "finderpic.video.qq.com", "finderpic.weixin.qq.com", "qpic.cn")
REFERER = "https://channels.weixin.qq.com/"
SHORT = ()
SHARE = "https://weixin.qq.com/sph/"
PREVIEW = "https://channels.weixin.qq.com/finder-preview"
FILMS = ["source:" + name for name in channels_film.WAYS] if channels_film else []  # which way delivered a film
FILM = PREVIEW + "/pages/sph?id="  # names the film of a card inside an article, the share link stays a link


def match(parts, query):
    if parts.hostname == "weixin.qq.com":
        found = re.fullmatch(r"/sph/([A-Za-z0-9_-]{1,128})/?", parts.path)
        if found:
            return found[1], SHARE + found[1]
    if parts.hostname == "channels.weixin.qq.com" and parts.path.rstrip("/") == "/finder-preview/pages/sph":
        ids = parse_qs(parts.query, keep_blank_values=True).get("id", [])
        if len(ids) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", ids[0]):
            return ids[0], SHARE + ids[0]
    return None


def preview(work, session, *, video_only=False):
    """First-party metadata only, even when an independent work opted into resolution."""
    headers = {"Content-Type": "application/json", "Origin": REFERER.rstrip("/"), "Referer": f"{PREVIEW}/pages/sph?id={work.id}"}
    body = json.dumps({"baseReq": {"generalToken": ""}, "shortUri": work.id}).encode()
    page = session.get(PREVIEW + "/api/feed/get_feed_info", headers, data=body, follow=False)
    if page.status != 201:  # A successful request can return 200 or 201.
        usable(page, NAME)
    reply = page.json()
    data = dig(reply, "data")
    feed = dig(data, "feedInfo")
    if (str(dig(reply, "errCode")) != "0" or dig(data, "errMsg", "type") not in (None, 0, "0")
            or not isinstance(feed, dict)):
        raise SaveError("not_available", "视频号没有开放这张分享卡片，请检查分享链接是否仍有效。")
    if video_only and feed.get("picInfo"):
        raise SaveError("not_available", "这是图文分享，无法和视频卡片对应。")
    # Most cards do not echo the short code. A nonce, export id or author id is not that code.
    if any(item.get("shortUri", work.id) != work.id for item in (reply, data, feed)):
        raise SaveError("target_mismatch", "视频号返回了另一张分享卡片，没有保存。")
    text = clean(feed.get("description")) or clean(dig(feed, "objectDesc", "description"))
    text = re.sub(r"https?://[^\s<>]+", lambda m: recorded(m[0]), text or "").strip()
    if not text:
        raise SaveError("not_available", "视频号没有返回公开的作品描述，无法确认这张分享卡片。")
    metrics = {}
    for name, field in (("likes", "likeCount"), ("bookmarks", "favCount"), ("shares", "forwardCount"), ("comments", "commentCount")):
        metrics[name] = feed.get(field) if feed.get(field) is not None else feed.get(field + "Fmt")
    return Post(
        id=work.id, url=work.url, kind="preview", body=prose(text),
        author=clean(dig(data, "authorInfo", "nickname") or dig(data, "contact", "nickname")),
        published_at=stamp(feed.get("createtime") or feed.get("createTime")), metrics=counts(**metrics),
        cover=allowed(clean(feed.get("coverUrl")), MEDIA), notes=["text:preview_only", "video:unavailable"])


def read(work, session):
    post, memory = preview(work, session), session.memory
    choice = memory.get("channels_resolver")
    if not choice or not channels_film or not post.author or work.url != SHARE + post.id:
        return post
    ways = channels_film.find(post.url, post.author, post.body.replace("&lt;", "<"), choice, memory, memory.get("deadline", float("inf")))
    first = next(ways, None)
    if not first:
        post.notes.append("resolver:failed")
        return post
    # Persist the canonical share link only. Even the media path can contain a short-lived credential.
    memory["channels_ways"] = (post.url, chain([first], ways))
    post.kind, post.videos, post.notes = "video", [post.url], ["source:" + first[0]]
    return post


def save_video(session, url, path, megabytes, deadline):
    target, ways = session.memory.pop("channels_ways", (None, ()))  # used up, so a second attempt cannot reach a paid way
    if target != url:
        raise SaveError("not_available", "视频号播放地址不可用。")
    return take(session, ways, path, megabytes, deadline)


def take(session, ways, path, megabytes, deadline):
    """Store the file of the first way that delivers a whole one, and remember which it was."""
    failed, paid = None, False
    for name, urls in ways:
        paid = paid or name in channels_film.KEYS
        try:
            done = media.save_video(session, sys.modules[__name__], urls, path, megabytes, deadline, direct=True)
        except SaveError as exc:
            if exc.code in {"video_too_large", "out_of_time", "write_failed"}:
                raise
            failed = failed or exc
        else:
            session.memory["channels_source"] = name
            return done
    if failed and not paid:
        raise failed
    raise SaveError("not_available", "没有取得这条视频号的正片。")  # a paid way is asked again only when the user says so
