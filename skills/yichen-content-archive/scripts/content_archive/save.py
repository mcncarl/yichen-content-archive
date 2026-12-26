"""Save a list of links. A stored work is skipped, gaps an earlier run left are filled."""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from . import __version__, companions, media
from .files import SaveError, digest, document, free_name, offloaded, own_file, replace_text, text_digest, with_name
from .library import Library, current_videos, local_day, silent
from .net import TRANSIENT, Session, recorded, retry
from .posts import Post, Work, headline
from .readers import READERS, follow, identify, ready

# How much a failure counts. A platform that reaches PATIENCE without a success in between is left alone for a while,
# so running the same command again and again neither annoys it nor turns in circles.
REFUSALS = {"rate_limited": 2, "blocked_or_verification": 2, "login_required": 1, "not_available": 1, "network_error": 1,
            "timeout": 1, "certificate_error": 1, "server_error": 1, "http_error": 1, "unexpected_response": 1}
WALLS = frozenset({"rate_limited", "blocked_or_verification"})
PATIENCE = 3
REST, LONG_REST, PASS = timedelta(minutes=30), timedelta(hours=12), timedelta(hours=24)
ROUNDS = 3  # rests in a row without one success before a platform is given up for the long rest
TRIES = 3  # after this many attempts without progress a link or a gap waits for --retry
GAP = 1.0  # seconds between two works of one platform
GRACE = 60.0  # seconds a running download may exceed the time of the run
SPARE = 1024 ** 3  # bytes that stay free on the disk
# Reasons that will not change by asking again. Such links are remembered and skipped.
FINAL = frozenset({"not_found", "target_mismatch", "deleted_or_unavailable", "link_invalid_or_expired", "account_migrated", "unsupported"})
# Gaps that another run may fill. The attempts are counted.
OPEN = TRANSIENT | {"rate_limited", "login_required", "write_failed", "interrupted", "http_error", "host_not_allowed", "out_of_time"}
# The transcription is not set up. Every later run looks again, but only the user can change it.
SETUP = frozenset({"companion_missing", "missing_dependency", "missing_credential", "tool_unavailable"})
SOURCE_PAID = "socialbatchapi"
SOURCES = {"captions": "平台字幕", "whisper": "本地 Whisper", "doubao": "豆包（火山引擎）", "stepfun": "StepFun", SOURCE_PAID: "SocialBatchAPI"}
# Articles often embed original lectures, news or documentaries in other languages.
# Let local Whisper identify the language of each clip independently.
MANDARIN = frozenset({"douyin", "kuaishou", "xiaohongshu", "weibo", "wechat_channels"})
HEADING = "\n\n## 文字稿\n\n来源："


class Wish(NamedTuple):
    """What the user asked this run for."""
    media: str = "all"
    engine: Optional[str] = None
    megabytes: int = 500
    minutes: float = 8
    again: bool = False
    collection: Optional[str] = None
    high_quality: bool = False
    zhihu_browser: bool = False
    channels_resolver: Optional[str] = None
    douyin_browser: bool = False
    channels_share: Optional[str] = None
    channels_lookup: Optional[str] = None


def now(later: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + later).strftime("%Y-%m-%dT%H:%M:%SZ")


def attempt_id(work: Work) -> str:
    """Distinguish refreshed share URLs for retries without writing a share token to disk."""
    return text_digest(work.url) if work.platform == "xiaohongshu" else recorded(work.url)


def settled(entry: Dict[str, Any], source: str) -> bool:
    """Whether asking for a refused link again is pointless.

    A work that was deleted is gone under each of its addresses. For anything less clear every address, such as one with a
    newer access token, gets attempts of its own.
    """
    reason, tried = entry.get("reason"), entry.get("tried") if isinstance(entry.get("tried"), dict) else {}
    return (reason in FINAL and reason != "link_invalid_or_expired") or tried.get(source, 0) >= (1 if reason in FINAL else TRIES)


def already_refused(entry: Dict[str, Any], work: Work, wish: Wish) -> bool:
    # The old mobile reader marked long articles terminally unsupported.
    if work.platform == "douyin" and wish.douyin_browser and entry.get("reason") == "unsupported":
        return False
    return not wish.again and settled(entry, attempt_id(work))


def needed(facts: Dict[str, Any], wish: Wish) -> Optional[str]:
    """What a stored work still lacks: "read" needs its platform, "speech" only the stored videos, None is complete."""
    fresh = facts.get("tries", 0) < TRIES

    def open_(row: Dict[str, Any], reason: Optional[str]) -> bool:
        return bool(reason) and (
            wish.again or reason == "not_requested" or (reason in OPEN and fresh)
            or (reason == "video_too_large" and wish.megabytes > row.get("megabytes", wish.megabytes))
            or (reason == "out_of_time" and wish.minutes > row.get("minutes", wish.minutes)))

    pictures, clips = facts["images"], facts["videos"]
    limits = set(facts.get("limits", []))
    text_gap = facts.get("text_gap")
    if (wish.again and not facts.get("expanded_reader") and (
            (facts.get("platform") == "xiaohongshu" and facts.get("kind") == "images" and not clips and wish.media == "all")
            or (facts.get("platform") == "reddit" and not pictures and wish.media != "none")
            or (facts.get("platform") == "bilibili" and clips and not facts.get("transcript")))):
        return "read"
    if (facts.get("platform") == "wechat_channels" and wish.channels_resolver and (text_gap == "text:preview_only" or "video:unavailable" in limits)
            and (wish.again or "resolver:failed" not in limits)):
        return "read"
    if (facts.get("platform") == "wechat" and wish.channels_resolver and "video:unavailable" in limits
            and (wish.again or "resolver:failed" not in limits)):
        return "read"  # an article stored before may get the film of its card
    if facts.get("lost_text") or (text_gap and (wish.again or (fresh and text_gap != "text:preview_only"))):
        return "read"
    if wish.media != "none" and (facts.get("cover_deferred") or any(open_(row, row.get("missing")) for row in pictures)
                                or (wish.again and limits & {"images:partial", "cover:unavailable"})):
        return "read"
    if wish.again and (wish.media == "all" or wish.engine) and any(note.startswith(("video:", "audio:")) for note in limits):
        return "read"
    if wish.media == "all" and any(open_(row, row.get("missing")) for row in clips):
        return "read"
    if wordless(facts, wish):
        return "speech" if all(row.get("path") for row in current_videos(facts)) else "read"
    return None


