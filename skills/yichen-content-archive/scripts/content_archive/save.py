"""Save a list of links. A stored work is skipped, gaps an earlier run left are filled."""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from . import companions, media
from .files import SaveError, digest, document, free_name, replace_text, text_digest, with_name
from .library import Library, local_day
from .net import TRANSIENT, Session, recorded, retry
from .posts import Post, Work, headline
from .readers import READERS, follow, identify, ready

# How much a failure counts. A platform that reaches PATIENCE without a success in between is left alone for a while,
# so running the same command again and again neither annoys it nor turns in circles.
REFUSALS = {"rate_limited": 2, "blocked_or_verification": 2, "login_required": 1, "not_available": 1, "network_error": 1,
            "timeout": 1, "certificate_error": 1, "http_error": 1, "unexpected_response": 1}
WALLS = frozenset({"rate_limited", "blocked_or_verification"})
PATIENCE = 3
REST, LONG_REST = timedelta(minutes=30), timedelta(hours=12)
ROUNDS = 3  # rests in a row without one success before a platform is given up for the long rest
TRIES = 3  # after this many attempts without progress a link or a gap waits for --retry
GAP = 1.0  # seconds between two works of one platform
GRACE = 60.0  # seconds a running download may exceed the time of the run
SPARE = 1024 ** 3  # bytes that stay free on the disk
# Reasons that will not change by asking again. Such links are remembered and skipped.
FINAL = frozenset({"not_found", "target_mismatch", "deleted_or_unavailable", "link_invalid_or_expired", "account_migrated"})
# Gaps that another run may fill. The attempts are counted.
OPEN = TRANSIENT | {"rate_limited", "login_required", "write_failed", "interrupted", "http_error", "host_not_allowed",
                    "out_of_time", "companion_missing", "missing_dependency", "tool_unavailable"}
SOURCES = {"captions": "平台字幕", "whisper": "本地 Whisper", "stepfun": "StepFun"}
MANDARIN = frozenset({"douyin", "kuaishou", "xiaohongshu", "weibo", "wechat"})
HEADING = "\n\n## 文字稿\n\n来源："


class Wish(NamedTuple):
    """What the user asked this run for."""
    media: str = "all"
    engine: Optional[str] = None
    megabytes: int = 500
    minutes: float = 8
    again: bool = False
    collection: Optional[str] = None


def now(later: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + later).strftime("%Y-%m-%dT%H:%M:%SZ")


def settled(entry: Dict[str, Any], source: str) -> bool:
    """Whether asking for a refused link again is pointless. A new access token in the link deserves a new try."""
    return entry.get("source") == source and (entry.get("reason") in FINAL or entry.get("tries", 0) >= TRIES)


def needed(facts: Dict[str, Any], wish: Wish) -> Optional[str]:
    """What a stored work still lacks: "read" needs its platform, "speech" only the stored videos, None is complete."""
    fresh = facts.get("tries", 0) < TRIES

    def open_(row: Dict[str, Any], reason: Optional[str]) -> bool:
        return bool(reason) and (
            wish.again or reason == "not_requested" or (reason in OPEN and fresh)
            or (reason == "video_too_large" and wish.megabytes > row.get("megabytes", wish.megabytes))
            or (reason == "out_of_time" and wish.minutes > row.get("minutes", wish.minutes)))

    pictures, clips = facts["images"], facts["videos"]
    if (facts.get("lost_text") or (facts.get("text_gap") and (wish.again or fresh)) or (wish.media != "none" and any(open_(row, row.get("missing")) for row in pictures))
            or (wish.media == "all" and any(open_(row, row.get("missing")) for row in clips))):
        return "read"
    words, gap = facts.get("transcript") or {}, facts.get("transcript_gap") or {}
    if wish.engine and clips and ((not words and (not gap or open_(gap, gap.get("reason")))) or (words.get("partial") and wish.again)):
        return "speech" if all(row.get("path") for row in clips) else "read"
    return None


