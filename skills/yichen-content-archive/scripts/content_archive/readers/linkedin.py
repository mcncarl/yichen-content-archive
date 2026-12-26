"""Public LinkedIn posts and Pulse articles, without the recommendations that follow them."""

import json
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit

from ..files import SaveError
from ..net import allowed
from ..posts import Post, addresses, clean, counts, dig, prose, rows, stamp, usable

NAME = "LinkedIn"
HOSTS = ("linkedin.com",)
MEDIA = ("media.licdn.com", "dms.licdn.com")
REFERER = "https://www.linkedin.com/"
SHORT = ()


def match(parts, query):
    path = unquote(parts.path).rstrip("/")
    # Embeds name the same activity. Its normal feed page supplies author, date and full text.
    if path.startswith("/embed/feed/update/urn:li:activity:"):
        path = path[len("/embed"):]
    found = re.fullmatch(r"/(?:posts/[\w.-]+[-_]activity-|feed/update/urn:li:activity:)([0-9]{12,21})(?:-[\w-]+)?", path)
    if found:
        return found[1], REFERER + quote(path[1:], safe="/:")
    pulse = re.fullmatch(r"/pulse/([\w.-]{2,240})", path)
    if pulse and pulse[1] not in {"..", "articles", "topics"}:
        return "pulse-" + pulse[1], REFERER + quote(path[1:])
    return None


def _image(value):
    return allowed(value, ("media.licdn.com",))


class _Page(HTMLParser):
    """Only follow the first article. Video pages often have ten more with identical markup."""

    def __init__(self, embed=False):
        super().__init__()
        self.meta, self.schema, self.canonical = {}, [], None
        self.blocks, self.images, self.videos = [], [], []
        self.embed, self.poster = embed, None
        self.done, self.article, self.script = False, 0, False
        self.capture, self.text = None, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            self.meta.setdefault(attrs.get("property") or attrs.get("name"), attrs.get("content"))
        elif tag == "link" and attrs.get("rel") == "canonical":
            self.canonical = attrs.get("href")
        elif tag == "script":
            self.script = attrs.get("type") == "application/ld+json"
        if self.done:
            return
        if tag == "article":
            self.article += 1
        if self.article > 1:
            return
        marker = attrs.get("data-test-id")
        embedded_text = self.embed and tag == "p" and not self.blocks and "attributed-text-segment-list__content" in (attrs.get("class") or "").split()
        if embedded_text or marker in {"main-feed-activity-card__commentary", "publishing-text-block", "publishing-image-block-caption"}:
            self.capture, self.text = tag, []
        elif self.capture and tag in {"br", "p", "li", "h2", "h3"}:
            self.text.append("\n")
        elif tag == "img":
            url = _image(attrs.get("data-delayed-url") or attrs.get("src"))
            if url and "/article-inline" in urlsplit(url).path:
                self.images.append(url)
                self.blocks.append(f"![]({url})")
            elif url and "/feedshare-" in urlsplit(url).path and "/feedshare-thumbnail" not in url:
                self.images.append(url)
        elif tag == "video" and attrs.get("data-sources"):
            self.poster = _image(attrs.get("data-poster-url"))
            try:
                sources = rows(json.loads(attrs["data-sources"]))
            except ValueError:
                return
            for row in sources:
                source = allowed(row.get("src"), ("dms.licdn.com",))
                if source and row.get("type") == "video/mp4":
                    self.videos.append(source)

    def handle_data(self, data):
        if self.script:
            try:
                value = json.loads(data)
                self.schema.extend(rows(value if isinstance(value, list) else [value]))
            except ValueError:
                pass
        elif self.capture and self.article <= 1:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False
        if self.done:
            return
        if tag == "article":
            self.article -= 1
            self.done = self.article == 0
        if self.capture == tag:
            text = prose("".join(self.text))
            if text:
                self.blocks.append(text)
            self.capture = None


def _identity(url):
    url = allowed(url, HOSTS)
    return match(urlsplit(url), {}) if url else None


def _embedded(work, url, session):
    # Some pages put nineteen video URLs in recommendation scripts. The public embed
    # named by this post has one player and a canonical activity ID of its own.
    expected = REFERER + "embed/feed/update/urn:li:activity:" + work.id
    if not isinstance(url, str) or url.partition("?")[0].rstrip("/") != expected:
        return None
    try:
        reply = usable(session.get(expected, follow=False), NAME)
    except SaveError:
        return None
    page = _Page(embed=True)
    page.feed(reply.text())
    page.close()
    identity = _identity(page.canonical)
    return page if identity and identity[0] == work.id else None


