"""One public Zhihu entity, or an editorial story from Zhihu Daily."""

import json
import re
from html.parser import HTMLParser

from .. import article
from ..files import SaveError
from ..net import allowed, recorded
from ..posts import Post, clean, counts, dig, stamp, usable

try:
    from . import zhihu_browser
except ImportError:  # this build cannot read visible pages
    zhihu_browser = None

NAME = "知乎"
HOSTS = ("zhihu.com",)
MEDIA = ("zhimg.com",)
REFERER = "https://www.zhihu.com/"
SHORT = ()
DAILY = "https://daily.zhihu.com"
KINDS = {"answer": "answers", "article": "articles", "question": "questions"}


def match(parts, query):
    host = parts.hostname
    if host == "daily.zhihu.com":
        found = re.fullmatch(r"/story/([1-9][0-9]{0,23})/?", parts.path)
        if found:
            return "daily-" + found[1], f"{DAILY}/story/{found[1]}"
    if host == "zhuanlan.zhihu.com":
        found = re.fullmatch(r"/p/([1-9][0-9]{0,23})/?", parts.path)
        if found:
            return "article-" + found[1], f"https://zhuanlan.zhihu.com/p/{found[1]}"
    if host in ("zhihu.com", "www.zhihu.com", "m.zhihu.com"):
        found = re.fullmatch(r"/(?:question/([1-9][0-9]{0,23})/)?(answer|question)/([1-9][0-9]{0,23})/?", parts.path)
        if found and (not found[1] or found[2] == "answer"):
            return f"{found[2]}-{found[3]}", REFERER + parts.path.strip("/")
    return None


def _public(text):
    """Do not turn temporary tokens on pasted links into part of the permanent copy."""
    return re.sub(r"https?://[^\s<>]+", lambda m: recorded(m[0]), text)


class _Body(HTMLParser):
    """Use the article converter for structure. In Daily, only div.content holds the selected answer(s)."""

    def __init__(self, daily):
        super().__init__()
        self.daily = daily
        self.builder = article.MarkdownBuilder("story")
        self.depth = 0
        self.byline = False
        self.authors = []
        self.mirrors = {}
        self.lost_image = False

    def handle_starttag(self, tag, attrs):
        row = dict(attrs)
        if self.daily:
            classes = (row.get("class") or "").split()
            if tag == "div" and (self.depth or "content" in classes):
                self.depth += 1
            if not self.depth:
                if tag == "span" and "author" in classes:
                    self.byline = True
                return
        if tag == "img" and not self.builder.skip_depth:
            sources = [allowed(row.get(k), MEDIA) for k in ("data-original", "data-actualsrc", "data-src", "src")]
            links = list(dict.fromkeys(link.replace("(", "%28").replace(")", "%29") for link in sources if link))
            if not links:
                self.lost_image = True
                return
            # A Zhihu GIF cover identifies the animation by the same CDN asset id.
            if row.get("alt") == "动图封面":
                poster = re.fullmatch(r"(https://[a-z0-9.-]+\.zhimg\.com/(?:[0-9]+/)?v2-[0-9a-f]{32})_\w+\.jpg", links[0])
                if poster:
                    links.insert(0, poster[1] + "_b.gif")
                    row["alt"] = "动图"
                elif not links[0].endswith(".gif"):
                    self.lost_image = True
            self.mirrors[links[0]] = links[1:]
            attrs = [("src", links[0]), ("alt", _public(row.get("alt") or "")), ("style", row.get("style") or "")]
        elif tag == "a":
            attrs = [("href", recorded(allowed(row.get("href"), None)))]
        self.builder.start(tag, attrs)

    def handle_endtag(self, tag):
        if self.daily and not self.depth:
            if tag == "span":
                self.byline = False
            return
        self.builder.end(tag)
        if self.daily and tag == "div":
            self.depth -= 1

    def handle_data(self, data):
        if not self.daily or self.depth:
            self.builder.text(_public(data))
        elif self.byline and clean(data):
            self.authors.append(clean(data).rstrip("，,"))


