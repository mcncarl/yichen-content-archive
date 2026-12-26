"""Reddit serves the picture and sound of one clip in separate MP4 files."""

import html
import http.client
import os
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from .. import media, tools
from ..files import SaveError
from ..net import allowed, failure
from ..posts import usable

HOSTS = ("v.redd.it",)


def _url(value, clip=None, suffix="mp4"):
    url = allowed(html.unescape(value), HOSTS) if isinstance(value, str) else None
    if not url or urlsplit(url).hostname != HOSTS[0]:
        return None
    found = re.fullmatch(r"/([a-zA-Z0-9]+)/[\w-]+\." + suffix, urlsplit(url).path)
    return url if found and (not clip or found[1] == clip) else None


def clip_url(value):
    return _url(value)


def _left(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise SaveError("out_of_time", "没有时间继续保存 Reddit 视频，已停下。")
    return left


def _audio(session, clip, manifest, deadline):
    url = _url(manifest, clip, "mpd")
    if not url:
        raise SaveError("unexpected_response", "没有对应的 Reddit 音轨清单。")
    page = usable(session.get(url, hosts=HOSTS, timeout=min(_left(deadline), 20)), "Reddit")
    if len(page.body) > 1024 ** 2 or b"<!" in page.body or b"\0" in page.body:
        raise SaveError("unexpected_response", "Reddit 音轨清单格式异常。")
    try:
        root = ET.fromstring(page.body)
    except (ValueError, LookupError, ET.ParseError):
        raise SaveError("unexpected_response", "无法读取 Reddit 音轨清单。") from None
    tracks, declared = [], False
    for group in root.iterfind(".//{*}AdaptationSet"):
        audio = group.get("contentType") == "audio" or group.get("mimeType", "").startswith("audio/")
        declared = declared or audio
        for row in group.iterfind("{*}Representation"):
            if not audio and not row.get("mimeType", "").startswith("audio/") and row.get("contentType") != "audio":
                continue
            declared = True
            if row.get("mimeType", group.get("mimeType", "audio/mp4")) != "audio/mp4":
                continue
            base = (row.findtext("{*}BaseURL") or "").strip()
            if not re.fullmatch(r"[\w-]+\.mp4(?:\?[^#\s]*)?", base):
                continue
            address = _url(urljoin(url, base), clip)
            rate = row.get("bandwidth") or ""
            if address:
                tracks.append((int(rate) if re.fullmatch(r"[0-9]{1,10}", rate) else 0, address))
    if declared and not tracks:
        raise SaveError("incomplete_download", "Reddit 清单中有音频，但未能取得可合并的音轨。")
    return max(tracks)[1] if tracks else None


def _check_size(size, limit):
    if size > limit:
        raise SaveError("video_too_large", "Reddit 视频和音轨总大小超过了上限。", megabytes=size // 1024 ** 2)


def _track(session, url, path, limit, deadline, audio=False):
    kinds = {"audio/mp4", "video/mp4"} if audio else {"video/mp4"}
    with session.start(url, HOSTS, {}, timeout=min(_left(deadline), 30), follow=False) as reply:
        usable(reply, "Reddit")
        if media._type(reply) not in kinds | media.UNNAMED:
            raise SaveError("unexpected_type", "Reddit 返回的不是 MP4 媒体。")
        expected, written = media._size(reply), 0
        _check_size(expected or 0, limit)
        with path.open("xb") as stream:
            while True:
                _left(deadline)
                try:
                    chunk = reply.read(min(1024 ** 2, limit - written + 1))
                except (OSError, http.client.HTTPException) as exc:
                    raise failure(exc) from None
                if not chunk:
                    break
                _check_size(written + len(chunk), limit)
                if not written and chunk[4:8] not in media.BOXES:
                    raise SaveError("unexpected_type", "Reddit 返回的不是 MP4 媒体。")
                written += stream.write(chunk)
    if (expected is not None and expected != written) or not media._whole(path):
        raise SaveError("incomplete_download", "Reddit 媒体没有传完整。")
    return written


def save_video(session, url, path, megabytes, deadline):
    if path.exists() or path.is_symlink():
        raise SaveError("write_failed", "同名文件已存在，已保留原文件。")
    if not clip_url(url):
        raise SaveError("host_not_allowed", "不是 Reddit 的原生视频文件。")
    audio, manifest = session.memory.get("reddit_videos", {}).get(url, (None, None))
    clip = urlsplit(url).path.split("/")[1]
    track = _audio(session, clip, manifest, deadline) if audio is not False and manifest else None
    if audio and not track:
        raise SaveError("incomplete_download", "Reddit 标明有声音，但清单中没有配套的音轨。")
    if track and not shutil.which("ffmpeg"):
        raise SaveError("missing_dependency", "请安装 ffmpeg，合并 Reddit 的画面和声音。")
    limit = megabytes * 1024 ** 2
    try:
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            picture, sound, output = (Path(folder) / name for name in ("picture.mp4", "audio.m4a", "joined.mp4"))
            used = _track(session, url, picture, limit, deadline)
            if track:
                _track(session, track, sound, limit - used, deadline, audio=True)
                local = ["-protocol_whitelist", "file", "-f", "mov", "-i"]
                code, _, _ = tools.run_tool(["ffmpeg", "-nostdin", "-v", "error", "-n", *local, str(picture), *local, str(sound),
                                             "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", str(output)], min(120, _left(deadline)))
                if code or not output.is_file() or not media._whole(output) or media.mute(output):
                    raise SaveError("incomplete_download", "Reddit 视频和音轨未能合并。")
                _check_size(output.stat().st_size, limit)
                picture = output
            _left(deadline)
            # The caller reserved this exact name. A simultaneous writer must not be overwritten.
            os.link(picture, path)
            return path
    except OSError as exc:
        raise SaveError("write_failed", "Reddit 视频无法保存，请检查磁盘空间和权限。") from exc