def gaps(facts: Dict[str, Any]) -> List[str]:
    """What was asked for and did not arrive."""
    found = [facts["text_gap"]] if facts.get("text_gap") else []
    for kind in ("images", "videos"):
        reasons = [row["missing"] for row in facts[kind] if row.get("missing", "not_requested") != "not_requested"]
        found += [f"{kind}:{len(reasons)}:{reasons[0]}"] if reasons else []
    words = facts.get("transcript") or {}
    if words.get("partial"):
        found.append("transcript:partial")
    elif facts.get("transcript_gap") and not words:
        found.append("transcript:" + facts["transcript_gap"]["reason"])
    return found


def _mark(url: str) -> str:
    """The part of a file's address that stays while hosts, signatures and sizes change."""
    return max(re.split(r"[/!~?]", urllib.parse.urlsplit(url).path), key=len)


def _records(old: Dict[str, Any], place: Path, kind: str, urls: List[str], wanted: bool) -> List[Dict[str, Any]]:
    """One line per file, in reading order. A stored file is kept only for the picture or video it really shows.

    The name of a file is chosen and written down before its download. A run that was killed right after the download
    has left a complete file under that name, and the next run takes it over.
    """
    had: Dict[str, str] = {}
    for row in old.get(kind, []):
        arrived = with_name(place, row["name"]) if row.get("name") else []
        path = row.get("path") or (arrived[0].relative_to(place).as_posix() if len(arrived) == 1 else None)
        if path and (place / path).is_file():
            had[_mark(row["source"])] = path
    if kind == "videos" and len(urls) == len(old.get(kind, [])) == 1 and had:
        had = {_mark(recorded(urls[0])): next(iter(had.values()))}
    found = []
    for index, url in enumerate(urls, 1):
        path = had.get(_mark(recorded(url)))
        name = f"images/{index:03d}" if kind == "images" else "video" if len(urls) == 1 else f"video-{index}"
        found.append({"index": index, "source": recorded(url), **(
            {"path": path} if path else {"missing": "interrupted", "name": free_name(place, name)} if wanted else {"missing": "not_requested"})})
    return found


def store(library: Library, session: Session, platform: str, post: Post, keys: List[str], folder: Optional[str],
          wish: Wish, deadline: float) -> Tuple[str, Dict[str, Any]]:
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
        "body_sha256": text_digest(re.sub(r"\]\([^)\n]*\)|\s+", "", post.body)),
        "tries": old.get("tries", 0) + 1,  # counted before the work starts, so that a killed run counts as well
    }
    before = _count(facts)
    if old.get("body_sha256", facts["body_sha256"]) != facts["body_sha256"]:
        remarks.update(_put_aside(place, old))
    words = _words(place, facts)
    if post.captions and not words:
        words, facts["transcript"], facts["transcript_gap"] = post.captions, _keep_words(place, {"source": "captions"}, post.captions), None

    def mirrors(url: str) -> List[str]:
        return [url, *post.mirrors.get(url, [])]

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
            facts["images"] = media.save_images(session, reader, [mirrors(url) for url in post.images], place, facts["images"])
            facts["cover"] = media.save_cover(session, reader, post.cover, place)
        for row, url in zip(facts["videos"], post.videos) if wish.media == "all" else ():
            if not row.get("path"):
                try:
                    row["path"] = media.save_video(session, reader, mirrors(url), place / (row["name"] + ".mp4"), wish.megabytes, deadline).name
                    del row["missing"], row["name"]  # not before, an interruption must leave its mark
                except SaveError as exc:
                    row.update(missing=exc.code, **_numbers(exc, wish))
    finally:
        write()
    if wish.engine and post.videos and needed(facts, wish) in {"speech", "read"} and not (facts["transcript"] or {}).get("source") == "captions":
        remarks.update(speak(library, folder, wish, deadline, lambda row, spare: media.save_video(
            session, reader, mirrors(post.videos[row["index"] - 1]), spare / f"video-{row['index']}.mp4", wish.megabytes, deadline)))
    _finish(library, folder, before)
    return folder, remarks


