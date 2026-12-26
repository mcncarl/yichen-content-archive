"""Download only a named video from a verified article. Never persist a playback URL."""

import math
import re

from ..files import SaveError
from ..net import allowed
from ..posts import Work, rows
from . import external_video, wechat_channels, wechat_native

TENCENT = ("ugccsy.qq.com", "tc.qq.com", "v.qq.com", "v.smtcdns.com", "ltsyz.gtimg.com")
NATIVE = ("mpvideo.qpic.cn",)
VIDEO_HOSTS = ("vv.video.qq.com", *TENCENT, *NATIVE)
QQ = "https://v.qq.com/x/page/"
WX = "https://mp.weixin.qq.com/mp/videoplayer?vid="


def link(info):
    if info.get("restricted"):
        return None
    vid = info.get("vid") or ""
    if info["kind"] == "tencent_video" and re.fullmatch("[a-zA-Z0-9]{11}", vid):
        return QQ + vid + ".html"
    if info["kind"] == "wechat_video" and re.fullmatch("wxv_[0-9]{5,32}", vid):
        return WX + vid
    return None


def remember(session, html, videos):
    """Drop stale renditions even if the next page has the same ID but no media."""
    native = {v["vid"] for v in videos if v["kind"] == "wechat_video" and link(v)}
    if not native:
        return
    try:
        choices = wechat_native.renditions(html, native)
    except (ValueError, RecursionError, AssertionError):
        choices = {}
    for vid in native:
        url = WX + vid
        tracks = [[{"url": r.url, "filesize": r.filesize, "duration_ms": r.duration_ms}]
                  for r in choices.get(vid, [])]
        session.memory["tracks:" + url] = (NATIVE, tracks, None) if tracks else None


def _resolve(vid, url, session):
    data = external_video.public_info(Work("vqq:video", vid, url), session)
    if data.get("has_drm") or data.get("extractor_key") != "VQQVideo":
        raise SaveError("not_available", "腾讯视频未提供公开播放源。")
    formats = [item for item in rows(data.get("formats"))
               if isinstance(item.get("url"), str) and item["url"].startswith("https://")
               and allowed(item["url"], TENCENT) and not item.get("has_drm")
               and item.get("ext") == "mp4" and item.get("acodec") != "none" and item.get("vcodec") != "none"]
    # yt-dlp may return several CDN copies of one rendition. Prefer progressive downloads.
    tracks = list(external_video._tracks({"formats": formats}, TENCENT))
    tracks.extend([item] for item in reversed(formats) if item.get("protocol") in ("m3u8", "m3u8_native"))
    if not tracks:
        raise SaveError("not_available", "未取得可核验的腾讯视频。")
    try:
        duration = float(data.get("duration") or 0)
    except (ValueError, TypeError, OverflowError):
        duration = -1
    if not math.isfinite(duration) or duration < 0:
        raise SaveError("unexpected_response", "腾讯视频时长无效。")
    return TENCENT, tracks, duration or None


def _combine(session, hosts, tracks, folder, megabytes, deadline, duration):
    if tracks[0].get("protocol") in ("m3u8", "m3u8_native"):
        from . import tencent_hls
        return tencent_hls.combine(session, hosts, tracks[0]["url"], folder, megabytes, deadline, duration)
    if hosts == NATIVE and tracks[0].get("duration_ms"):
        duration = tracks[0]["duration_ms"] / 1000
    return external_video._combine(session, hosts, tracks, folder, megabytes, deadline, duration,
                                   referer="https://mp.weixin.qq.com/" if hosts == NATIVE else None)


def save_video(session, url, path, megabytes, deadline):
    """Resolve lazily, after the article is safe. No external calls on a text-only save."""
    film, *work = session.memory.get("channels_film") or (None,)
    if film == url and session.memory.get("channels_resolver"):
        ways = wechat_channels.channels_film.find(*work, session.memory["channels_resolver"], session.memory, deadline)
        return wechat_channels.take(session, ways, path, megabytes, deadline)
    if re.fullmatch(re.escape(QQ) + r"[a-zA-Z0-9]{11}\.html", url):
        session.memory["tracks:" + url] = _resolve(url[len(QQ):-5], url, session)
    elif not re.fullmatch(re.escape(WX) + r"wxv_[0-9]{5,32}", url):
        raise SaveError("host_not_allowed", "未识别的公众号视频。")
    return external_video.save_video(session, url, path, megabytes, deadline, combine=_combine)
