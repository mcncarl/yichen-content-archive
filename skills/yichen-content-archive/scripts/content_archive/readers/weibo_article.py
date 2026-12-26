"""Public Weibo headline articles. Parse only the named article, never its recommendations."""

import re
import urllib.parse
from html.parser import HTMLParser

from ..article import MarkdownBuilder
from ..files import SaveError
from ..net import allowed, recorded
from ..posts import Post, clean, counts, dig, stamp, usable

CARD = "https://card.weibo.com/article/m/"
PICTURES = ("sinaimg.cn",)
RESTRICTED = (
    "is_pay", "is_vclub", "is_checking", "is_read_only_app", "follow_to_read",
    "is_single_pay_new", "is_vclub_single_pay", "is_svip_pay", "is_svip_vclub_pay",
)


def match(parts, query):
    """Use a path-based canonical URL so redacting sharing parameters preserves the article ID."""
    host = parts.hostname
    mobile = re.fullmatch(r"/article/m/show/id/(\d+)/?", parts.path)
    if host == "card.weibo.com" and mobile:
        number = mobile[1]
    elif host in {"weibo.com", "www.weibo.com"} and parts.path.rstrip("/") == "/ttarticle/p/show":
        number = query.get("id", "")
    else:
        return None
    if re.fullmatch(r"230940[0-9]{16}", number):
        return "article-" + number, CARD + "show/id/" + number
    return None


def _public(text):
    return re.sub(r"https?://[^\s<>]+", lambda m: recorded(m[0]), text)


def _link(value):
    url = allowed(value, None)
    if not url:
        return ""
    parts = urllib.parse.urlsplit(url)
    if parts.hostname == "weibo.cn" and parts.path == "/sinaurl":
        url = allowed(urllib.parse.parse_qs(parts.query).get("u", [""])[0], None)
        if not url:
            return ""
        parts = urllib.parse.urlsplit(url)
    article = match(parts, {"id": urllib.parse.parse_qs(parts.query).get("id", [""])[0]})
    return article[1] if article else recorded(url)


class _Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.builder = MarkdownBuilder("story")
        self.partial = False
        self.cards = False

    def handle_starttag(self, tag, attrs):
        row = dict(attrs)
        if tag == "img" and not self.builder.skip_depth:
            url = allowed(row.get("data-src"), PICTURES) or allowed(row.get("src"), PICTURES)
            if not url:
                self.partial = True
                return
            url = url.replace("(", "%28").replace(")", "%29")
            attrs = [("src", url), ("alt", _public(row.get("alt") or "")), ("style", row.get("style") or "")]
        elif tag == "a":
            attrs = [("href", _link(row.get("href"))), ("style", row.get("style") or "")]
        elif tag == "card" and not self.builder.skip_depth:
            self.cards = True
        self.builder.start(tag, attrs)

    def handle_endtag(self, tag):
        self.builder.end(tag)

    def handle_data(self, data):
        self.builder.text(_public(data))


def read(work, session):
    number = work.id[len("article-"):]
    page = usable(session.get(CARD + "aj/detail?id=" + number,
                              {"Accept": "application/json", "Referer": work.url}), "微博头条文章")
    result = page.json()
    row = dig(result, "data")
    if str(dig(result, "code")) != "100000" or not isinstance(row, dict):
        raise SaveError("not_available", "微博没有返回这篇公开头条文章。")
    if row.get("object_id") != "1022:" + number:
        raise SaveError("target_mismatch", "微博返回了另一篇文章，没有保存。")
    if any(row.get(key) not in (None, "", False, 0, "0") for key in RESTRICTED):
        raise SaveError("not_available", "这篇头条文章标有阅读限制，已停止。")
    title, content = clean(row.get("title")), row.get("content")
    if not title or not isinstance(content, str):
        raise SaveError("unexpected_response", "微博头条文章缺少标题或正文。")
    parser = _Body()
    parser.feed(content)
    parser.close()
    builder = parser.builder
    builder.finish()
    body = builder.markdown().strip()
    if not body:
        raise SaveError("not_available", "这篇头条文章没有可保存的正文。")
    notes = []
    if parser.partial:
        notes.append("images:partial")
    if parser.cards:
        notes.append("text:embedded_card")
    if builder.videos:
        notes.append("video:unavailable")
    if builder.audios:
        notes.append("audio:unavailable")
    return Post(work.id, work.url, kind="article", title=title, body=body, images=builder.images, notes=notes,
                author=clean(dig(row, "userinfo", "screen_name")), published_at=stamp(row.get("create_at_unix")),
                cover=allowed(dig(row, "cover_img", "image", "url"), PICTURES), metrics=counts(views=row.get("read_count")))
