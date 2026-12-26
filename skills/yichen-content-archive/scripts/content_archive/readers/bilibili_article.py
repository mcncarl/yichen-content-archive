"""Public Bilibili columns. The content field contains either HTML or a sequence of editor operations."""

import json
import re
from html.parser import HTMLParser

from ..article import MarkdownBuilder
from ..files import SaveError
from ..net import allowed, recorded
from ..posts import Post, addresses, clean, counts, dig, stamp


def _picture(url):
    return allowed(url, ("hdslb.com",))


def _public(text):
    return re.sub(r"https?://[^\s<>]+", lambda m: recorded(m[0]), text)


class _Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out = MarkdownBuilder("column")
        self.gaps = []
        self.number = 0

    def handle_starttag(self, tag, attrs):
        if self.out.closed:
            return
        row = dict(attrs)
        if tag == "img" and not self.out.skip_depth:
            classes = (row.get("class") or "").split()
            if any(k in classes for k in ("video-card", "video-card-box")):
                self.gaps.append("video:unavailable")
            src = next((url for url in map(_picture, (row.get("data-src"), row.get("src"))) if url), None)
            if not src:
                self.gaps.append("images:partial")
                return
            attrs = [("src", src.replace("(", "%28").replace(")", "%29")), ("alt", _public(row.get("alt") or ""))]
        elif tag == "a":
            attrs = [("href", recorded(allowed(row.get("href"), None)))]
        self.out.start(tag, attrs)

    def handle_endtag(self, tag):
        if not self.out.closed:
            self.out.end(tag)

    def handle_data(self, data):
        if not self.out.closed:
            self.out.text(_public(data))

    def rich(self, ops):
        # The attributes attached to a newline describe the preceding paragraph.
        pending = []
        for op in ops:
            value = dig(op, "insert")
            attrs = dig(op, "attributes") or dig(op, "attribute") or {}
            if not isinstance(attrs, dict):
                attrs = {}
            if isinstance(value, str):
                for i, fragment in enumerate(value.split("\n")):
                    if i:
                        self._line(pending, attrs)
                        pending.clear()
                    if fragment:
                        pending.append((fragment, attrs))
                continue
            self._line(pending, {})
            self.number = 0
            pending.clear()
            if isinstance(value, dict) and "native-image" in value:
                photo = value["native-image"]
                self.handle_starttag("img", [("src", dig(photo, "url")), ("alt", clean(dig(photo, "alt")))])
            elif isinstance(value, dict) and "cut-off" in value:
                self.out.start("hr", [])
            elif isinstance(value, dict) and "video-card" in value:
                self.gaps.append("video:unavailable")
                self.out.text("[视频卡片，未下载]")
            else:
                self.gaps.append("text:unverified")
        self._line(pending, {})

    def _line(self, parts, attrs):
        if not parts:
            self.number = 0
            return
        heading = str(attrs.get("header"))
        block = "h" + heading if heading in {"1", "2", "3", "4", "5", "6"} else "p"
        if attrs.get("blockquote"):
            block = "blockquote"
        self.number = self.number + 1 if attrs.get("list") == "ordered" else 0
        if attrs.get("list") in ("ordered", "bullet"):
            block = "li"
            holder = "ol" if attrs["list"] == "ordered" else "ul"
            self.out.start(holder, [("start", str(self.number))] if self.number else [])
        self.out.start(block, [])
        for text, style in parts:
            marks = [tag for key, tag in (("bold", "strong"), ("italic", "em"), ("strike", "s")) if style.get(key)]
            href = allowed(style.get("link"), None)
            if href:
                self.handle_starttag("a", [("href", href)])
            for mark in marks:
                self.out.start(mark, [])
            self.handle_data(text)
            for mark in reversed(marks):
                self.out.end(mark)
            if href:
                self.out.end("a")
        self.out.end(block)
        if block == "li":
            self.out.end(holder)


def column(work, data):
    if str(data.get("id")) != work.id[2:]:
        raise SaveError("target_mismatch", "B 站返回了另一篇专栏，没有保存。")
    if data.get("private_pub") not in (None, 0) or data.get("state") not in (None, 0):
        raise SaveError("not_available", "这篇专栏未公开，没有保存。")
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        raise SaveError("not_available", "B 站没有提供专栏正文。")
    body = _Body()
    if data.get("type") == 3 or content.lstrip().startswith("{"):
        try:
            ops = dig(json.loads(content), "ops")
        except (ValueError, RecursionError):
            ops = None
        if not isinstance(ops, list):
            raise SaveError("unexpected_response", "无法识别这篇专栏的富文本。")
        body.rich(ops)
    elif data.get("type") in (None, 0):
        body.feed(content)
        body.close()
    else:
        raise SaveError("unexpected_response", "暂不支持这篇专栏的格式。")
    body.out.finish()
    md = body.out.markdown().strip()
    if not md:
        raise SaveError("not_available", "这篇专栏没有可读的正文。")
    if body.out.videos or data.get("cover_avid") not in (None, 0, "0", ""):
        body.gaps.append("video:unavailable")
    if body.out.audios:
        body.gaps.append("audio:unknown")
    covers = addresses(data.get("banner_url"), data.get("origin_image_urls"), data.get("image_urls"))
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    return Post(
        id=work.id, url=work.url, kind="article", title=clean(data.get("title")),
        author=clean(dig(data, "author", "name")), published_at=stamp(data.get("publish_time")),
        body=md, images=body.out.images, cover=next((u for u in map(_picture, covers) if u), None),
        notes=list(dict.fromkeys(body.gaps)),
        metrics=counts(views=stats.get("view"), likes=stats.get("like"), comments=stats.get("reply"),
                       shares=stats.get("share"), bookmarks=stats.get("favorite"), coins=stats.get("coin")))
