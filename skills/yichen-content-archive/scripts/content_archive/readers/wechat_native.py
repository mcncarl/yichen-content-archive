"""Match public WeChat video renditions to IDs extracted from the article body.

Only the caller that fetches media should see these short-lived addresses.
"""

import re
from html.parser import HTMLParser
from typing import Dict, Iterable, List, NamedTuple
from urllib.parse import parse_qsl, urlsplit

from .. import article
from ..net import allowed


_STRING = r"'(?:[^'\\\n]|\\.)*'" r'|"(?:[^"\\\n]|\\.)*"'
# JsDecode wraps a single string literal in WeChat's templates. Do not execute JS.
_DECODE = re.compile(r"\bJsDecode\s*\(\s*(" + _STRING + r")\s*\)")
# Ignore examples inside strings and comments. Inspect these fields independently:
# other fields in cgiDataNew often contain expressions rather than literals.
_FIELDS = re.compile(
    r"""(?P<field>(?:(?:\bvar|\blet|\bconst)\s+videoPageInfos|\bwindow\.__videoPageInfos)\s*=\s*(?=\[)"""
    r"""|(?<![\w$])["']?video_page_infos?["']?\s*:\s*(?=[{[]))"""
    r"|//[^\n]*|/\*[\s\S]*?\*/|" + _STRING + r"|`(?:[^`\\]|\\.)*`"
)
_END = re.compile(r"\s*(?:[;,}]|$)")
_LIMITS = (
    "mp_video_overseas_limit", "is_disabled", "is_pay", "is_drm", "forbid_download", "disable_download",
    "is_mp_video_delete", "is_mp_video_forbid", "mp_video_forbid_reason", "is_appmsg_unauthorized",
    "is_mp_video_checking", "is_mp_video_check_fail", "is_mp_video_transing", "is_mp_video_waiting",
    "is_mp_video_urgent_state",
)


class Rendition(NamedTuple):
    url: str
    pixels: int
    filesize: int
    duration_ms: int


class _Inline(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.inline = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        self.inline = tag == "script" and "src" not in dict(attrs)

    def handle_data(self, text):
        if self.inline:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if self.inline and tag == "script":
            text = "".join(self.parts)
            if "mp_video_trans_info" in text or "mp_video_overseas_limit" in text:
                self.blocks.append(text)
            self.parts.clear()
            self.inline = False


def _records(script):
    # read_js_literal decodes the first JS string layer; the extra escapes
    # consumed by JsDecode include \\x26 between query parameters.
    if len(script) > article.MAX_CGI_DATA_CHARS:
        return
    script = _DECODE.sub(r"\1", script)
    for match in _FIELDS.finditer(script):
        if not match["field"]:
            continue
        try:
            items, end = article.read_js_literal(script, match.end())
        except ValueError:
            continue
        if not _END.match(script, end):
            continue
        for item in items if isinstance(items, list) else [items]:
            if isinstance(item, dict):
                yield item


def _blocked(row):
    return any(row.get(name) not in (False, 0, None, "", "0") for name in _LIMITS)


def _address(raw, vid, *, native=False):
    if not isinstance(raw, str) or len(raw) > 16384:
        return None
    url = raw.replace(r"\x26", "&").replace("&amp;", "&")
    # In video_page_infos, WeChat still emits HTTP and the player applies
    # location.protocol. Never make an HTTP request or change URL parameters.
    if native and url.startswith("http://mpvideo.qpic.cn/"):
        url = "https" + url[4:]
    if not re.fullmatch(r"https://mpvideo\.qpic\.cn/[^?#\s]+\.mp4(?:\?[^#\s]*)?", url):
        return None
    params = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    if any(v != vid for k, v in params if k.lower() in ("vid", "mpvid", "video_id")):
        return None
    return allowed(url, ("mpvideo.qpic.cn",))


def _number(value):
    return int(str(value)) if re.fullmatch(r"[0-9]{1,14}", str(value)) else 0


def renditions(html: str, ids: Iterable[str]) -> Dict[str, List[Rendition]]:
    """Return only matching public MP4 URLs, best dimensions first, without retaining them."""
    candidates = {v: {} for v in ids if isinstance(v, str) and re.fullmatch(r"wxv_[0-9]{1,32}", v)}
    if not candidates or "mp_video_trans_info" not in html:
        return {}
    parser = _Inline()
    parser.feed(html)
    parser.close()
    for block in parser.blocks:
        for record in _records(block):
            vid = record.get("video_id")
            if not isinstance(vid, str) or vid not in candidates:
                continue
            formats = record.get("mp_video_trans_info")
            native = record.get("is_mp_video")
            if _blocked(record) or formats == [] or ("is_mp_video" in record and native not in (1, "1")):
                # A duplicate copy elsewhere in the template must not undo this.
                del candidates[vid]
                continue
            if not isinstance(formats, list):
                continue
            for row in formats:
                if not isinstance(row, dict) or _blocked(row) or row.get("video_id", vid) != vid:
                    continue
                url = _address(row.get("url"), vid, native=native in (1, "1"))
                if url:
                    pixels = _number(row.get("width")) * _number(row.get("height"))
                    candidates[vid][url] = Rendition(
                        url, pixels, _number(row.get("filesize")), _number(row.get("duration_ms")))
    return {vid: sorted(items.values(), key=lambda r: (r.pixels, r.filesize), reverse=True)
            for vid, items in candidates.items() if items}


def sources(html: str, ids: Iterable[str]) -> Dict[str, List[str]]:
    """Return only the playback addresses for callers that inspect the page."""
    return {vid: [r.url for r in tracks] for vid, tracks in renditions(html, ids).items()}
