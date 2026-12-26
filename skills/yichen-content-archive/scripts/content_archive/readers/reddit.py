"""One public submission from PullPush's historical index, with media served by Reddit."""

import html
import re
from urllib.parse import urlsplit

from ..files import SaveError
from ..net import allowed, recorded
from ..posts import Post, clean, counts, dig, prose, rows, stamp, usable
from .reddit_media import clip_url, save_video

NAME = "Reddit"
HOSTS = ("reddit.com", "redd.it")
SHORT = ()  # redd.it/<id> already names the submission
READER = ("api.pullpush.io",)
IMAGES = ("i.redd.it", "preview.redd.it")
MEDIA = (*IMAGES, "v.redd.it")
REFERER = "https://www.reddit.com/"
INDEX = "https://api.pullpush.io/reddit/search/submission/?size=1&ids="


def match(parts, query):
    host = (parts.hostname or "").lower()
    if host == "redd.it":
        found = re.fullmatch(r"/([a-z0-9]{4,12})/?", parts.path, re.I)
        return (found[1].lower(), REFERER + "comments/" + found[1].lower()) if found else None
    if not re.fullmatch(r"(?:(?:www|old|new|m|[a-z]{2})\.)?reddit\.com", host):
        return None
    # A link to a particular comment or a user is not a request for the parent post.
    found = re.fullmatch(r"/(?:(r/[a-z0-9_]{1,30}/)?comments|gallery)/([a-z0-9]{4,12})(?:/[^/]+)?/?", parts.path, re.I)
    if found and "comment" not in query:
        return found[2].lower(), REFERER + (found[1] or "").lower() + "comments/" + found[2].lower()
    return None


def _image(url):
    return allowed(html.unescape(url), IMAGES) if isinstance(url, str) else None


# In text posts Reddit places its inline pictures as bare URLs between paragraphs.
# A link to an arbitrary picture in prose is not proof that it belongs to this post.
_INLINE = re.compile(r"(?im)^[ \t]*(?:!\[([^\]\n]*)\]\()?(https?://(?:preview|i)\.redd\.it/([\w-]+)\.[a-z]{3,4}(?:\?[^\s)<>]*)?)\)?[ \t]*$")
_SIGNED = re.compile(r"(?i)(https?://(?:preview|i)\.redd\.it/[^\s\]()<>?]+)\?[^\s\]()<>]+")


def _inline(post, item, original):
    metadata = item.get("media_metadata")
    if not isinstance(metadata, dict):
        return
    seen = {}
    signed = {match[1]: match[0] for match in _SIGNED.finditer(original)}

    def insert(match):
        alt, address, key = match.groups()
        entry = dig(metadata, key)
        if not isinstance(entry, dict) or entry.get("e") not in ("Image", "AnimatedImage"):
            return match[0]
        if entry.get("status") not in (None, "valid"):
            post.notes.append("images:partial")
            return match[0]
        if key not in seen:
            source = entry.get("s")
            variants = [_image(dig(source, kind)) for kind in ("gif", "u")] + [_image(signed.get(address, address))]
            choices = list(dict.fromkeys(url for url in variants if url and
                           urlsplit(url).path.rsplit("/", 1)[-1].split(".")[0] == key))
            if not choices:
                post.notes.append("images:partial")
                return match[0]
            seen[key] = choices[0]
            post.images.append(choices[0])
            if choices[1:]:
                post.mirrors[choices[0]] = choices[1:]
        return f"![{alt or ''}]({seen[key]})"

    post.body = _INLINE.sub(insert, post.body)
    if post.images:
        post.kind = "images"
    post.notes = list(dict.fromkeys(post.notes))


def _submission(work, session):
    result = usable(session.get(INDEX + work.id, hosts=READER), "PullPush").json()
    if not isinstance(dig(result, "data"), list):
        raise SaveError("unexpected_response", "Reddit 存档没有返回可识别的数据。")
    item = next((row for row in rows(result["data"]) if row.get("id") == work.id), None)
    if not item:
        raise SaveError("not_available", "公开存档没有收录这条 Reddit 帖子。")
    group = re.match(r"/r/([^/]+)/", urlsplit(work.url).path)
    if group and group[1].lower() != str(item.get("subreddit")).lower():
        raise SaveError("not_available", "存档中的 Reddit 社区与链接不符。")
    if (item.get("subreddit_type") not in (None, "public", "restricted") or item.get("is_robot_indexable") is False
            or any(item.get(field) for field in ("removed_by_category", "removed_by", "banned_by", "removed", "deleted",
                                                 "quarantine", "over_18", "author_is_blocked", "hidden"))
            or any(re.match(r"^\[(?:deleted|removed)(?:\]| )", str(item.get(key)).strip(), re.I)
                   for key in ("selftext", "title", "author"))):
        raise SaveError("not_available", "这条 Reddit 帖子已删除、隐藏或受限。")
    return item


def read(work, session):
    item = _submission(work, session)
    text = prose(html.unescape(clean(item.get("selftext")) or "")) or ""
    title = clean(html.unescape(clean(item.get("title")) or ""))
    post = Post(work.id, work.url, title=title, body=_SIGNED.sub(r"\1", text), author=clean(item.get("author")),
                published_at=stamp(item.get("created_utc")), notes=["source:pullpush_snapshot"],
                metrics=counts(score=item.get("score"), comments=item.get("num_comments")))
    dest = item.get("url_overridden_by_dest") or item.get("url")
    video = dig(item, "secure_media", "reddit_video") or dig(item, "media", "reddit_video")
    gallery = rows(dig(item, "gallery_data", "items"))
    if item.get("is_video") or video:
        post.kind = "video"
        post.cover = _image(dig(item, "preview", "images", 0, "source", "url")) or _image(item.get("thumbnail"))
        address = clip_url(dig(video, "fallback_url"))
        if address:
            post.videos = [address]
            audio = dig(video, "has_audio")
            manifest = dig(video, "dash_url")
            session.memory.setdefault("reddit_videos", {})[address] = (audio, manifest)
            if audio is None and not manifest:
                post.notes.append("audio:unknown")
            duration = dig(video, "duration")
            if isinstance(duration, (int, float)) and 0 < duration < 86400:
                post.duration = int(duration)
        else:
            post.notes.append("video:unavailable")
    elif gallery or item.get("is_gallery"):
        post.kind = "images"
        for frame in gallery:
            source = dig(item, "media_metadata", clean(frame.get("media_id")), "s")
            image = _image(dig(source, "gif")) or _image(dig(source, "u"))
            if image:
                post.images.append(image)
                caption = prose(frame.get("caption")) or ""
                post.body = "\n\n".join(value for value in (post.body, f"![]({image})", caption) if value)
        if not gallery or len(post.images) < len(gallery):
            post.notes.append("images:partial")
    elif item.get("is_self"):
        _inline(post, item, text)
    elif _image(dest):
        post.kind = "images"
        post.images = [_image(dest)]
    elif allowed(dest, None):
        link = recorded(allowed(dest, None))
        if urlsplit(link).hostname not in {"www.reddit.com", "reddit.com"}:
            post.body = "\n\n".join(value for value in (post.body, prose(link)) if value)
        if item.get("post_hint") == "image":
            post.notes.append("images:partial")
    if not (post.title or post.body or post.images or post.videos):
        raise SaveError("not_available", "公开存档里没有可保存的 Reddit 内容。")
    return post