def wordless(facts: Dict[str, Any], wish: Wish) -> bool:
    """Whether the videos of a work are to be transcribed now. Nothing else that it lacks matters here, since an engine may
    cost money."""
    words, gap = facts.get("transcript") or {}, facts.get("transcript_gap") or {}
    if not wish.engine or not current_videos(facts):
        return False
    if words:
        return wish.again and incomplete(facts)
    if gap.get("may_have_charged") and wish.engine in companions.PAID and not wish.again:
        return False
    reason = gap.get("reason")
    if reason == "no_speech":  # an answer, not a failure. Another engine may see it differently, and a thread may have grown
        if silent(facts):
            return wish.again and gap.get("engine") != wish.engine
        return wish.again or wish.engine == "whisper"
    return (not reason or wish.again or reason in SETUP or (reason in OPEN and facts.get("tries", 0) < TRIES)
            or (reason == "video_too_large" and wish.megabytes > gap.get("megabytes", wish.megabytes))
            or (reason == "out_of_time" and wish.minutes > gap.get("minutes", wish.minutes)))


def incomplete(facts: Dict[str, Any]) -> bool:
    """Whether the transcript covers less than all videos. A thread may have grown since."""
    words = facts.get("transcript") or {}
    count = len(current_videos(facts))
    return bool(words) and (bool(words.get("partial")) or words.get("videos", count) < count)


def review_payment(facts: Dict[str, Any]) -> bool:
    """An incomplete cloud result may already have consumed paid minutes."""
    gap = facts.get("transcript_gap") or {}
    return (gap.get("reason") in {"paid_run_interrupted", "provider_mismatch"} or bool(gap.get("may_have_charged"))
            or (incomplete(facts) and (facts.get("transcript") or {}).get("source") in companions.PAID))


def gaps(facts: Dict[str, Any]) -> List[str]:
    """What was asked for and did not arrive."""
    found = [facts["text_gap"]] if facts.get("text_gap") else []
    found.extend(note for note in facts.get("limits", []) if note in {
        "video:unavailable", "video:login_required", "audio:unknown", "images:partial", "cover:unavailable",
        "video:missing_dependency", "video:members_only", "audio:unavailable",
    })
    for kind in ("images", "videos"):
        reasons = [row["missing"] for row in facts[kind] if row.get("missing", "not_requested") != "not_requested"]
        found += [f"{kind}:{len(reasons)}:{reasons[0]}"] if reasons else []
    gap = facts.get("transcript_gap") if not facts.get("transcript") and not silent(facts) else None
    if incomplete(facts) or (gap and gap["reason"] == "no_speech"):
        found.append("transcript:partial")
    elif gap:
        found.append("transcript:" + gap["reason"])
    return found


def _mark(url: str) -> str:
    """The part of a file's address that stays while hosts, signatures and sizes change."""
    parts = urllib.parse.urlsplit(url)
    if (parts.hostname, parts.path) in {("mp.weixin.qq.com", "/mp/videoplayer"), ("channels.weixin.qq.com", "/finder-preview/pages/sph")}:
        return url  # the work stands in the query
    clip = re.search(r"/(?:ext_tw_video|amplify_video)/(\d+)/", url)  # below this number X gives every quality its own name
    return clip[1] if clip else max(re.split(r"[!~]", urllib.parse.urlsplit(url).path)[0].split("/"), key=len)


def _records(old: Dict[str, Any], place: Path, kind: str, urls: List[str], wanted: bool) -> List[Dict[str, Any]]:
    """One line per file, in reading order. A stored file is kept only for the picture or video it really shows, and one
    that the post no longer contains follows at the end.

    The name of a file is chosen and written down before its download. A run that was killed right after the download
    has left a complete file under that name, and the next run takes it over.
    """
    had: List[Tuple[str, Dict[str, Any], str]] = []
    for row in old.get(kind, []):
        arrived = with_name(place, row["name"]) if row.get("name") else []
        path = row.get("path") or (arrived[0].relative_to(place).as_posix() if len(arrived) == 1 else None)
        if path and (place / path).is_file():
            had.append((_mark(row["source"]), row, path))
    marks = [_mark(recorded(url)) for url in urls]
    if kind == "videos" and old.get("platform") != "wechat" and len(urls) == len(old.get(kind, [])) == 1 and had:
        had = [(marks[0], had[0][1], had[0][2])]
    found, used = [], set()
    for index, (url, mark) in enumerate(zip(urls, marks), 1):
        # Two different files under one mark mean that the mark says nothing. Then a new download is the safe way. Only the
        # number of a clip on X is certain. Of several copies the first one will do.
        same = list(dict.fromkeys(path for other, _, path in had if other == mark))
        alike = {recorded(other) for other, its in zip(urls, marks) if its == mark}
        path = same[0] if same and (mark.isdigit() or len(same) == len(alike) == 1) else None
        used.add(path)
        name = f"images/{index:03d}" if kind == "images" else "video" if len(urls) == 1 else f"video-{index}"
        found.append({"index": index, "source": recorded(url), **(
            {"path": path} if path else {"missing": "interrupted", "name": free_name(place, name)} if wanted else {"missing": "not_requested"})})
    for _, row, path in had:
        if path not in used:
            used.add(path)
            found.append({"index": len(found) + 1, "source": row["source"], "path": path, "gone": True})
    return found


def _paragraphs(title: Optional[str], body: str) -> List[str]:
    """A short sign for every paragraph of words, without what changes by itself: addresses, thread counters, votes."""
    body = re.sub(r"投票（共 \d+ 票）：(?:\s*- [^\n]*)+", "", re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)|\[\d+/\d+\]\([^)\n]*\)", "", body))
    texts = [re.sub(r"\]\([^)\n]*\)|[\s>]+", "", text) for text in [title or "", *re.split(r"\n\s*\n", body)]]
    return list(dict.fromkeys(text_digest(text)[:12] for text in texts if text and text != "---"))


