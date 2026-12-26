"""A public Facebook post or video, without a Facebook account."""

import re
import urllib.parse
from html.parser import HTMLParser

from ..files import SaveError
from ..net import allowed
from ..posts import Post, clean, headline, prose, stamp, usable
from .external_video import preview_gap, read_timeout, save_video, video

NAME = "Facebook"
HOSTS = ("facebook.com", "fb.watch")
MEDIA = ("fbcdn.net",)
REFERER = "https://www.facebook.com/"
SHORT = ("fb.watch",)
OWNER = r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}"
ID = r"(?:[0-9]{5,25}|pfbid[A-Za-z0-9]{10,100})"


def match(parts, query):
    path = parts.path.rstrip("/")
    if path in ("/plugins/video.php", "/plugins/post.php"):
        # Decode exactly one wrapper. No remote redirects, nested plugins or off-site hrefs.
        inner = allowed(query.get("href"), ("facebook.com",))
        if not inner or urllib.parse.urlsplit(inner).path.startswith("/plugins/"):
            return None
        return _identify(inner)
    if path in ("/story.php", "/permalink.php"):
        path = f"/{query.get('id', '')}/posts/{query.get('story_fbid', '')}"
    if path in ("/watch", "/video.php") and re.fullmatch(r"[0-9]{5,25}", query.get("v", "")):
        return query["v"], REFERER + "watch/?v=" + query["v"]
    post = re.fullmatch(rf"/({OWNER})/posts/(?:[^/]+/)?({ID})", path)
    if post:
        return post[2], f"{REFERER}{post[1]}/posts/{post[2]}"
    clip = re.fullmatch(rf"/(reel|{OWNER}/videos)/(?:[^/]+/)?([0-9]{{5,25}})", path)
    if clip:
        return clip[2], f"{REFERER}{clip[1]}/{clip[2]}/"
    return None


def _identify(url):
    try:
        safe = allowed(urllib.parse.urljoin(REFERER, url), ("facebook.com",))
    except ValueError:
        return None
    if safe:
        parts = urllib.parse.urlsplit(safe)
        return match(parts, dict(urllib.parse.parse_qsl(parts.query)))
    return None


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta, self.links, self.photos, self.text = {}, [], [], []
        self.depth = 0
        self.author, self.date, self.has_video = None, None, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("property"):
            self.meta[attrs["property"]] = attrs.get("content")
        if tag == "a" and attrs.get("href"):
            if not self.author and attrs.get("title") and re.fullmatch(
                    rf"(?:https://(?:www[.])?facebook[.]com)?/(?:watch/)?{OWNER}/?", attrs["href"].partition("?")[0]):
                self.author = clean(attrs["title"])
            link = _identify(attrs["href"])
            if link:
                self.links.append(link)
        if tag == "abbr" and not self.date:
            self.date = stamp(attrs.get("data-utime"))
        if tag == "video":
            self.has_video = True
        if tag == "div" and (self.depth or attrs.get("data-testid") == "post_message"):
            self.depth += 1
        if self.depth and tag in ("br", "p", "div"):
            self.text.append("\n")
        if tag == "img":
            url = allowed(attrs.get("src"), MEDIA)
            width = attrs.get("width") or ""
            if url and re.fullmatch(r"[0-9]{3,5}", width) and int(width) >= 300:
                self.photos.append(url)

    def handle_endtag(self, tag):
        if self.depth and tag == "div":
            self.depth -= 1

    def handle_data(self, text):
        if self.depth:
            self.text.append(text)


def _page(session, url):
    response = usable(session.get(url, {"User-Agent": "ContentArchive/1.0"}, timeout=read_timeout(session, 20)), NAME)
    page = _Page()
    page.feed(response.text())
    return page


def _preview(work, session, clip, problem):
    meta = _page(session, work.url).meta
    found = _identify(meta.get("og:url") or "")
    if not found or found[0] != work.id:
        if found:
            raise SaveError("target_mismatch", "Facebook 返回了另一条内容。")
        raise problem
    text = prose(meta.get("og:description"))
    title = clean(meta.get("og:title"))
    if title and len(title) > 160:
        title = headline(text or title)
    if not text and not title:
        raise problem
    notes = ["text:preview_only"]
    if clip:
        notes.append(preview_gap(problem))
    return Post(id=work.id, url=work.url, kind="video" if clip else "post", title=title, body=text or "",
                cover=allowed(meta.get("og:image"), MEDIA), notes=notes)


def read(work, session):
    if _identify(work.url) != (work.id, work.url):
        raise SaveError("target_mismatch", "Facebook 链接与作品编号不符。")
    if "/posts/" not in work.url:
        try:
            post = video(work, session, MEDIA, MEDIA)
        except SaveError as exc:
            if exc.code not in ("not_available", "missing_dependency", "tool_unavailable"):
                raise
            return _preview(work, session, True, exc)
        if post.title and len(post.title) > 160:
            post.title = headline(post.body or post.title)
        if not post.cover:
            try:
                preview = _preview(work, session, True, SaveError("not_available", "没有封面。"))
                post.cover = preview.cover
            except SaveError:
                pass
        return post

    url = REFERER + "plugins/post.php?href=" + urllib.parse.quote(work.url, safe="") + "&show_text=true"
    try:
        page = _page(session, url)
    except SaveError as exc:
        if exc.code not in ("http_error", "not_found"):
            raise
        return _preview(work, session, False, exc)
    text = prose("".join(page.text))
    photos = list(dict.fromkeys(page.photos))
    if page.links and not any(item[0] == work.id for item in page.links):
        raise SaveError("target_mismatch", "Facebook 插件返回了另一条内容。")
    if page.has_video:
        clip = next((url for code, url in page.links if code == work.id and "/posts/" not in url), None)
        if clip:
            return read(work._replace(url=clip), session)
    if not page.links or not (text or photos):
        return _preview(work, session, False, SaveError("not_available", "未找到可核对的 Facebook 公开帖子。"))
    notes = ["video:unavailable"] if page.has_video else []
    if text and text.endswith(("…", "...")):
        notes.append("text:preview_only")
    return Post(id=work.id, url=work.url, body=text or "", title=headline(text), images=photos, author=page.author,
                published_at=page.date, kind="images" if photos else "post", notes=notes)
