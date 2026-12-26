"""Read one finite, unencrypted Tencent TS playlist. FFmpeg never sees network URLs."""

import http.client
import math
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from ..files import SaveError
from ..net import allowed, failure
from ..posts import usable
from . import external_video as video

_MAX_LIST = 512 * 1024
_MAX_PARTS = 2400
_MAX_DURATION = 6 * 3600
_PACKET = 188


def _invalid():
    return SaveError("unexpected_response", "腾讯视频没有提供可完整读取的普通分段视频。")


def _source(url, hosts):
    if (not hosts or not url.startswith("https://") or "#" in url
            or not allowed(url, hosts) or not allowed(url, None)):
        raise SaveError("host_not_allowed", "腾讯视频的地址不在允许范围内。")
    parts = urlsplit(url)
    if parts.netloc.lower() != parts.hostname:
        raise _invalid()
    return parts


def _playlist(raw, url, hosts):
    """Validate the entire list, including every destination, before reading any segment."""
    try:
        lines = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeError:
        raise _invalid() from None
    if not lines or lines[0] != "#EXTM3U" or lines[-1] != "#EXT-X-ENDLIST":
        raise _invalid()
    origin = urlsplit(url).hostname
    segments, total, pending = [], 0.0, False
    for line in lines[1:-1]:
        if line.startswith("#"):
            if pending:
                raise _invalid()
            if re.fullmatch(r"#EXT-X-(?:VERSION|MEDIA-SEQUENCE|TARGETDURATION):[0-9]{1,20}", line):
                continue
            if line == "#EXT-X-PLAYLIST-TYPE:VOD":
                continue
            # A narrow allowlist excludes keys, master lists, byte ranges, maps and discontinuities.
            match = re.fullmatch(r"#EXTINF:([0-9]{1,4}(?:\.[0-9]{1,12})?)(?:,.*)?", line)
            if not match or not 0 < float(match[1]) <= 120:
                raise _invalid()
            total += float(match[1])
            pending = True
        else:
            if (not pending or len(segments) >= _MAX_PARTS or total > _MAX_DURATION
                    or line.startswith("//") or re.search(r"[\s\x00-\x1f\\]", line)):
                raise _invalid()
            try:
                target = urljoin(url, line)
            except ValueError:
                raise _invalid() from None
            part = _source(target, hosts)
            if part.hostname != origin or not part.path.lower().endswith(".ts"):
                raise _invalid()
            segments.append(target)
            pending = False
    if pending or not segments:
        raise _invalid()
    return segments, total


def _chunks(session, hosts, url, deadline, used=0, megabytes=None):
    """Bound the HTTP body even when no size was announced. Reject redirects at every hop."""
    def check(size):
        if megabytes is None:
            if size > _MAX_LIST:
                raise _invalid()
        else:
            video._check_size(used + size, megabytes)

    limit = _MAX_LIST if megabytes is None else megabytes * 1024 ** 2 - used
    with session.start(url, hosts, {}, follow=False, timeout=video._remaining(deadline)) as response:
        usable(response, "腾讯视频")
        size = (response.headers.get("Content-Length") or "").strip()
        if size and not re.fullmatch(r"[0-9]{1,20}", size):
            raise _invalid()
        check(int(size or 0))
        count = 0
        while True:
            video._remaining(deadline)
            try:
                buf = response.read(min(_PACKET * 1024, limit - count + 1))
            except (OSError, http.client.HTTPException) as exc:
                raise failure(exc) from None
            if not buf:
                break
            count += len(buf)
            check(count)
            yield buf
        if not count or (size and int(size) != count):
            raise SaveError("incomplete_download", "腾讯视频播放清单或分段没有传完整。")


def combine(session, hosts, url, folder: Path, megabytes, deadline, expected=None) -> Path:
    _source(url, hosts)
    raw = b"".join(_chunks(session, hosts, url, deadline))
    segments, duration = _playlist(raw, url, hosts)
    if expected is not None and (not math.isfinite(expected) or expected <= 0
                                 or abs(duration - expected) > max(3, expected * .02)):
        raise SaveError("incomplete_download", "腾讯视频分段时长与原片不符。")
    source, result = folder / "stream.ts", folder / "result.mp4"
    used = 0
    with source.open("xb") as dest:
        for segment in segments:
            tail = b""
            for block in _chunks(session, hosts, segment, deadline, used, megabytes):
                data = tail + block
                end = len(data) // _PACKET * _PACKET
                # Require aligned TS sync bytes and clear, error-free transport packets.
                if (data[:end:_PACKET] != b"G" * (end // _PACKET)
                        or any(b & 0x80 for b in data[1:end:_PACKET])
                        or any(b & 0xC0 for b in data[3:end:_PACKET])):
                    raise _invalid()
                used += dest.write(data[:end])
                tail = data[end:]
            if tail:
                raise SaveError("incomplete_download", "腾讯视频分段末尾不完整。")
    video._run("ffmpeg", ["-nostdin", "-v", "error", "-xerror", "-n", "-protocol_whitelist", "file",
                          "-f", "mpegts", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0",
                          "-c", "copy", str(result)], video._remaining(deadline))
    return video.verify_result(result, megabytes, deadline, duration)