def store(library: Library, session: Session, platform: str, post: Post, keys: List[str], folder: Optional[str],
          wish: Wish, deadline: float, down: Optional[SaveError] = None) -> Tuple[str, Dict[str, Any]]:
    """Write one work and return (folder, remarks). The text is on disk before the first download starts."""
    reader, remarks = READERS[platform], {}
    old = library.items[folder] if folder else {}
    name = post.title or headline(post.body)
    place = library.root / folder if folder else library.new_folder(platform, post, name)
    folder = place.relative_to(library.root).as_posix()
    facts: Dict[str, Any] = {
        "schema": "content-archive/item/1", "platform": platform, "id": old.get("id") or post.id, "kind": post.kind, "title": name,
        "author": post.author, "author_handle": post.handle, "published_at": post.published_at, "source": recorded(post.url),
        "duration": post.duration, "metrics": post.metrics, "tags": post.tags, "posts": post.posts,
        "collections": list(dict.fromkeys([*old.get("collections", []), *([wish.collection] if wish.collection else [])])),
        "saved_at": old.get("saved_at") or now(), "updated_at": now(), "keys": list(dict.fromkeys([*old.get("keys", []), *keys])),
        "images": _records(old, place, "images", post.images, wish.media != "none"),
        "videos": _records(old, place, "videos", post.videos, wish.media == "all"),
        "cover": old.get("cover"), "transcript": old.get("transcript"), "transcript_gap": old.get("transcript_gap"),
        "limits": [note for note in post.notes if not note.startswith("text:")], "content_sha256": old.get("content_sha256"),
        "text_gap": next((note for note in post.notes if note.startswith("text:")), None),
        "paragraphs": _paragraphs(post.title, post.body), "tries": old.get("tries", 0), "run": library.run,
        **({"paid": old["paid"]} if old.get("paid") else {}),
    }
    if platform == "wechat":
        reference = session.memory.get("article_reference")
        if reference:
            facts["channels_reference"] = reference
        if wish.channels_share or reference:
            remarks["channels_check"] = "matched" if reference else "unmatched"
    changed_clips = (platform == "wechat" and bool(old) and
                     [r["source"] for r in old["videos"] if not r.get("gone")] != [recorded(v) for v in post.videos])
    if changed_clips:
        # Keep the old files, never credit their transcript to a different embed.
        facts["transcript"] = None
        if review_payment(old):
            facts["transcript_gap"] = {"reason": "paid_run_interrupted", "may_have_charged": True}
        else:
            facts["transcript_gap"] = None
    if platform in {"xiaohongshu", "reddit", "bilibili"}:
        facts["expanded_reader"] = True
    if post.cover and wish.media == "none" and not facts["cover"]:
        facts["cover_deferred"] = True
    # Keep an unresolved audio warning on a previously stored clip until a replacement is really on disk.
    refresh_audio = ("audio:unknown" in old.get("limits", []) and "audio:unknown" not in facts["limits"]
                     and len(post.videos) == 1 and facts["videos"][0].get("path"))
    if refresh_audio:
        facts["limits"].append("audio:unknown")
    before = _count(facts)
    words = _words(place, facts)  # content.md may be the only place that still has them, and it is about to be put aside
    # A free text always contains its own preview. A bought one comes from somewhere else and may not.
    foreign = old.get("text_gap") != "text:preview_only" or "source:" + SOURCE_PAID in post.notes
    if changed_clips or (foreign and not set(old.get("paragraphs", [])) <= set(facts["paragraphs"])):
        remarks.update(_put_aside(place, old))
    if post.captions and not words:
        record = {"source": "captions", "videos": len(post.videos)}
        words, facts["transcript"], facts["transcript_gap"] = post.captions, _keep_words(place, record, post.captions), None
    listen = wordless(facts, wish)
    facts["tries"] += 1  # counted before the work starts, so that a killed run counts as well

    def mirrors(url: str) -> List[str]:
        return [url, *post.mirrors.get(url, [])]

    def download(url: str, path: Path, for_speech: bool = False) -> Path:
        # Some players deliver separate tracks. Their reader owns the merge and verification,
        # even for a temporary copy used only for transcription.
        handler = getattr(reader, "save_video", None)
        if handler:
            result = handler(session, url, path, wish.megabytes, deadline)
            if (result.parent != path.parent or result.stem != path.stem or result.suffix not in {".mp4", ".webm", ".mkv"}
                    or result.is_symlink() or not result.is_file() or not result.stat().st_size):
                raise SaveError("incomplete_download", "视频文件未通过归档检查。")
            return result
        smaller = post.smaller.get(url, [])
        if for_speech:
            return media.save_video(session, reader, [*reversed(smaller), *mirrors(url)], path, wish.megabytes, deadline)
        return media.save_video(session, reader, mirrors(url), path, wish.megabytes, deadline, smaller, settle=facts["tries"] > 1)

    def sound(row: Dict[str, Any], spare: Path) -> Path:
        """The video for its words only. How it looks does not matter, so the lightest version comes first."""
        if platform == "wechat" and row.get("missing") not in (None, "not_requested"):
            raise SaveError(row["missing"], "公众号视频未能保存，未重复请求。",
                            **{k: row[k] for k in ("megabytes", "minutes") if k in row})
        url = post.videos[row["index"] - 1]
        return download(url, spare / f"video-{row['index']}.mp4", for_speech=True)

    def write() -> None:
        if not _write(library, folder, facts, content(post, facts, words)):
            remarks["content_kept"] = True

    try:
        write()
    except BaseException:
        if not old:
            _discard_empty(place)
        raise
    try:
        if wish.media != "none":
            rows, older = facts["images"][:len(post.images)], facts["images"][len(post.images):]
            facts["images"] = media.save_images(session, reader, [mirrors(url) for url in post.images], place, rows, deadline) + older
            if platform == "zhihu":
                for url, image in zip(post.images, facts["images"]):
                    if url.endswith(".gif") and image.get("path") and not image["path"].endswith(".gif"):
                        if "images:partial" not in facts["limits"]:
                            facts["limits"].append("images:partial")
                        if post.mirrors.get(url):
                            image["source"] = recorded(post.mirrors[url][0])
            facts["cover"] = media.save_cover(session, reader, post.cover, place, deadline) or old.get("cover")
            if post.kind == "preview" and post.cover and not facts["cover"]:
                facts["limits"].append("cover:unavailable")
        for row, url in zip(facts["videos"], post.videos) if wish.media == "all" else ():
            if refresh_audio:
                try:
                    replacement = download(url, place / (free_name(place, "video") + ".mp4"))
                except SaveError as exc:
                    remarks["audio_retry"] = exc.code
                else:
                    row["previous_path"], row["path"] = row["path"], replacement.name
                    facts["limits"].remove("audio:unknown")
            elif not row.get("path"):
                try:
                    row["path"] = download(url, place / (row["name"] + ".mp4")).name
                    del row["missing"], row["name"]  # not before, an interruption must leave its mark
                except SaveError as exc:
                    row.update(missing=exc.code, **_numbers(exc, wish))
        via = session.memory.pop("channels_source", None)
        if via:  # of several permitted ways, the one that delivered the film
            facts["limits"] = [note for note in facts["limits"] if note not in reader.FILMS] + ["source:" + via]
    finally:
        write()
    if listen:
        remarks.update(speak(library, folder, wish, deadline, sound, down))
    _finish(library, folder, before)
    return folder, remarks


