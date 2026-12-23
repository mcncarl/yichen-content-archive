"""Instagram posts and Reels."""

import re

from . import meta

NAME = "Instagram"
HOSTS = ("instagram.com",)
MEDIA = meta.MEDIA
REFERER = "https://www.instagram.com/"
SHORT = ()


def match(parts, query):
    if re.fullmatch(r"/share/(?:(?:p|reel|tv)/)?[\w-]+/?", parts.path):  # leads to the post under its real code
        return "", f"https://www.instagram.com{parts.path}"
    found = re.fullmatch(r"/(?:[\w.]+/)?(p|reel|reels|tv)/([\w-]{6,40})(?:/.*)?", parts.path)
    if not found:
        return None
    return found[2], f"https://www.instagram.com/{'reel' if found[1] == 'reels' else found[1]}/{found[2]}/"


def read(work, session):
    return meta.post(work, meta.fetch(work, session, NAME)[0], work.url)