def speak(library: Library, folder: str, wish: Wish, deadline: float,
          fetch: Optional[Callable[[Dict[str, Any], Path], Path]] = None) -> Dict[str, Any]:
    """Add the words of every video of a stored work. A video that is not kept is fetched for the moment only."""
    facts, place, engine = {**library.items[folder]}, library.root / folder, wish.engine or ""
    texts, record, failed = [], {}, None
    try:
        if companions.find_asr() is None:  # before anything is downloaded for it
            raise SaveError("companion_missing", "转文字要用 yichen-asr，还没有安装。", install=companions.ASR_INSTALL)
        # A paid engine that is cut off may have been paid for. Only the user decides about a second time.
        facts["transcript_gap"] = {"reason": "interrupted" if engine == "whisper" else "paid_run_interrupted"}
        _write(library, folder, facts, None)
        with tempfile.TemporaryDirectory(dir=place, prefix=".speech-") as spare:
            for row in facts["videos"]:
                source = place / row["path"] if row.get("path") or fetch is None else fetch(row, Path(spare))
                text, record = companions.transcribe(source, place, engine, facts.get("title") or facts["id"],
                                                     "zh" if facts["platform"] in MANDARIN else "", deadline + GRACE - time.monotonic())
                texts.append(text)
    except SaveError as exc:
        failed = exc
    facts["transcript_gap"] = {"reason": failed.code, **_numbers(failed, wish)} if failed and not texts else None
    text = None
    if texts:
        words = "\n\n".join(texts)
        known = (place / "content.md").read_text(encoding="utf-8") if (place / "content.md").exists() else ""
        facts["transcript"] = _keep_words(place, {**(facts.get("transcript") or {}), "partial": None, **record,
                                                  **({"partial": failed.code} if failed else {})}, words)
        text = known.split(HEADING)[0].rstrip() + _section(facts, words)
    kept = _write(library, folder, facts, text)
    paid = engine == "stepfun" and (bool(texts) or bool(failed and failed.details.get("started")))
    return {**({"paid_engine_used": True} if paid else {}), **({} if kept else {"content_kept": True}),
            **({"install": failed.details["install"]} if failed and failed.details.get("install") else {})}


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
    if not facts["missing"] or _count(facts) > before:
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
    changed = there is not None and there not in known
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
    path = place / name
    if path.exists() and digest(path) != record.get("sha256"):
        path = place / (free_name(place, "transcript") + ".txt")
    text = words + "\n"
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
        text = text if name != "content.md" else text.partition(HEADING)[2].partition("\n\n")[2]
        if text.strip():
            return text.strip()
    return None


def _section(facts: Dict[str, Any], words: str) -> str:
    return f"{HEADING}{SOURCES.get((facts.get('transcript') or {}).get('source'), '转写')}\n\n{words}"


def content(post: Post, facts: Dict[str, Any], words: Optional[str]) -> str:
    """The readable file. What is not stored keeps a link to where it was. The transcript always comes last."""
    stored = {url: row["path"] for url, row in zip(post.images, facts["images"]) if row.get("path")}
    if post.localize:
        body, placed = post.localize(stored), set(post.images)
    else:
        body, placed = post.body, {url for url in post.images if f"]({url})" in post.body}
        for url in placed:
            body = body.replace(f"]({url})", f"]({stored.get(url) or recorded(url)})")
    parts = [body, *(f"![]({stored.get(url) or recorded(url)})" for url in post.images if url not in placed)]
    cover, clips = facts.get("cover"), [row for row in facts["videos"] if row.get("path")]
    if cover:
        parts.append(f"[![封面]({cover})]({clips[0]['path']})" if clips else f"![封面]({cover})")
    parts += [f"[视频{'' if len(facts['videos']) == 1 else ' ' + str(row['index'])}]({row['path']})" for row in clips]
    if facts["videos"] and not clips:
        parts.append("（视频没有存在本地，见来源链接。）")
    lacks = [gap for gap in gaps(facts) if not gap.startswith("transcript:")] + facts["limits"]
    fields = [("title", facts["title"]), ("platform", READERS[facts["platform"]].NAME), ("author", facts["author"]),
              ("published_at", facts["published_at"]), ("source", facts["source"]), ("saved_at", facts["saved_at"]),
              ("collections", facts["collections"]), ("not_saved", lacks)]
    return document(fields, post.title, "\n\n".join(part for part in parts if part)).rstrip() + (_section(facts, words) if words else "")