def speak(library: Library, folder: str, wish: Wish, deadline: float, fetch: Optional[Callable[[Dict[str, Any], Path], Path]] = None,
          down: Optional[SaveError] = None) -> Dict[str, Any]:
    """Add the words of every video of a stored work. A video that is not kept is fetched for the moment only. down is what
    an earlier work of this run has already found out about a transcription that is not set up."""
    facts, place, engine = {**library.items[folder], "run": library.run}, library.root / folder, wish.engine or ""
    active = current_videos(facts)
    texts, record, failed, earlier, asked = [], {}, None, facts.get("transcript"), False
    partial = None
    try:
        if down:
            raise down
        if companions.find_asr() is None:  # before anything is downloaded for it
            raise SaveError("companion_missing", "转文字要用 yichen-asr，还没有安装。", install=companions.ASR_INSTALL)
        # A paid engine that is cut off may have been paid for. Only the user decides about a second time.
        facts["transcript_gap"] = {"reason": "interrupted" if engine == "whisper" else "paid_run_interrupted"}
        _write(library, folder, facts, None)
        with tempfile.TemporaryDirectory(dir=place, prefix=".speech-") as spare:
            pending = None
            for row in active:
                try:
                    source = place / row["path"] if row.get("path") or fetch is None else fetch(row, Path(spare))
                except SaveError as exc:
                    if facts["platform"] != "wechat" or engine != "whisper" or exc.code == "out_of_time":
                        raise
                    pending = exc
                    continue
                if media.mute(source):
                    continue
                print("    正在转文字" + (f"，第 {row['index']} 个视频" if len(active) > 1 else ""), file=sys.stderr, flush=True)  # it may take minutes
                try:
                    text, record = companions.transcribe(source, place, engine, facts.get("title") or facts["id"],
                                                         "zh" if facts["platform"] in MANDARIN else "", deadline + GRACE - time.monotonic())
                    if facts["platform"] == "wechat" and len(active) > 1:
                        text = f"视频 {row['index']}\n\n{text}"
                    texts.append(text)
                    partial = record.get("partial") or partial
                except SaveError as exc:
                    if exc.code != "no_speech":  # one video with music says nothing about the next one
                        raise
                asked = True
            if pending:
                raise pending
            if not texts:
                raise SaveError("no_speech", "没有识别出人声。", started=asked)
    except SaveError as exc:
        failed = exc
        if exc.code in OPEN | {"video_too_large"} and engine != "whisper" and (asked or exc.details.get("started")):
            exc.code = "paid_run_interrupted"  # some of it was paid for already
    paid = engine in companions.PAID and (asked or bool(failed and failed.details.get("started")))
    facts["transcript_gap"] = ({"reason": failed.code, "engine": engine, "videos": len(active), **_numbers(failed, wish),
                                **({"may_have_charged": True} if paid and failed.code != "no_speech" else {})}
                               if failed and not texts and not earlier else None)
    text = None
    if texts and not ((failed or partial) and earlier and len("".join(texts)) <= len(_words(place, facts) or "")):  # half a transcript never replaces a longer one
        text = _with_words(place, facts, "\n\n".join(texts), {**record, "videos": len(active), "partial": failed.code if failed else partial})
    kept = _write(library, folder, facts, text)
    return {**({"paid_engine_used": True} if paid else {}), **({} if kept else {"content_kept": True}),
            **({"install": failed.details["install"]} if failed and failed.details.get("install") else {})}


def _with_words(place: Path, facts: Dict[str, Any], words: str, record: Dict[str, Any]) -> str:
    """The text of a work with this transcript at its end, in place of an earlier one. facts learns where it is stored."""
    try:
        known = (place / "content.md").read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):  # an editor of the user chose another encoding. Then it is theirs and stays
        known = ""
    prior_text = _words(place, facts) if facts.get("transcript") else None
    if prior_text:
        suffix = _section(facts, prior_text)
        if known.rstrip().endswith(suffix):
            known = known.rstrip()[:-len(suffix)]
    # Previous re-listen intervals describe the old audio pass only.
    previous = {k: v for k, v in (facts.get("transcript") or {}).items() if k != "whisper_rechecked"}
    facts["transcript"] = _keep_words(place, {**previous, **record}, words)
    return known.rstrip() + _section(facts, words)


