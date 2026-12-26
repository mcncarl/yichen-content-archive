"""Resolve one public video in memory, then fetch only its direct, platform-hosted tracks."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from ..files import SaveError
from ..net import allowed, failure
from ..posts import Post, clean, counts, dig, prose, rows, spoken, stamp, usable
from ..tools import run_tool


def _tool(program):
    tool = shutil.which(program)
    if not tool:
        raise SaveError("missing_dependency", f"保存这条视频需要先安装 {program}。")
    return tool


def preview_gap(problem):
    return "video:missing_dependency" if problem.code in ("missing_dependency", "tool_unavailable") else "video:unavailable"


def _run(program, args, seconds):
    tool = _tool(program)
    env = {k: v for k, v in os.environ.items() if k.lower() in {
        "path", "home", "lang", "tmpdir", "https_proxy", "http_proxy", "no_proxy", "all_proxy"}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    code, out, error = run_tool([tool, *args], seconds, env)
    if code:
        # Never return a signed URL or the upstream page in a report.
        if program == "yt-dlp":
            if "429" in error:
                raise SaveError("rate_limited", "平台限制了请求频率。")
            if any(mark in error.lower() for mark in ("login", "sign in", "private video", "log in")):
                raise SaveError("login_required", "这条视频要求登录才能看。")
            if "no such option" in error:
                raise SaveError("tool_unavailable", "请更新本机的 yt-dlp 后再试。")
            raise SaveError("not_available", "yt-dlp 没有取到这条公开视频。")
        raise SaveError("incomplete_download", "视频没有通过本地音视频检查。")
    if program != "ffmpeg":
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
        raise SaveError("unexpected_response", f"{program} 没有返回有效信息。")


def read_timeout(session, maximum):
    """The budget left for this call, including work already spent on other links."""
    return min(maximum, _remaining(session.memory.get("deadline", float("inf"))))


def _json3(page):
    """A timed event can contain word fragments; join before normalizing whitespace."""
    words = []
    for event in rows(dig(page.json(), "events")):
        chunks = [segment.get("utf8") for segment in rows(event.get("segs"))]
        line = prose("".join(piece for piece in chunks if isinstance(piece, str)))
        if line and (not words or line != words[-1]):
            words.append(line)
    return "\n".join(words) or None


def _captions(data, session, hosts):
    # Prefer a real source-language track. Ignore machine translations and chat replays.
    links = []
    for key in ("subtitles", "automatic_captions"):
        if not isinstance(data.get(key), dict):
            continue
        for lang, tracks in data[key].items():
            if lang == "live_chat":
                continue
            for item in rows(tracks):
                link = allowed(item.get("url"), hosts)
                if not link or item.get("ext") not in ("vtt", "srt", "json3") or "tlang=" in link:
                    continue
                original = lang.endswith("-orig") or lang == data.get("language")
                links.append((not original, key != "subtitles", item["ext"] == "json3", link))
    for _, _, is_json, link in sorted(links, key=lambda v: v[:3])[:2]:
        try:
            seconds = read_timeout(session, 10)
            if seconds < 1:
                break
            page = session.get(link, hosts=hosts, timeout=seconds)
        except SaveError as exc:
            if exc.code == "out_of_time":
                break
            continue
        if page.status == 200:
            if is_json:
                words = _json3(page)
                if words:
                    return words
                continue
            words = spoken(page.text())
            if words:
                # YouTube's rolling captions repeat the previous line in the next cue.
                lines = words.splitlines()
                return "\n".join(line for i, line in enumerate(lines) if not i or line != lines[i - 1])
    return None


def _tracks(data, hosts):
    """yt-dlp sorts from worst to best. Keep progressive MP4s and MP4 + M4A pairs."""
    tracks = [f for f in reversed(rows(data.get("formats")))
              if f.get("protocol") == "https" and not f.get("has_drm") and allowed(f.get("url"), hosts)
              and (f.get("filesize") is None or isinstance(f["filesize"], int) and f["filesize"] > 0)]
    audio = next((f for f in tracks if f.get("ext") == "m4a" and f.get("vcodec") == "none"), None)
    for track in tracks:
        if track.get("ext") != "mp4" or track.get("vcodec") == "none":
            continue
        if track.get("acodec") != "none":  # Facebook's progressive formats omit the codec names
            yield [track]
        elif audio:
            yield [track, audio]


def public_info(work, session):
    """Resolve one canonical public link. Keep all signed tracks inside this process."""
    seconds = read_timeout(session, 40)
    data = _run("yt-dlp", [
        "--ignore-config", "--no-cache-dir", "--no-plugin-dirs", "--no-remote-components", "--no-js-runtimes",
        "--no-playlist", "--skip-download", "--no-check-formats", "--use-extractors", "^" + work.platform + "$",
        "--socket-timeout", str(min(seconds, 10)), "--retries", "0", "--extractor-retries", "0", "--dump-single-json", "--", work.url
    ], seconds)
    if (data.get("extractor") != work.platform or str(data.get("id")) != work.id
            or data.get("_type", "video") != "video" or "entries" in data):
        raise SaveError("target_mismatch", "平台没有返回指定的单条视频。")
    if data.get("is_live") or data.get("live_status") in ("is_live", "is_upcoming"):
        raise SaveError("not_available", "直播尚未结束，暂时不能保存完整视频。")
    if data.get("availability") not in (None, "public", "unlisted"):
        raise SaveError("login_required", "平台没有提供可匿名读取的视频。")
    return data


def video(work, session, media_hosts, caption_hosts):
    data = public_info(work, session)
    video_hosts = ("googlevideo.com",) if work.platform == "youtube" else media_hosts
    tracks = list(_tracks(data, video_hosts))
    try:
        duration = int(data.get("duration") or 0) or None
    except (TypeError, ValueError, OverflowError):
        raise SaveError("unexpected_response", "视频时长不正确。") from None
    if tracks:
        # The library sees only the public permalink. Signed track URLs never leave this session.
        session.memory["tracks:" + work.url] = (video_hosts, tracks, duration)
    return Post(
        id=work.id, url=work.url, kind="video", title=clean(data.get("title")),
        body=prose(data.get("description")) or "", author=clean(data.get("channel") or data.get("uploader")),
        published_at=stamp(data.get("timestamp")), duration=duration,
        cover=allowed(data.get("thumbnail"), media_hosts), captions=_captions(data, session, caption_hosts),
        videos=[work.url] if tracks else [], notes=[] if tracks else ["video:unavailable"],
        metrics=counts(views=data.get("view_count"), likes=data.get("like_count"), comments=data.get("comment_count")))


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise SaveError("out_of_time", "这次的时间不够下完这个视频，已停下。")
    return min(left, 45)


def _stream(session, hosts, track, path, used, megabytes, deadline, *, referer=None):
    ua = dig(track, "http_headers", "User-Agent")
    headers = {"User-Agent": ua} if isinstance(ua, str) and ua.isascii() and ua.isprintable() else {}
    # The caller supplies the actual embedding origin. Never forward arbitrary
    # headers from a third-party extractor or a user's article URL.
    total = track.get("filesize") if referer else None
    if referer:
        headers["Referer"] = referer
        if total:
            headers["Range"] = "bytes=0-"
    with session.start(track["url"], hosts, headers, timeout=_remaining(deadline)) as answer, path.open("xb") as dest:
        if answer.status == 206 and total:
            if answer.headers.get("Content-Range", "").strip() != f"bytes 0-{total - 1}/{total}":
                raise SaveError("incomplete_download", "返回的视频范围不完整。")
        else:
            usable(answer, "视频平台")
        size = (answer.headers.get("Content-Length") or "").strip()
        if size and (not size.isascii() or not size.isdigit() or len(size) > 20):
            raise SaveError("unexpected_response", "平台返回了异常的文件大小。")
        expected = int(size or 0)
        _check_size(used + expected, megabytes)
        written = 0
        while True:
            _remaining(deadline)
            try:
                chunk = answer.read(min(1024 ** 2, megabytes * 1024 ** 2 - used - written + 1))
            except (OSError, http.client.HTTPException) as exc:
                raise failure(exc) from None
            if not chunk:
                break
            if not written and chunk[4:8] != b"ftyp":
                raise SaveError("unexpected_type", "没有拿到 MP4 或 M4A 文件。")
            _check_size(used + written + len(chunk), megabytes)
            written += dest.write(chunk)
        if not written or (size and written != expected) or (track.get("filesize") and written != track["filesize"]):
            raise SaveError("incomplete_download", "音视频轨道没有传完整。")
    return written


def _check_size(size, megabytes):
    if size > megabytes * 1024 ** 2:
        raise SaveError("video_too_large", f"视频超过了 {megabytes} MB 的上限。", megabytes=megabytes)


def _combine(session, hosts, tracks, folder, megabytes, deadline, duration, *, referer=None):
    _check_size(sum(t.get("filesize") or 0 for t in tracks), megabytes)
    inputs, size = [], 0
    for i, track in enumerate(tracks):
        path = folder / f"track-{i}.mp4"
        size += _stream(session, hosts, track, path, size, megabytes, deadline, referer=referer)
        inputs.extend(["-protocol_whitelist", "file", "-f", "mov", "-i", str(path)])
    result = folder / "result.mp4"
    # Read the complete inputs, including progressive files. A broken final packet must fail.
    _run("ffmpeg", ["-nostdin", "-v", "error", "-xerror", "-n", *inputs, "-map", "0:v:0",
                    "-map", f"{len(tracks) - 1}:a:0", "-c", "copy", str(result)], _remaining(deadline))
    return verify_result(result, megabytes, deadline, duration)


def verify_result(result, megabytes, deadline, duration):
    _check_size(result.stat().st_size, megabytes)
    info = _run("ffprobe", ["-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-show_entries",
                          "stream=codec_type,width,height,duration", "-of", "json", str(result)], _remaining(deadline))
    streams = {item.get("codec_type"): item for item in rows(info.get("streams"))}
    for kind in ("video", "audio"):
        stream = streams.get(kind, {})
        try:
            length = float(stream.get("duration") or 0)
        except (TypeError, ValueError):
            length = 0
        if (not length > 0 or (duration and abs(length - duration) > max(3, duration * .02))
                or (kind == "video" and not (stream.get("width") and stream.get("height")))):
            raise SaveError("incomplete_download", "视频缺少有效音轨、画面或时长不符。")
    return result


def save_video(session, url, path, megabytes, deadline, *, combine=_combine):
    deadline = min(deadline, session.memory.get("deadline", float("inf")))
    cached = session.memory.get("tracks:" + url)
    if not cached:
        raise SaveError("not_available", "视频地址已失效，请重新读取作品。")
    _remaining(deadline)
    if path.exists() or path.is_symlink():
        raise SaveError("write_failed", "同名视频已存在，已保留原文件。")
    _tool("ffmpeg")
    _tool("ffprobe")
    hosts, choices, duration = cached
    try:
        for index, tracks in enumerate(choices):
            _remaining(deadline)
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                try:
                    result = combine(session, hosts, tracks, Path(tmp), megabytes, deadline, duration)
                    _remaining(deadline)
                    os.link(result, path)  # atomic, and never overwrites an existing archive file
                    return path
                except SaveError as exc:
                    if index == len(choices) - 1 or exc.code not in ("video_too_large", "incomplete_download", "unexpected_type"):
                        raise
    except OSError as exc:
        raise SaveError("write_failed", "视频写不进磁盘，请检查文件名、空间和权限。") from exc
