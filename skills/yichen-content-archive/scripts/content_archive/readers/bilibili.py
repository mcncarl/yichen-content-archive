"""Bilibili columns and videos. The page's own HTML5 player receives one complete MP4 at the quality available to visitors."""

import re
import time

from ..files import SaveError
from ..net import allowed
from ..posts import Post, addresses, clean, counts, dig, prose, rows, stamp, usable
from .bilibili_article import column

NAME = "B 站"
HOSTS = ("bilibili.com", "b23.tv")
MEDIA = ("hdslb.com", "bilivideo.com", "bilivideo.cn", "akamaized.net")
REFERER = "https://www.bilibili.com/"
SHORT = ("b23.tv",)
API = "https://api.bilibili.com/x/"


def match(parts, query):
    cv = re.fullmatch(r"/read/(?:cv|mobile/cv)([1-9][0-9]{0,17})/?", parts.path)
    article = query.get("id", "") if parts.path.rstrip("/") == "/read/mobile" else ""
    if cv:
        article = cv[1]
    if re.fullmatch(r"[1-9][0-9]{0,17}", article):
        return "cv" + article, REFERER + "read/cv" + article + "/"
    if parts.hostname == "player.bilibili.com" and parts.path == "/player.html":
        # A CID alone cannot identify the episode without the page index.
        video = query.get("bvid") or "av" + query.get("aid", "")
        if not re.fullmatch(r"BV[0-9A-Za-z]{10}|av[1-9][0-9]{0,17}", video):
            return None
        episode = query.get("page", query.get("p", "" if query.get("cid") else "1"))
        if not re.fullmatch(r"0*[1-9][0-9]{0,3}", episode):
            return None
        return _video(video, int(episode))
    found = re.search(r"/(?:video/)?(BV[0-9A-Za-z]{10}|av\d{1,18})(?:/|$)", parts.path, re.I)
    if not found:
        return None
    part = int(query["p"]) if re.fullmatch(r"0*[1-9]\d{0,3}", query.get("p", "")) else 1
    video = "BV" + found[1][2:] if found[1][:2].lower() == "bv" else found[1].lower()
    return _video(video, part)


def _video(video, part):
    return video + (f"-p{part}" if part > 1 else ""), f"https://www.bilibili.com/video/{video}/" + (f"?p={part}" if part > 1 else "")


def _ask(session, path):
    page = session.get(API + path, {"Referer": REFERER, "Accept": "application/json"})
    answer = usable(page, NAME).json()
    code = dig(answer, "code")
    if code == 0 and isinstance(answer.get("data"), dict):
        return answer["data"]
    if code in {-404, 62002, 62004, 62012}:
        raise SaveError("not_found", "这条 B 站内容已删除、下架或不公开。")
    if code in {-412, -352, -509, -799}:
        raise SaveError("rate_limited", "B 站限制了访问频率，过半小时再试。")
    if code in {-10403, 87007, 87008}:
        raise SaveError("members_only", "这条 B 站视频要大会员或充电才能看。")
    if code in {-101, -403}:
        raise SaveError("login_required", "B 站这次要求登录才能看，没有取到内容。")
    raise SaveError("unexpected_response", "B 站没有给出这条作品的信息。")


def _captions(view, cid, session):
    """Only use tracks explicitly attached to the selected episode by the public view endpoint."""
    attempts = 0
    for track in rows(dig(view, "subtitle", "list")):
        if str(track.get("cid") or view.get("cid")) != str(cid):
            continue
        url = allowed(track.get("subtitle_url"), ("hdslb.com", "bilibili.com"))
        if not url:
            continue
        seconds = min(8, session.memory.get("deadline", float("inf")) - time.monotonic())
        if attempts >= 2 or seconds < 1:
            break
        attempts += 1
        try:
            page = session.get(url, {"Referer": REFERER}, hosts=("hdslb.com", "bilibili.com"), timeout=seconds)
        except SaveError:
            break
        if page.status in {401, 403, 412, 429}:
            break
        if page.status == 200:
            lines = [prose(line.get("content")) for line in rows(dig(page.json(), "body"))]
            if lines and all(lines):
                return "\n".join(lines)
    return None


def read(work, session):
    if re.fullmatch(r"cv[1-9][0-9]{0,17}", work.id):
        return column(work, _ask(session, "article/view?id=" + work.id[2:]))
    video, _, wanted = work.id.partition("-p")
    part = int(wanted or 1)
    view = _ask(session, "web-interface/view?" + (f"bvid={video}" if video.startswith("BV") else f"aid={video[2:]}"))
    code = str(view.get("bvid") or "")
    if not re.fullmatch(r"BV[0-9A-Za-z]{10}", code) or video not in {code, f"av{view.get('aid')}"}:
        raise SaveError("target_mismatch", "B 站返回了另一条视频，没有保存。")
    pages = [row for row in rows(view.get("pages")) if row.get("cid")]
    page = next((row for row in pages if row.get("page") == part), {} if part > 1 else (pages or [{}])[0])
    cid = page.get("cid") or (view.get("cid") if part == 1 else None)
    if not cid:
        raise SaveError("not_found", f"这条 B 站视频没有第 {part} 集。")
    title, notes, files = clean(view.get("title")), [], []
    try:
        if view.get("is_upower_exclusive"):  # visitors only get a preview, which would pass for the whole video
            raise SaveError("members_only", "这条 B 站视频要充电才能看。")
        quality = 80 if session.memory.get("high_quality") else 64
        play = _ask(session, f"player/playurl?bvid={code}&cid={cid}&platform=html5&high_quality=1&qn={quality}")
        files = [found for row in rows(play.get("durl")) for found in [addresses(row.get("url"), row.get("backup_url"))] if found]
        if not files:
            raise SaveError("unexpected_response", "B 站这次没有给出视频地址，没有保存。")
    except SaveError as exc:
        if exc.code != "members_only":
            raise
        notes.append("video:members_only")
    if len(pages) > 1:
        notes.append(f"part:{part}/{len(pages)}")
        title = " ".join(piece for piece in (title, f"P{part}", clean(page.get("part"))) if piece)
    stat = view.get("stat") or {}
    suffix = f"-p{part}" if part > 1 else ""
    return Post(
        id=code + suffix, url=f"https://www.bilibili.com/video/{code}/" + (f"?p={part}" if part > 1 else ""),
        kind="video", title=title, body=prose(view.get("desc")) or "", author=clean(dig(view, "owner", "name")),
        published_at=stamp(view.get("pubdate")), videos=[found[0] for found in files], notes=notes,
        cover=None if str(view.get("pic")).endswith("/transparent.png") else view.get("pic"),  # the first videos have an empty picture
        mirrors={found[0]: found[1:] for found in files},
        captions=_captions(view, cid, session) if files else None,
        duration=int(page.get("duration") or view.get("duration") or 0) or None,
        aliases=[f"av{view['aid']}{suffix}"] if view.get("aid") else [],
        metrics=counts(views=stat.get("view"), likes=stat.get("like"), comments=stat.get("reply"),
                       shares=stat.get("share"), bookmarks=stat.get("favorite"), coins=stat.get("coin")))