def add_words(library: Library, folder: str, words: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """Give a stored work a transcript that was made elsewhere. A content.md the user has changed stays as it is."""
    facts, place = {**library.items[folder], "run": library.run}, library.root / folder
    earlier, remarks = _words(place, facts), {}
    if earlier and "".join(earlier.split()) not in "".join(words.split()):  # it says something this one does not, so its file stays
        name = facts["transcript"].get("file") or "transcript.txt"
        if not (place / name).is_file():  # the user deleted it, and only content.md still has the words
            name = own_file(place, "transcript", ".txt", earlier + "\n").name
        record, remarks = {**record, "sha256": None}, {"earlier_transcript": name}
    text = _with_words(place, facts, words, record)
    facts["transcript_gap"] = None
    kept = _write(library, folder, facts, text)
    library.write(folder, {**library.items[folder], "content_sha256": (library.items[folder].get("content_sha256") or [])[:1]})
    return remarks if kept else {**remarks, "content_kept": True}


def _keep_bought(post: Post, bought: Post) -> Post:
    """A free preview does not take the place of a text that was paid for. Its files are as welcome as ever."""
    notes = [note for note in post.notes if not note.startswith("text:")]
    notes += [note for note in bought.notes if note not in notes and not (note.startswith("images:") and post.images)
              and not (note.startswith("video:") and post.videos)]
    return replace(post, kind=bought.kind, title=bought.title, body=bought.body, notes=notes, localize=None, author=post.author or bought.author,
                   handle=post.handle or bought.handle, published_at=post.published_at or bought.published_at)


def beside(place: Path, facts: Dict[str, Any], text: str) -> Optional[str]:
    """A bought text for a work whose content.md the user has changed goes into a file next to it. Returns its name, or None when
    content.md is ours and can take the text."""
    path = place / "content.md"
    if not offloaded(path) and (not path.exists() or digest(path) in (facts.get("content_sha256") or [])):
        return None
    return own_file(place, "content-bought", ".md", text).name


def _numbers(exc: SaveError, wish: Wish) -> Dict[str, Any]:
    """What a later run must exceed to make a difference."""
    if exc.code == "out_of_time":
        return {"minutes": wish.minutes}
    return {"megabytes": exc.details["megabytes"]} if "megabytes" in exc.details else {}


def _count(facts: Dict[str, Any]) -> int:
    return sum(bool(row.get("path")) for row in facts["images"] + facts["videos"]) + bool(facts.get("transcript"))


def _finish(library: Library, folder: str, before: int) -> None:
    """The work ended in good order. Its text is the one the metadata names first, and the attempts are forgotten once
    nothing is missing or something new arrived."""
    facts = {**library.items[folder]}
    facts["content_sha256"] = (facts.get("content_sha256") or [])[:1]
    if _count(facts) > before or not [gap for gap in facts["missing"] if gap.partition("transcript:")[2] not in SETUP]:
        facts.pop("tries", None)
    library.write(folder, facts)


def _write(library: Library, folder: str, facts: Dict[str, Any], text: Optional[str]) -> bool:
    """Write metadata and text. False means the user changed content.md, and their version was left alone.

    The metadata comes first and names both the new text and the one it replaces. A crash in between cannot make the
    program take its own older text for the user's.
    """
    facts["missing"] = gaps(facts)
    path = library.root / folder / "content.md"
    there, known = digest(path) if path.exists() else None, facts.get("content_sha256") or []
    changed = offloaded(path) or (there is not None and there not in known)
    if text is not None and not changed:
        text = text.rstrip() + "\n"
        name = text_digest(text)
        facts["content_sha256"] = [name, *([there] if there not in {None, name} else [])]
    library.write(folder, {name: value for name, value in facts.items() if name != "lost_text"})
    if text is not None and not changed:
        replace_text(path, text)
    return not changed


def _put_aside(place: Path, old: Dict[str, Any]) -> Dict[str, Any]:
    """The author changed the text since it was saved. The version from then stays beside the new one."""
    path = place / "content.md"
    if not path.exists() or digest(path) not in (old.get("content_sha256") or []):
        return {}
    kept = free_name(place, f"content-{local_day(old.get('updated_at')) or 'earlier'}") + ".md"
    path.rename(place / kept)
    return {"earlier_text": kept}


def _discard_empty(place: Path) -> None:
    try:
        place.rmdir()  # refuses when anything is inside
    except OSError:
        pass


def _keep_words(place: Path, record: Dict[str, Any], words: str) -> Dict[str, Any]:
    """Store a transcript and return its record. A file of the same name that is not ours stays."""
    name = record.get("file") or "transcript.txt"
    path, text = place / name, words + "\n"
    if path.exists() and digest(path) != record.get("sha256"):
        path = own_file(place, "transcript", ".txt", text)
    else:
        replace_text(path, text)
    return {**{key: value for key, value in record.items() if value}, "file": path.name, "sha256": text_digest(text)}


def _words(place: Path, facts: Dict[str, Any]) -> Optional[str]:
    """The stored transcript. When its file is gone, the copy inside the text still counts."""
    if not facts.get("transcript"):
        return None
    for name in (facts["transcript"].get("file") or "transcript.txt", "content.md"):
        try:
            text = (place / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if name == "content.md":
            text = text.rpartition(HEADING)[2].partition("\n\n")[2] if HEADING in text else ""
        if text.strip():
            return text.strip()
    return None


def _section(facts: Dict[str, Any], words: str) -> str:
    return f"{HEADING}{SOURCES.get((facts.get('transcript') or {}).get('source'), '转写')}\n\n{words}"


def content(post: Post, facts: Dict[str, Any], words: Optional[str]) -> str:
    """The readable file. What is not stored keeps a link to where it was. The transcript always comes last."""
    stored = {url: row["path"] for url, row in zip(post.images, facts["images"]) if row.get("path")}
    if post.localize:
        stored.update({url: row["path"] for url, row in zip(post.videos, facts["videos"]) if row.get("path")})
        body, placed = post.localize(stored), set(post.images)
    else:
        body, placed = post.body, {url for url in post.images if f"]({url})" in post.body}
        for url in placed:
            body = body.replace(f"]({url})", f"]({stored.get(url) or recorded(url)})")
    parts = [body, *(f"![]({stored.get(url) or recorded(url)})" for url in post.images if url not in placed)]
    cover, clips = facts.get("cover"), [row for row in facts["videos"] if row.get("path")]
    if cover:
        parts.append(f"[![封面]({cover})]({clips[0]['path']})" if clips else f"![封面]({cover})")
    parts += [f"[较早版本的视频]({row['path']})" if facts["platform"] == "wechat" and row.get("gone")
              else f"[视频{'' if len(facts['videos']) == 1 else ' ' + str(row['index'])}]({row['path']})" for row in clips
              if facts["platform"] != "wechat" or f"]({row['path']})" not in body]
    if facts["videos"] and not clips:
        parts.append("（视频没有存在本地，见来源链接。）")
    older = [f"![]({row['path']})" for row in facts["images"] if row.get("gone")]
    if older:
        parts.append("以前存过、现在原帖里没有的图：\n\n" + "\n\n".join(older))
    if facts.get("text_gap") == "text:preview_only":
        parts.insert(0, "> 仅保存了公开预览，原内容未完整取得。")
    if "source:pullpush_snapshot" in facts["limits"]:
        parts.insert(0, "> 来自 PullPush 公开快照，可能与当前原帖不同。")
    lacks = [gap for gap in gaps(facts) if not gap.startswith("transcript:")]
    lacks.extend(note for note in facts["limits"] if note not in lacks and not note.startswith("source:"))
    fields = [("title", facts["title"]), ("platform", READERS[facts["platform"]].NAME), ("author", facts["author"]),
              ("published_at", facts["published_at"]), ("source", facts["source"]), ("saved_at", facts["saved_at"]),
              ("collections", facts["collections"]), ("not_saved", lacks)]
    return document(fields, post.title, "\n\n".join(part for part in parts if part)).rstrip() + (_section(facts, words) if words else "")


class Run:
    """One pass over a list of links. Works never tried before come first, so a stubborn one cannot hold up the rest."""

    def __init__(self, library: Library, wish: Wish, limit: int, bought: Callable[[Library, List[str]], Optional[Post]] = lambda *_: None) -> None:
        self.library, self.wish, self.limit, self.bought = library, wish, limit, bought
        self.deadline = 0.0
        self.rows: List[Dict[str, Any]] = []
        self.sessions: Dict[str, Session] = {}
        self.refusals: Dict[str, int] = {}
        self.last: Dict[str, float] = {}
        self.asked: Set[str] = set()  # platforms that got a request
        self.good: Set[str] = set()  # and gave something
        self.walls: List[Tuple[Work, Dict[str, Any], SaveError]] = []
        self.down: Optional[SaveError] = None  # why nothing can be transcribed in this run
        self.worked = 0
        self.stopped: Optional[str] = None

    def go(self, links: List[str]) -> None:
        library = self.library
        if self.wish.again and library.retry.get("until", "") <= now():  # the first run of a pass of --retry
            library.retry = {"run": library.run, "until": now(PASS)}
            for rest in library.resting.values():
                rest["until"] = ""
        first: Dict[str, Tuple[Dict[str, Any], str]] = {}
        tasks: List[Tuple[int, int, Work, Dict[str, Any]]] = []
        for number, link in enumerate(links, 1):
            row: Dict[str, Any] = {"input": number}
            self.rows.append(row)
            try:
                work = identify(link)
            except SaveError as exc:
                row.update(status="unsupported", source=recorded(link), reason=exc.code, message=exc.message)
                continue
            row.update(platform=work.platform, source=recorded(work.url))
            attempt = attempt_id(work)
            twin, previous = first.setdefault(work.key, (row, attempt))
            if twin is row:
                rank = self._plan(work, row)
                if rank is not None:
                    tasks.append((rank, number, work, row))
            else:
                row.update(status="repeated", same_as=twin["input"])
                if attempt != previous:  # such as a newer access token, for the case that the first one fails
                    tasks.append((3, number, work, row))
        self.deadline = time.monotonic() + self.wish.minutes * 60  # reading a large library costs none of it
        for rank, _, work, row in sorted(tasks, key=lambda task: task[:2]):
            if rank < 3 or (first[work.key][0]["status"] in {"failed", "unavailable"} and self._plan(work, row) is not None):
                self._do(work, row)
        self._close()

    def _wish_for(self, work: Work, folder: Optional[str]) -> Wish:
        """--retry gives every work one new chance. A long list takes several runs of the same command, and what was tried
        since the first of them is not tried over and over."""
        if not self.wish.again:
            return self.wish
        tried = max(int(self.library.unavailable.get(work.key, {}).get("run") or 0), self.library.items[folder]["run"] if folder else 0)
        return self.wish._replace(again=tried < self.library.retry["run"])

    def _plan(self, work: Work, row: Dict[str, Any]) -> Optional[int]:
        """Decide without any request. None means the row is finished, a small number means the work comes early."""
        library, folder = self.library, self.library.find(work.key)
        known, wish = library.unavailable.get(work.key, {}), self._wish_for(work, folder)
        gone = already_refused(known, work, wish)
        if folder and wish.again:
            library.notice_lost(folder)
        task = needed(library.items[folder], wish) if folder else "read"
        if folder and (task is None or (task == "read" and gone)):
            self._existing(folder, work.key, row)
            return None
        if task == "read":
            try:
                ready(work)
            except SaveError as exc:
                row.update(status="failed", reason=exc.code, message=exc.message)
                return None
            if gone:
                row.update(status="unavailable", reason=known["reason"], message=known.get("message"))
                return None
        row.update(status="remaining")
        return 2 if known or work.key in library.stumbled else 1 if folder else 0

    def _do(self, work: Work, row: Dict[str, Any]) -> None:
        library, reader = self.library, READERS[work.platform]
        if self._plan(work, row) is None:  # an earlier work of this run may have settled it
            return
        folder = library.find(work.key)
        wish = self._wish_for(work, folder)
        speech = bool(folder) and needed(library.items[folder or ""], wish) == "speech"
        if folder and speech and self.down:
            self._existing(folder, work.key, row)
            return
        if not speech and self._asleep(work.platform):
            row.update(status="remaining", reason="resting")
            return
        if self.stopped or self.worked >= self.limit or time.monotonic() >= self.deadline:
            return
        if shutil.disk_usage(library.root).free < SPARE:
            self.stopped = "disk_low"
            row.update(reason="disk_low", message="磁盘剩余不到 1 GB，已停下。")
            return
        self.worked += 1
        row["status"] = "interrupted"
        try:
            if speech and folder:
                facts = library.items[folder]
                library.write(folder, {**facts, "tries": facts.get("tries", 0) + 1, "run": library.run})
                before = _count(facts)
                remarks = speak(library, folder, wish, self.deadline)
                _finish(library, folder, before)
                self._done(folder, remarks, row)
            else:
                self._save(work, row)
        except SaveError as exc:
            self._refused(work, row, exc)
        except OSError:
            row.update(status="failed", reason="write_failed", message="写不进磁盘，请检查空间和权限。")
        except Exception as exc:  # one odd answer must not cost the rest of the list
            self._refused(work, row, SaveError("unexpected_response", f"返回的内容看不懂，这一条没有保存（{type(exc).__name__}）。"))
        if any(call["result"] == "unknown" for call in row.get("paid_calls", [])):
            row["check_billing"] = True
        print(f"[{row['input']}] {reader.NAME} {row['status']} {row.get('title') or row.get('message') or ''}", file=sys.stderr, flush=True)

    def _channels_preview(self, url: str) -> Optional[Post]:
        """At most one metadata check for an article. Failure must not discard its text."""
        work = identify(url)
        platform = "wechat_channels"
        if work.platform != platform or self._asleep(platform):
            return None
        reader = READERS[platform]
        start = max(time.monotonic(), self.last.get(platform, -1e9) + getattr(reader, "GAP", GAP))
        if start >= self.deadline:
            return None
        time.sleep(max(0.0, start - time.monotonic()))
        self.last[platform] = time.monotonic()
        session = self.sessions.setdefault(platform, Session(reader.HOSTS))
        try:
            return reader.preview(work, session, video_only=True)
        except SaveError as exc:
            if exc.code in WALLS or exc.code == "login_required":
                self._rest(platform, exc.code)
        except (ValueError, RecursionError):
            pass  # An unreadable optional preview is not a failure of the article.
        return None

    @staticmethod
    def _channels_lookup(memory: Dict[str, Any]) -> Callable[[Dict[str, Any]], Optional[str]]:
        """Paid, so one card is looked up once in a run, however often its article is read again."""
        from .readers.channels_film import share_for
        known: Dict[Any, Optional[str]] = {}

        def lookup(card: Dict[str, Any]) -> Optional[str]:
            name = card.get("ids")
            if name not in known:
                known[name] = share_for(card, memory)
            return known[name]
        return lookup

    def _save(self, work: Work, row: Dict[str, Any]) -> None:
        library, platform = self.library, work.platform
        reader = READERS[platform]
        session = self.sessions.setdefault(platform, Session(reader.HOSTS))
        time.sleep(max(0.0, self.last.get(platform, -1e9) + getattr(reader, "GAP", GAP) - time.monotonic()))
        self.last[platform] = time.monotonic()
        self.asked.add(platform)
        target = retry(lambda: follow(work, session))
        folder = library.find(target.key)
        wish = self._wish_for(target, folder)
        if folder and needed(library.items[folder], wish) is None:
            self._went_well(platform)
            self._existing(folder, work.key, row)
            return
        session.memory["douyin_browser"] = wish.douyin_browser
        session.memory["zhihu_browser"] = wish.zhihu_browser
        session.memory["channels_resolver"] = wish.channels_resolver
        session.memory["row"] = row  # a paid request is noted here before it leaves
        if platform == "wechat":
            session.memory["channels_preview"] = self._channels_preview if wish.media == "all" else None
            session.memory["channels_share"] = wish.channels_share
            session.memory["channels_lookup"] = self._channels_lookup(session.memory) if wish.channels_lookup and wish.media == "all" else None
            held = library.items[folder] if folder else {}
            session.memory["channels_known"] = held.get("channels_reference")
            session.memory["channels_kept"] = {clip["source"] for clip in held.get("videos", []) if clip.get("path")}
        session.memory["high_quality"] = wish.high_quality
        session.memory["deadline"] = self.deadline
        post = retry(lambda: reader.read(target, session))
        # A preview must never turn a previously verified recording into a missing one.
        if platform == "wechat_channels" and folder and post.kind == "preview" and library.items[folder].get("videos"):
            self._existing(folder, work.key, row)
            row.update(status="incomplete", missing=list(dict.fromkeys([*row.get("missing", []), "video:unavailable"])),
                       limits=list(dict.fromkeys([*row.get("limits", []), *post.notes])))
            return
        held = library.items[folder] if folder else {}
        if folder and "source:" + SOURCE_PAID in held.get("limits", []) and any(note.startswith("text:") for note in post.notes):
            text = self.bought(library, held["keys"])
            if text:
                post = _keep_bought(post, text)
            elif not held.get("lost_text"):  # its answer was deleted from orders/. Then what is there stays as it is
                library.write(folder, {**held, "run": library.run})
                self._went_well(platform)
                self._existing(folder, work.key, row)
                return
        self._went_well(platform)
        folder, keys = self._place(platform, post, folder, [target.key, f"{platform}:{post.id}", work.key])
        folder, remarks = store(library, session, platform, post, keys, folder, wish, self.deadline, self.down)
        for key in keys:
            library.unavailable.pop(key, None)
            library.stumbled.pop(key, None)
        self._done(folder, remarks, row)

    def _place(self, platform: str, post: Post, folder: Optional[str], names: List[str]) -> Tuple[Optional[str], List[str]]:
        """(folder of the same work if there is one, names this copy may answer to).

        A copy of a thread also holds other posts. It answers for those that follow the requested one. For the posts
        before it, another branch may go on differently. A stored thread is only continued by a longer version of itself.
        """
        library = self.library
        names += [f"{platform}:{name}" for name in post.aliases]
        folder = folder or library.find(*names)
        if post.posts:
            members = [f"{platform}:{name}" for name in post.posts]
            other = None if folder else library.find(*members)
            if other:
                held = library.items[other].get("posts") or [library.items[other]["id"]]
                folder = other if set(held) <= set(post.posts) else None
            names += members[post.posts.index(post.id) + 1:]
        return folder, [name for name in dict.fromkeys(names) if library.find(name) in {None, folder}]

    def _went_well(self, platform: str) -> None:
        self.refusals[platform] = 0
        self.good.add(platform)
        self.library.resting.pop(platform, None)

    def _done(self, folder: str, remarks: Dict[str, Any], row: Dict[str, Any]) -> None:
        facts = self.library.items[folder]
        reason = (facts.get("transcript_gap") or {}).get("reason")
        if reason in SETUP and not self.down:
            self.down = SaveError(reason, "转文字的工具没有准备好。", **({"install": remarks["install"]} if remarks.get("install") else {}))
        if review_payment(facts):
            row["check_billing"] = True
        row.update(status="incomplete" if facts["missing"] else "saved", title=facts.get("title"), path=folder, **({"speech": "none"} if silent(facts) else {}),
                   **{name: facts[name] for name in ("missing", "limits") if facts.get(name)}, **remarks)

    def _existing(self, folder: str, key: str, row: Dict[str, Any]) -> None:
        """Already stored. A new name for it, or a second collection it turned up in, is remembered."""
        facts, name = self.library.items[folder], self.wish.collection
        names = list(dict.fromkeys([*facts.get("collections", []), *([name] if name else [])]))
        if key not in facts["keys"] or names != facts.get("collections", []):
            self.library.write(folder, {**facts, "keys": list(dict.fromkeys([*facts["keys"], key])), "collections": names})
        if review_payment(facts):
            row["check_billing"] = True
        if self.wish.channels_share:
            row["channels_check"] = "not_checked"
            row["message"] = "已有存档，本次未核对附加短链。如需补查，请加 --retry。"
        row.update(status="existing", path=folder, **{name: facts[name] for name in ("missing", "limits") if facts.get(name)})

    def _refused(self, work: Work, row: Dict[str, Any], exc: SaveError) -> None:
        platform, entry = work.platform, {}
        if exc.code not in REFUSALS:  # it answered in good order, there is just nothing to have
            self.refusals[platform] = 0
        elif exc.code != "not_available" or work.key not in self.library.unavailable:  # an old dead link says nothing about today
            self.refusals[platform] = self.refusals.get(platform, 0) + REFUSALS[exc.code]
        if exc.code in WALLS:
            self.walls.append((work, row, exc))
        elif exc.code not in TRANSIENT:
            entry = self._remember(work, exc)
        if exc.code in WALLS | TRANSIENT:
            self.library.stumbled[work.key] = 1
        else:
            self.library.stumbled.pop(work.key, None)
        if self.refusals.get(platform, 0) >= PATIENCE:
            self._rest(platform, exc.code)
        row.update(status="unavailable" if settled(entry, attempt_id(work)) else "remaining" if exc.code in WALLS else "failed",
                   reason=exc.code, message=exc.message,
                   **{key: value for key, value in exc.details.items() if key in {"migrated_to", "http_status"} and value})

    def _remember(self, work: Work, exc: SaveError) -> Dict[str, Any]:
        """Count an attempt for the address that was used."""
        source, old = recorded(work.url), self.library.unavailable.get(work.key, {}).get("tried")
        tried = dict(old) if isinstance(old, dict) else {}
        attempt = attempt_id(work)
        tried[attempt] = tried.pop(attempt, 0) + 1
        entry = self.library.unavailable[work.key] = {
            "platform": work.platform, "source": source, "reason": exc.code, "message": exc.message, "checked_at": now(),
            "tried": dict(list(tried.items())[-5:]), "run": self.library.run}
        return entry

    def _asleep(self, platform: str) -> bool:
        """A platform whose pages had changed is asked again as soon as this program is a newer one."""
        rest = self.library.resting.get(platform, {})
        return rest.get("until", "") > now() and rest.get("changed", __version__) == __version__

    def _rest(self, platform: str, reason: str) -> None:
        rounds = self.library.resting.get(platform, {}).get("rounds", 0)
        self.library.resting[platform] = {"until": now(REST), "rounds": rounds, "reason": reason,
                                          **({"changed": __version__} if reason == "unexpected_response" else {})}
        self.refusals[platform] = 0

    def unsettled(self) -> Dict[str, int]:
        """How many links of each platform a later run could still save. "failed" at a wall that others passed is not one."""
        found: Dict[str, int] = {}
        for row in self.rows:
            if (row.get("status"), row.get("reason")) in {("remaining", reason) for reason in WALLS | {"resting"}} | {("failed", reason) for reason in TRANSIENT}:
                found[row["platform"]] = found.get(row["platform"], 0) + 1
        return found

    def fillable(self) -> int:
        """How many works of this run have gaps that the next run would fill by itself."""
        wish = self.wish._replace(again=False, **({"engine": None} if self.down else {}))
        return sum(row.get("status") == "incomplete"
                   and not (row.get("platform") == "wechat_channels" and "video:unavailable" in row.get("missing", []))
                   and needed(self.library.items[row["path"]], wish) is not None for row in self.rows)

    def _close(self) -> None:
        """A wall in a run that also went well counts as an attempt of that one link.

        A platform that gave nothing this time rests. After a few such rounds it rests for long, so nobody waits for ever.
        """
        for session in self.sessions.values():
            session.close()
        for work, row, exc in self.walls:
            if work.platform in self.good:
                gone = settled(self._remember(work, exc), attempt_id(work))
                passed = not self.refusals.get(work.platform) and work.platform not in self.library.resting
                row["status"] = "unavailable" if gone else "failed" if passed else "remaining"
        unsettled = self.unsettled()
        for platform in self.asked & set(unsettled):
            rest = self.library.resting.get(platform, {})
            if platform not in self.good:
                rounds = rest.get("rounds", 0) % ROUNDS + 1
                self.library.resting[platform] = {**rest, "until": now(LONG_REST if rounds == ROUNDS else REST), "rounds": rounds}
            elif self.refusals.get(platform) and any(row["platform"] == platform and row["status"] == "remaining" for _, row, _ in self.walls):
                self._rest(platform, "rate_limited")  # the last answer was a wall, and nothing worked since