def _entry(page, kind, number, work):
    if kind == "daily":
        row = page.json()
        if not isinstance(row, dict) or row.get("id") is None:
            raise SaveError("not_available", "知乎日报没有给出这篇文章。")
    else:
        html = page.text()
        script = re.search(r"""<script\b[^>]*\sid\s*=\s*["']js-initialData["'][^>]*>(.*?)</script>""", html, re.S)
        if not script and re.search(r"安全验证|访问受限|验证码|captcha|验证后继续", html, re.I):
            raise SaveError("blocked_or_verification", "知乎要求验证，未取得正文。")
        try:
            state = json.loads(script[1]) if script else None
        except (ValueError, RecursionError):
            state = None
        row = dig(state, "initialState", "entities", KINDS[kind], number)
        if not isinstance(row, dict):
            raise SaveError("not_available", "知乎页面没有给出这条内容的正文，可能需要登录或验证。", no_body=True)
        if kind == "answer" and "/question/" in work.url:
            question = row.get("question")
            qid = question.get("id") if isinstance(question, dict) else question
            if qid is not None and str(qid) != work.url.split("/question/")[1].split("/")[0]:
                raise SaveError("target_mismatch", "知乎返回的回答属于另一个问题，没有保存。")
        if row.get("isPaid") or row.get("isVisible") is False or row.get("isTruncated"):
            raise SaveError("not_available", "知乎没有公开完整正文，没有保存摘要。")
    if str(row.get("id", number)) != number:
        raise SaveError("target_mismatch", "知乎返回了另一条内容，没有保存。")
    return row


def _daily_metrics(session, number):
    try:
        page = session.get(f"{DAILY}/api/4/story-extra/{number}", timeout=8, follow=False)
    except SaveError:  # Metadata is optional, do not lose the article.
        return {}
    data = page.json() if page.status == 200 else None
    return counts(likes=dig(data, "popularity"), comments=dig(data, "comments"))


def read(work, session):
    kind, number = work.id.split("-", 1)
    daily = kind == "daily"
    page = session.get(f"{DAILY}/api/4/news/{number}" if daily else work.url)
    browser = zhihu_browser and session.memory.get("zhihu_browser") and kind in {"answer", "article"}
    if browser and page.status in (401, 403):
        return zhihu_browser.read(work, session, _Body)
    if page.status == 403:
        if daily:
            raise SaveError("blocked_or_verification", "知乎拒绝了这次匿名读取，没有取得正文。", http_status=403)
        # Asking again later does not help here, so the platform need not rest.
        raise SaveError("login_required", "知乎的这条内容只给登录的人看，免费读不到。", http_status=403)
    try:
        row = _entry(usable(page, NAME), kind, number, work)
    except SaveError as exc:
        if browser and exc.details.get("no_body"):
            return zhihu_browser.read(work, session, _Body)
        raise
    source = row.get("body" if daily else "detail" if kind == "question" else "content")
    if browser and not clean(source):
        return zhihu_browser.read(work, session, _Body)
    body = _Body(daily)
    try:
        if isinstance(source, str):
            body.feed(source.encode("utf-16", "surrogatepass").decode("utf-16", "ignore"))
        body.close()
    except (AssertionError, ValueError):
        raise SaveError("unexpected_response", "知乎返回的正文格式异常，没有保存。") from None
    builder = body.builder
    builder.finish()
    if not (builder.text_chars or builder.images) or (daily and body.depth):
        raise SaveError("not_available", "知乎没有给出这条内容的正文或配图，没有保存标题或推荐内容。")
    notes = []
    if builder.videos:
        notes.append("video:unavailable")
    if builder.audios:
        notes.append("audio:unavailable")
    if body.lost_image:
        notes.append("images:partial")
    author = "、".join(dict.fromkeys(body.authors)) if daily else dig(row, "author", "name")
    metrics = _daily_metrics(session, number) if daily else counts(likes=row.get("voteupCount"), comments=row.get("commentCount"))
    return Post(
        id=work.id, url=work.url, kind="article", title=clean(row.get("title") or dig(row, "question", "title")),
        author=clean(author), published_at=stamp(row.get("createdTime")), body=builder.markdown().strip(),
        images=builder.images, mirrors=body.mirrors, cover=allowed(clean(row.get("image") if daily else row.get("titleImage")), MEDIA),
        metrics=metrics, notes=notes)