class Run:
    """One pass over a list of links. Works never tried before come first, so a stubborn one cannot hold up the rest."""

    def __init__(self, library: Library, wish: Wish, limit: int) -> None:
        self.library, self.wish, self.limit = library, wish, limit
        self.deadline = time.monotonic() + wish.minutes * 60
        self.rows: List[Dict[str, Any]] = []
        self.sessions: Dict[str, Session] = {}
        self.refusals: Dict[str, int] = {}
        self.last: Dict[str, float] = {}
        self.asked: Set[str] = set()  # platforms that got a request
        self.good: Set[str] = set()  # and gave something
        self.worked = 0
        self.stopped: Optional[str] = None

    def go(self, links: List[str]) -> None:
        if self.wish.again:
            self.library.resting.clear()
        first: Dict[str, Dict[str, Any]] = {}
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
            twin = first.setdefault(work.key, row)
            if twin is row:
                rank = self._plan(work, row)
                if rank is not None:
                    tasks.append((rank, number, work, row))
            else:
                row.update(status="repeated", same_as=twin["input"])
                if row["source"] != twin["source"]:  # such as a newer access token, for the case that the first one fails
                    tasks.append((3, number, work, row))
        for rank, _, work, row in sorted(tasks, key=lambda task: task[:2]):
            if rank < 3 or (first[work.key]["status"] in {"failed", "unavailable"} and self._plan(work, row) is not None):
                self._do(work, row)
        self._close()

    def _plan(self, work: Work, row: Dict[str, Any]) -> Optional[int]:
        """Decide without any request. None means the row is finished, a small number means the work comes early."""
        library, folder = self.library, self.library.find(work.key)
        known = library.unavailable.get(work.key, {})
        gone = settled(known, recorded(work.url)) and not self.wish.again
        if folder and self.wish.again:
            library.notice_lost(folder)
        task = needed(library.items[folder], self.wish) if folder else "read"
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
        return 2 if known else 1 if folder else 0

    def _do(self, work: Work, row: Dict[str, Any]) -> None:
        library, reader = self.library, READERS[work.platform]
        if self._plan(work, row) is None:  # an earlier work of this run may have settled it
            return
        folder = library.find(work.key)
        speech = bool(folder) and needed(library.items[folder or ""], self.wish) == "speech"
        if not speech and library.resting.get(work.platform, {}).get("until", "") > now():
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
                library.write(folder, {**facts, "tries": facts.get("tries", 0) + 1})
                before = _count(facts)
                remarks = speak(library, folder, self.wish, self.deadline)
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
        print(f"[{row['input']}] {reader.NAME} {row['status']} {row.get('title') or row.get('message') or ''}", file=sys.stderr, flush=True)

    def _save(self, work: Work, row: Dict[str, Any]) -> None:
        library, platform = self.library, work.platform
        reader = READERS[platform]
        session = self.sessions.setdefault(platform, Session(reader.HOSTS))
        time.sleep(max(0.0, self.last.get(platform, -1e9) + getattr(reader, "GAP", GAP) - time.monotonic()))
        self.last[platform] = time.monotonic()
        self.asked.add(platform)
        target = retry(lambda: follow(work, session))
        folder = library.find(target.key)
        if folder and needed(library.items[folder], self.wish) is None:
            self._went_well(platform)
            self._existing(folder, work.key, row)
            return
        post = retry(lambda: reader.read(target, session))
        self._went_well(platform)
        folder, keys = self._place(platform, post, folder, [target.key, f"{platform}:{post.id}", work.key])
        folder, remarks = store(library, session, platform, post, keys, folder, self.wish, self.deadline)
        for key in keys:
            library.unavailable.pop(key, None)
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
        row.update(status="incomplete" if facts["missing"] else "saved", title=facts.get("title"), path=folder,
                   **{name: facts[name] for name in ("missing", "limits") if facts.get(name)}, **remarks)

    def _existing(self, folder: str, key: str, row: Dict[str, Any]) -> None:
        """Already stored. A new name for it, or a second collection it turned up in, is remembered."""
        facts, name = self.library.items[folder], self.wish.collection
        names = list(dict.fromkeys([*facts.get("collections", []), *([name] if name else [])]))
        if key not in facts["keys"] or names != facts.get("collections", []):
            self.library.write(folder, {**facts, "keys": list(dict.fromkeys([*facts["keys"], key])), "collections": names})
        row.update(status="existing", path=folder, **({"missing": facts["missing"]} if facts["missing"] else {}))

    def _refused(self, work: Work, row: Dict[str, Any], exc: SaveError) -> None:
        platform, source, entry = work.platform, recorded(work.url), {}
        self.refusals[platform] = self.refusals.get(platform, 0) + REFUSALS[exc.code] if exc.code in REFUSALS else 0
        if exc.code not in TRANSIENT:
            old = self.library.unavailable.get(work.key, {})
            entry = self.library.unavailable[work.key] = {
                "platform": platform, "source": source, "reason": exc.code, "message": exc.message, "checked_at": now(),
                "tries": 1 + (old.get("tries", 0) if old.get("source") == source else 0)}
        if self.refusals[platform] >= PATIENCE:
            self._rest(platform, changed=exc.code == "unexpected_response")
        row.update(status="unavailable" if settled(entry, source) else "remaining" if exc.code in WALLS else "failed",
                   reason=exc.code, message=exc.message,
                   **{key: value for key, value in exc.details.items() if key in {"migrated_to", "http_status"} and value})

    def _rest(self, platform: str, changed: bool = False) -> None:
        """changed: its pages no longer look as expected. Then waiting is no remedy."""
        rounds = self.library.resting.get(platform, {}).get("rounds", 0)
        self.library.resting[platform] = {"until": now(REST), "rounds": rounds, **({"changed": True} if changed else {})}
        self.refusals[platform] = 0

    def unsettled(self) -> Dict[str, int]:
        """How many links of each platform a later run could still save. A wall that others passed is about its own link."""
        found: Dict[str, int] = {}
        for row in self.rows:
            platform, reason = row.get("platform", ""), row.get("reason")
            if row.get("status") in {"failed", "remaining"} and (
                    reason in TRANSIENT | {"resting"} or (reason in WALLS and (platform in self.library.resting or platform not in self.good))):
                found[platform] = found.get(platform, 0) + 1
        return found

    def _close(self) -> None:
        """A platform that gave nothing this time rests. After a few such rounds it rests for long, so nobody waits for ever."""
        for platform in self.asked:
            if platform not in self.good and platform in self.unsettled():
                rest = self.library.resting.get(platform, {})
                rounds = rest.get("rounds", 0) % ROUNDS + 1
                self.library.resting[platform] = {**rest, "until": now(LONG_REST if rounds == ROUNDS else REST), "rounds": rounds}
            elif self.refusals.get(platform) and any(row.get("platform") == platform and row.get("reason") in WALLS for row in self.rows):
                self._rest(platform)  # the last answer was a wall, and nothing worked since
