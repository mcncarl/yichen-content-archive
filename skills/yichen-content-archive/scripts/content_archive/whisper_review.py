"""One bounded local re-listen for Whisper loops inside a cue or across successive cues."""

import re
import shutil
import tempfile
import time
from pathlib import Path

from .files import SaveError
from .tools import run_tool

_CLOCK = r"\d{2,3}:\d{2}:\d{2}[.,]\d{3}"
_CUE = re.compile(r"^\d+\s+(" + _CLOCK + r") --> (" + _CLOCK + r")\n(.+)$", re.S)
_PREFIX = re.compile(r"^\d+ " + _CLOCK + " --> " + _CLOCK + r"(?:\s+|$)")
_LOOP = re.compile(r"(.{1,16})\1{9,}")
_COMPACT = re.compile(r"（重复 (?:[89]|\d{2,}) 次）")


def _loop(line):
    words = re.sub(r"\W", "", line)
    if len(words) < 40:
        return False
    return any(len(hit[0]) >= len(words) * .8 for hit in _LOOP.finditer(words))


def _lines(text):
    # Older yichen-asr releases sometimes leave a time code in TXT after an empty cue.
    return [line for row in text.splitlines() if (line := _PREFIX.sub("", row.strip()).strip())]


def _suspects(lines):
    keys = [re.sub(r"\W", "", line).casefold() for line in lines]
    spans = []
    i = 0
    while i < len(lines):
        end = i + 1
        if keys[i]:
            while end < len(lines) and keys[end] == keys[i]:
                end += 1
        n = end - i
        if (n >= 8 and (len(keys[i]) * n >= 24 or n >= 12)) or _loop(lines[i]) or _COMPACT.search(lines[i]):
            # One isolated cue can interrupt an otherwise continuous loop. Cover its audio too.
            if spans and i - spans[-1][1] <= 1 and keys[i] == keys[spans[-1][0]]:
                spans[-1] = (spans[-1][0], end)
            else:
                spans.append((i, end))
        i = end
    return spans


def repeating(text):
    return bool(_suspects(_lines(text)))


def _seconds(value):
    hours, minutes, seconds = value.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _clock(seconds):
    total = round(seconds * 1000)
    return f"{total // 3600000:02d}:{total // 60000 % 60:02d}:{total // 1000 % 60:02d},{total % 1000:03d}"


def _aligned(lines, target):
    tracks = [f for f in target.glob("*transcript_by_time.srt") if not f.is_symlink() and f.is_file()]
    if len(tracks) != 1:
        return None
    blocks = re.split(r"\n\s*\n", tracks[0].read_text(encoding="utf-8", errors="replace").strip())
    cues = [match.groups() for block in blocks if (match := _CUE.fullmatch(block.strip()))]
    if len(cues) == len(lines) and all(line == " ".join(c[2].strip().splitlines()) for c, line in zip(cues, lines)):
        return cues
    return None


def _tail_end(source, end):
    # A hallucinated SRT tail can overshoot EOF by several seconds. Only trim it to a verified duration.
    probe = shutil.which("ffprobe")
    if probe:
        try:
            status, out, _ = run_tool([probe, "-v", "error", "-protocol_whitelist", "file", "-show_entries",
                                       "format=duration", "-of", "csv=p=0", str(source)], 10)
            duration = float(out)
            if not status and 0 < duration < end:
                return duration
        except (OSError, ValueError, SaveError):
            pass
    return end


def _listen(ffmpeg, source, target, start, length, deadline, recognize):
    with tempfile.TemporaryDirectory(dir=target, prefix=".listen-") as tmp:
        audio = Path(tmp) / "part.wav"
        status, _, _ = run_tool([ffmpeg, "-nostdin", "-v", "error", "-ss", str(start),
                                 "-protocol_whitelist", "file", "-i", str(source), "-t", str(length),
                                 "-map", "0:a:0", "-ac", "1", "-ar", "16000", str(audio)], 20)
        if status or not audio.is_file() or audio.stat().st_size < 32000 * max(0, length - .5):
            raise ValueError()
        new, info = recognize(audio, Path(tmp), deadline - time.monotonic())
        if not new.strip() or info.get("partial") or repeating(new):
            raise ValueError()
        return new


def review(text, source, target, deadline, recognize):
    lines = _lines(text)
    suspects = _suspects(lines)
    if not suspects:
        return text, {}
    try:
        cues = _aligned(lines, target)
    except OSError:
        cues = None
    if not cues:
        # Keep the original in place. With no alignment we cannot infer a time range or replace words.
        return "【重复异常，待复核】\n" + text, {"partial": "whisper_repetition"}
    ffmpeg = shutil.which("ffmpeg")
    receipt, accepted = {}, []
    budget = 1200  # at most 20 minutes of audio; small isolated cues still cost at least 60 s each
    for first, stop in suspects:
        start, end = _seconds(cues[first][0]), _seconds(cues[stop - 1][1])
        if stop == len(cues) and end - start > 60 and deadline - time.monotonic() >= 30:
            end = _tail_end(source, end)
        parts = []
        if start < end and ffmpeg:
            while start < end and budget > 0 and deadline - time.monotonic() >= 30:
                # Fresh Whisper context per piece; no overlaps or skipped words at join points.
                until = min(end, start + 60)
                budget -= 60
                try:
                    parts.append(_listen(ffmpeg, source, target, start, until - start, deadline, recognize))
                    accepted.append([_clock(start), _clock(until)])
                except (OSError, SaveError, ValueError):
                    parts.append(f"【{_clock(start)} 至 {_clock(until)} 重复异常，待复核】")
                    receipt["partial"] = "whisper_repetition"
                start = until
        if not parts or start < end:
            parts.append(f"【{_clock(start)} 至 {_clock(end)} 重复异常，待复核】")
            receipt["partial"] = "whisper_repetition"
        lines[first:stop] = ["\n".join(parts)] + [""] * (stop - first - 1)
    if accepted:
        receipt["whisper_rechecked"] = accepted
    return "\n".join(filter(None, lines)), receipt
