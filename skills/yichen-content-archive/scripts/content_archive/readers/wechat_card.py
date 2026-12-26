"""Keep direct Channels links separate from caption-checked links in article text."""

import re
from typing import Dict, Optional
from urllib.parse import urlsplit

from ..files import text_digest
from . import wechat_channels

_LINKS = ("data-share-url", "data-shareurl", "data-share-link", "data-sharelink",
          "data-url", "data-href", "href", "data-src", "src", "data-link")
_BLOCKED = ("data-isdisabled", "data-disabled", "data-isprivate", "data-private",
            "data-isselfsee", "data-self-only", "data-is-disabled", "data-is-private")


def _public(attrs):
    return (all((attrs[key] or "").strip().lower() in ("0", "false") for key in _BLOCKED if key in attrs)
            and (attrs.get("data-visibility", "public") or "").strip().lower() == "public"
            and not (attrs.get("data-errortips") or "").strip())


def share_url(attrs: Dict[str, str]) -> Optional[str]:
    """Return a canonical link, never a guessed short code, cover URL or third-party URL."""
    if not _public(attrs):
        return None
    links = set()
    for key in _LINKS:
        value = (attrs.get(key) or "").strip()
        if not value or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value):
            continue
        try:
            parts = urlsplit(value)
        except ValueError:
            continue
        # Compare the whole authority to exclude credentials, ports and lookalike domains.
        if parts.scheme != "https" or parts.netloc.lower() not in ("weixin.qq.com", "channels.weixin.qq.com"):
            continue
        match = wechat_channels.match(parts, {})
        if match:
            links.add(match[1])
    return next(iter(links)) if len(links) == 1 else None


def can_check_caption(attrs, title):
    """A full caption on an ordinary card is required. Conflicting card links veto fallback."""
    if (not _public(attrs) or not attrs.get("data-id") or attrs.get("data-type") != "video"
            or attrs.get("data-mediatype", "4") != "4"
            or any(attrs.get(key) for key in _LINKS if key != "data-url")):
        return False
    if attrs.get("data-url") and not attrs["data-url"].startswith("https://findermp.video.qq.com/"):
        return False
    caption = " ".join((attrs.get("data-desc") or "").split())
    return (caption == title and sum(c.isalnum() for c in caption) >= 12
            and len((attrs.get("data-nickname") or "").strip()) <= 80)


def card_ids(attrs):
    """(export ID, nonce) as the card carries them. For a permitted lookup in memory, never for the disk."""
    export_id, nonce = (attrs.get("data-id") or "").strip(), (attrs.get("data-nonceid") or "").strip()
    if not re.fullmatch(r"export/[A-Za-z0-9_-]{20,300}", export_id):
        return None
    return export_id, nonce if re.fullmatch(r"[0-9][0-9_]{4,60}", nonce) else ""


_LABEL = r"(?:微信)?视频号(?:链接)?"
_LINK = r"(https://weixin\.qq\.com/sph/[A-Za-z0-9_-]{1,128}/?)"
_PLAIN = re.compile(rf"^{_LABEL}[ \t]*[：:][ \t]*{_LINK}[ \t]*$", re.M)
_ANCHOR = re.compile(rf"^\[{_LABEL}\]\({_LINK}\)$", re.M)


def _listed(page, supplied):
    """(link, where it is from). Anything ambiguous in the article counts as no link."""
    text = page.markdown.replace(r"\_", "_")
    count = text.count("weixin.qq.com/sph/")
    found = _PLAIN.search(text) or _ANCHOR.search(text)
    if count > 1 or "/finder-preview/pages/sph" in text or (count and not found):
        return None, None
    url = share_url({"href": found[1] if found else supplied})
    if not url or (supplied and url != supplied):
        return None, None
    return url, "body" if found else "provided"


def match_share(page, preview, supplied=None, lookup=None, known=None):
    """One labelled, supplied or looked-up URL for one card. Never infer a code from an export ID.

    known is what an earlier run had found. It holds as long as the card shows the same account and caption.
    """
    cards = [v for v in page.videos if v["kind"] == "channels_video"]
    if len(cards) != 1 or not cards[0].get("check_body_share") or not cards[0].get("account"):
        return None
    card = cards[0]
    sign = text_digest(card["account"] + "\n" + card["title"])[:16]
    if known and known.get("card") == sign and supplied in (None, known["url"]):
        card["reference"] = dict(known)
        return card["reference"]
    if not preview:
        return None
    url, source = _listed(page, supplied)
    if not url and not supplied and lookup:
        url, source = lookup(card), "lookup"
    post = preview(url) if url else None
    if (post and post.url == url and post.author == card["account"]
            and " ".join((post.body or "").split()) == card["title"]):
        card["reference"] = {"url": url, "source": source, "card": sign}
        return card["reference"]
    return None
