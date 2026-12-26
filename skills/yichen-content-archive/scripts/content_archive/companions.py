"""Two optional programs the user may have installed: yichen-asr for speech, Field Theory for X bookmarks.

Neither is installed, signed in to or paid for here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from itertools import groupby
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import whisper_review
from .files import SaveError, new_dir
from .tools import run_tool

ENGINES = ("whisper", "doubao", "stepfun")
PAID = {"doubao": "豆包（火山引擎）", "stepfun": "StepFun（阶跃）"}
_DOUBAO = {"VOLC_ASR_APP_ID", "VOLC_ASR_TRIAL_APP_ID", "VOLC_ASR_PAID_APP_ID", "VOLC_ASR_TRIAL_TOKEN",
           "VOLC_ASR_PAID_TOKEN", "VOLC_ASR_TOKEN", "VOLC_ASR_TRIAL_EXHAUSTED", "VOLC_ASR_ALLOW_LEGACY_TOKEN",
           "VOLC_ASR_ALLOW_NON_TRIAL_APP", "VOLC_ASR_ENGINE", "VOLC_ASR_QUERY_ATTEMPTS", "VOLC_ASR_QUERY_INTERVAL_SECONDS"}
ASR_INSTALL = "npx skills add mcncarl/yichen-skills --skill yichen-asr"
FT_INSTALL = "npm install -g fieldtheory && ft sync"
TRANSCRIBE_SECONDS = 2 * 60 * 60
_PASSED = ("HOME", "USER", "USERPROFILE", "PATH", "PATHEXT", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "WINDIR",
           "COMSPEC", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "HF_HOME", "HF_HUB_OFFLINE", "HF_ENDPOINT", "HTTPS_PROXY", "HTTP_PROXY",
           "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")


def find_asr() -> Optional[Path]:
    """The transcription script of an installed yichen-asr. An explicit YICHEN_ASR_HOME never falls back."""
    chosen = os.environ.get("YICHEN_ASR_HOME", "").strip()
    roots = [Path(chosen).expanduser()] if chosen else [
        Path(__file__).resolve().parents[3] / "yichen-asr",
        *(Path.home() / folder / "skills/yichen-asr" for folder in (".agents", ".claude", ".codex")),
    ]
    return next((root / "scripts/transcribe.py" for root in roots if (root / "scripts/transcribe.py").is_file()), None)


def _environment(engine: str) -> Dict[str, str]:
    """Unrelated credentials stay out. The paid engine additionally receives its own settings."""
    return {name: value for name, value in os.environ.items() if name in _PASSED or (
        engine == "stepfun" and (name in {"STEP_API_KEY", "STEPFUN_API_KEY", "STEPFUN_CN_API_KEY"} or name.startswith("YICHEN_STEP_ASR_")))
        or (engine == "doubao" and name in _DOUBAO)}


def _report(text: str) -> Dict[str, Any]:
    """The last JSON object a yichen-asr command printed."""
    decoder, found, at = json.JSONDecoder(), {}, text.find("{")
    while at >= 0:
        try:
            value, end = decoder.raw_decode(text, at)
        except ValueError:
            at = text.find("{", at + 1)
            continue
        found, at = value if isinstance(value, dict) else found, text.find("{", end)
    return found


# Whisper has learnt from subtitle files. When nobody speaks, it writes what often stands at their ends.
_CREDITS = re.compile(r"(?:中文)?字幕(?:(?:志愿者|组|提供|制作)[ ：:]+|\s*by\s*)\S{1,12}|(?:(?:作词|作曲|编曲)[ ：:]+\S{1,8}\s*)+"
                      r"|(?:谢谢|感谢)(?:大家)?(?:的)?(?:观看|收看)|.*(?:明镜与点点|Amara\.org).*", re.I)


def _heard(text: str) -> str:
    """A transcript of the local engine without its inventions, or nothing when no words are left: the credits of subtitle
    files, a syllable or two, and one line over and over, which is kept once with its number."""
    lines, said, again = [], [], False
    # An older yichen-asr leaves the time code of a line in the text when the line before it was empty.
    for line, same in groupby(re.sub(r"^\d+ [\d:,.]{8,12} --> [\d:,.]{8,12} ?", "", row.strip()) for row in text.splitlines()):
        times = len(list(same))
        lines += [f"{line}（重复 {times} 次）"] if line and times > 2 else [line] * times
        if line and not _CREDITS.fullmatch(line):
            said.append(re.sub(r"\W", "", line))
            again = again or times > 2
    words = "".join(dict.fromkeys(said))
    few = 2 if re.search(r"[\u4e00-\u9fff]", words) and not again else 4  # 生日快乐 is a sentence, 抖音 the jingle of the site
    return "\n".join(lines).strip() if len(words) > few else ""


@contextmanager
def _output(target: Path, engine: str) -> Iterator[Path]:
    """Doubao stages a copy of the video. Retain its text and recovery receipts, never that extra copy."""
    if engine != "doubao":
        yield target
        return
    with tempfile.TemporaryDirectory(dir=target, prefix=".speech-") as scratch:
        try:
            yield Path(scratch)
        finally:
            for file in Path(scratch).iterdir():
                if file.suffix in {".txt", ".json", ".srt"} and file.is_file() and not file.is_symlink():
                    file.replace(target / file.name)


def transcribe(source: Path, folder: Path, engine: str, title: str, language: str, seconds: float,
               *, review: bool = True) -> Tuple[str, Dict[str, Any]]:
    """(text, record). An error detail named started means the engine ran, so a paid one may have charged the user.

    An empty language lets Whisper find out by itself. The local engine ends with the time of the run. A paid one is not
    cut off halfway.
    """
    script = find_asr()
    if script is None:
        raise SaveError("companion_missing", "转文字要用 yichen-asr，还没有安装。", install=ASR_INSTALL)
    if engine not in ENGINES:
        raise SaveError("invalid_engine", "请选择 whisper、doubao 或 stepfun。")
    deadline = time.monotonic() + seconds
    target = new_dir(folder / "transcript")
    # Doubao uses the provider interface. Never let a default or automatic fallback choose who gets the audio.
    options = ["--provider", "doubao", "--mode", "text"] if engine == "doubao" else ["--asr-engine", engine]
    try:
        with _output(target, engine) as work:
            command = [sys.executable, "-X", "utf8", "-I", "-B", str(script), "--input", str(source), "--output-dir", str(work),
                       *options, "--title=" + title, *(["--language=" + language] if engine == "whisper" else [])]
            code, out, err = run_tool(command, max(60.0, seconds) if engine == "whisper" else TRANSCRIBE_SECONDS, env=_environment(engine))
    except SaveError as exc:
        if exc.code == "timeout":
            raise SaveError("out_of_time", "这次的时间不够转完，已停下。", started=True) from None
        exc.details["started"] = exc.code != "tool_unavailable"
        raise
    if code:
        report = _report(err)
        reason = report.get("category") if re.fullmatch(r"[a-z_]{3,40}", str(report.get("category"))) else "transcription_failed"
        reason = "no_speech" if reason.endswith("empty_transcript") else reason
        install = [line for line in report.get("install_commands") or [] if isinstance(line, str)][:3]
        # Exit code 2 means yichen-asr refused before it sent anything.
        raise SaveError(reason, "yichen-asr 没有完成这次转写。", started=code != 2, **({"install": install} if install else {}))
    report = _report(out)
    if ((engine == "doubao" and (report.get("provider") != "doubao" or report.get("mode") != "text"))
            or report.get("asr_engine", engine) != engine):
        raise SaveError("provider_mismatch", "转写回执和所选引擎不符，请先核对任务。", started=True)
    # Only trust new files in this invocation's output directory, never paths supplied in stdout.
    pattern = "source_for_asr" + source.suffix + ".txt" if engine == "doubao" else "*transcript_full.txt"
    texts = sorted(path for path in target.glob(pattern) if path.is_file() and not path.is_symlink())
    if len(texts) != 1:
        raise SaveError("transcription_failed", "没有找到唯一的文字稿，请先核对任务。", started=True)
    text = texts[0].read_text(encoding="utf-8", errors="replace").strip()
    if engine == "doubao" and text.startswith("【完整文字】"):
        text = text.removeprefix("【完整文字】").partition("\n【分段时间戳】")[0].strip()
    checks = {}
    if engine == "whisper":
        if review:
            def recognize(clip, scratch, left):
                return transcribe(clip, scratch, "whisper", title, language, left, review=False)

            text, checks = whisper_review.review(text, source, target, deadline, recognize)
        # Check before _heard condenses adjacent identical lines. Never recurse on a re-listen.
        if whisper_review.repeating(text):
            checks["partial"] = "whisper_repetition"
        text = _heard(text)
        # A recognizer sometimes appends a channel's credit during silence. Keep the raw cue and flag the guess.
        tail = text.splitlines()[-1] if text else ""
        if re.search(r"优优独播剧场.*YoYo Television Series Exclusive|字幕.{0,15}Amara\.org", tail, re.I):
            text = text[:-len(tail)] + "【疑似片尾字幕，待复核】" + tail
            checks["partial"] = "suspect_credits"
    if not text:
        raise SaveError("no_speech", "没有识别出人声。", started=True)
    model = report.get("backend" if engine == "doubao" else "asr_model")
    record = {"source": engine, "model": model if isinstance(model, str) else None, **checks}
    if report.get("asr_failed_chunks") or report.get("asr_partial_chunks") or (engine == "stepfun" and "[StepFun未成功识别" in text):
        record["partial"] = "incomplete_chunks"
    return text, record


def _rows(text: str) -> Optional[List[Any]]:
    """The JSON list at the end of what ft printed. Its banner and its news stand in front of every answer."""
    plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
    for start in re.finditer(r"^\[", plain, re.M):
        try:
            return json.loads(plain[start.start():])
        except ValueError:
            continue
    return None


def field_theory(most: int = 100000, page: int = 500) -> List[str]:
    """Links of the X bookmarks that Field Theory already keeps on this computer. Nothing is synced here."""
    program = shutil.which("ft")
    if program is None:
        raise SaveError("companion_missing", "没有找到 Field Theory。也可以改用收藏页脚本导出 X 书签。", install=FT_INSTALL)
    links: Dict[str, None] = {}
    for offset in range(0, most, page):
        code, out, _ = run_tool([program, "list", "--limit", str(page), "--offset", str(offset), "--json"], 120)
        rows = _rows(out) if not code else None
        if rows is None:
            raise SaveError("bookmarks_unavailable", "Field Theory 没有给出书签。先运行 ft sync，再试一次。")
        for row in rows:
            number = str((row.get("tweetId") or row.get("id") or "") if isinstance(row, dict) else "")
            handle = str(row.get("authorHandle") or "i").lstrip("@") if isinstance(row, dict) else ""
            if re.fullmatch(r"[0-9]{1,20}", number):
                links[f"https://x.com/{handle if re.fullmatch('[A-Za-z0-9_]{1,15}', handle) else 'i'}/status/{number}"] = None
        if len(rows) < page:
            break
    return list(links)