def _date(value):
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp(date.timestamp()) if date.tzinfo else None
    except (AttributeError, ValueError, TypeError, OverflowError, OSError):
        return None


def _duration(value):
    found = re.fullmatch(r"PT(?:(\d{1,5})H)?(?:(\d{1,2})M)?(?:(\d{1,2})S)?", str(value))
    if found:
        return sum(int(part or 0) * factor for part, factor in zip(found.groups(), (3600, 60, 1))) or None
    return None


def read(work, session):
    reply = usable(session.get(work.url), NAME)
    if re.match(r"/(?:authwall|login|signup|checkpoint)(?:/|$)", urlsplit(reply.url).path):
        raise SaveError("login_required", "LinkedIn 要求登录，未取得这条内容。")
    parser = _Page()
    parser.feed(reply.text())
    parser.close()
    pulse = work.id.startswith("pulse-")
    types = {"Article", "BlogPosting", "NewsArticle"} if pulse else {"SocialMediaPosting", "VideoObject"}
    info = next((row for row in parser.schema if str(row.get("@type")) in types), {})
    meta = parser.meta
    links = [_identity(url) for url in (parser.canonical, meta.get("og:url"), info.get("url"), info.get("@id")) if url]
    matches = [item for item in links if item]
    if not matches or any(item[0] != work.id for item in matches):
        raise SaveError("not_available", "LinkedIn 页面与链接中的作品不符，已停下。")
    if str(info.get("isAccessibleForFree")).lower() == "false":
        raise SaveError("login_required", "LinkedIn 没有公开这篇文章。")
    video = info.get("@type") == "VideoObject"
    if video and not parser.videos and not allowed(info.get("contentUrl"), ("dms.licdn.com",)):
        embedded = _embedded(work, info.get("embedUrl"), session)
        if embedded:
            parser.videos, parser.poster = embedded.videos, embedded.poster
            parser.blocks = parser.blocks or embedded.blocks
    body = "\n\n".join(parser.blocks)
    schema_body = prose(info.get("articleBody"))
    notes = []
    if schema_body and not pulse and len(schema_body) > len(body):
        body = schema_body
    # Pulse can serve an article shell with only a hero image or inline placeholders.
    if not body or (pulse and not any(block.strip() and not block.startswith("![](") for block in parser.blocks)):
        text = schema_body or prose(meta.get("og:description")) or prose(meta.get("description")) or prose(info.get("text"))
        if pulse and not text:
            raise SaveError("not_available", "LinkedIn 只返回了文章封面或配图，没有正文。")
        if text and not schema_body:
            notes.append("text:preview_only")
        body = "\n\n".join(part for part in (text, body) if part)
    image = parser.poster or _image(dig(info, "image", "url")) or _image(info.get("image")) or _image(meta.get("og:image"))
    images = addresses(parser.images) or ([] if video else addresses(image))
    clips = addresses(parser.videos, allowed(info.get("contentUrl"), ("dms.licdn.com",)))
    if video and not clips:
        notes.append("video:unavailable")
    if not (body or images or clips):
        raise SaveError("not_available", "LinkedIn 没有给出可保存的内容。")
    author = clean(dig(info, "author", "name")) or clean(dig(info, "creator", "name")) or clean(meta.get("author"))
    likes = next((item.get("userInteractionCount") for item in rows(info.get("interactionStatistic"))
                  if str(item.get("interactionType")).endswith("/LikeAction")), None)
    return Post(work.id, matches[0][1], kind="article" if pulse else "video" if video or clips else "post",
                title=clean(info.get("headline")) or clean(meta.get("og:title")), author=author, body=body or "",
                published_at=_date(info.get("datePublished") or meta.get("article:published_time")),
                images=images, videos=clips[:1], smaller={clips[0]: clips[1:]} if clips else {},
                captions=prose(info.get("transcript")) if video else None,
                duration=_duration(info.get("duration")), cover=image if image not in images and (video or pulse) else None,
                metrics=counts(likes=likes, comments=info.get("commentCount")), notes=notes)
