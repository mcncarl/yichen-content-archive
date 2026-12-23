"""Save a list of links. A stored work is skipped, gaps an earlier run left are filled."""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from . import companions, media
from .files import SaveError, digest, document, replace_text, text_digest
from .library import Library
from .net import TRANSIENT, Session, recorded, retry
from .posts import Post, Work, headline
from .readers import READERS, follow, identify, ready

# How much a failure counts. A platform that reaches PATIENCE without a success in between is left alone for a while,
# so running the same command again and again neither annoys it nor turns in circles.
REFUSALS = {"rate_limited": 2, "blocked_or_verification": 2, "login_required": 1, "network_error": 1, "timeout": 1,
            "certificate_error": 1, "http_error": 1, "unexpected_response": 1}
WALLS = frozenset({"rate_limited", "blocked_or_verification"})
PATIENCE = 3
REST = timedelta(minutes=30)
TRIES = 3  # after this many runs without progress a link or a gap waits for --retry
GAP = 1.0  # seconds between two works of one platform
SPARE = 1024 ** 3  # bytes that stay free on the disk
# Reasons that will not change by asking again. Such links are remembered and skipped.
FINAL = frozenset({"not_found", "target_mismatch", "deleted_or_unavailable", "link_invalid_or_expired", "account_migrated"})
# Gaps that another run may fill.
OPEN = TRANSIENT | {"rate_limited", "login_required", "write_failed", "interrupted", "http_error", "host_not_allowed",
                    "companion_missing", "missing_dependency", "tool_unavailable"}
SOURCES = {"captions": "平台字幕", "whisper": "本地 Whisper", "stepfun": "StepFun"}


class Wish(NamedTuple):
    """What the user asked this run for."""
    media: str = "all"
    engine: Optional[str] = None
    megabytes: int = 500
    again: bool = False
    collection: Optional[str] = None


def now(later: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + later).strftime("%Y-%m-%dT%H:%M:%SZ")


def settled(entry: Dict[str, Any], source: str) -> bool:
    """Whether asking for a refused link again is pointless. A new access token in the link deserves a new try."""
    return entry.get("source") == source and (entry.get("reason") in FINAL or entry.get("tries", 0) >= TRIES)


def needed(facts: Dict[str, Any], wish: Wish) -> Optional[str]:
    """What a stored work still lacks: "read" needs its platform, "speech" only the stored videos, None is complete."""
    fresh = wish.again or facts.get("tries", 0) < TRIES

    def gap(row: Dict[str, Any]) -> bool:
        reason = row.get("missing")
        return bool(reason) and (wish.again or reason == "not_requested" or (reason in OPEN and fresh) or (
            reason == "video_too_large" and wish.megabytes > row.get("megabytes", wish.megabytes)))

    pictures, clips = facts["images"], facts["videos"]
    if facts.get("lost_text") or (wish.media != "none" and any(map(gap, pictures))) or (wish.media == "all" and any(map(gap, clips))):
        return "read"
    reason = facts.get("transcript_missing")
    if wish.engine and clips and not facts.get("transcript") and (not reason or wish.again or (reason in OPEN and fresh)):
        return "speech" if all(row.get("path") for row in clips) else "read"
    return None


def store(library: Library, session: Session, platform: str, post: Post, keys: List[str], folder: Optional[str],
          wish: Wish) -> Tuple[str, Dict[str, Any]]:
    """Write one work and return (folder, remarks). The text is on disk before the first download starts."""
    reader, remarks = READERS[platform], {}
    old = library.items[folder] if folder else {}
    name = post.title or headline(post.body)
    place = library.root / folder if folder else library.new_folder(platform, post, name)
    folder = place.relative_to(library.root).as_posix()

    def records(kind: str, urls: List[str], wanted: bool) -> List[Dict[str, Any]]:
        """One line per file. A file an earlier run stored is kept."""
        had = {row["index"]: row["path"] for row in old.get(kind, []) if row.get("path") and (place / row["path"]).is_file()}
        return [{"index": index, "source": recorded(url),
                 **({"path": had[index]} if index in had else {"missing": "interrupted" if wanted else "not_requested"})}
                for index, url in enumerate(urls, 1)]

    facts: Dict[str, Any] = {
        "schema": "content-archive/item/1", "platform": platform, "id": post.id, "kind": post.kind, "title": name,
        "author": post.author, "author_handle": post.handle, "published_at": post.published_at, "source": recorded(post.url),
        "duration": post.duration, "metrics": post.metrics, "tags": post.tags,
        "collections": list(dict.fromkeys([*old.get("collections", []), *([wish.collection] if wish.collection else [])])),
        "saved_at": old.get("saved_at") or now(), "updated_at": now(), "keys": list(dict.fromkeys([*old.get("keys", []), *keys])),
        "images": records("images", post.images, wish.media != "none"), "videos": records("videos", post.videos, wish.media == "all"),
        "cover": old.get("cover"), "transcript": old.get("transcript"), "transcript_missing": old.get("transcript_missing"),
        "limits": post.notes, "content_sha256": old.get("content_sha256"),
    }
    words = _words(place) if facts["transcript"] else None
    if post.captions and not words:
        words, facts["transcript"], facts["transcript_missing"] = post.captions, {"source": "captions"}, None
        replace_text(place / "transcript.txt", words + "\n")

    def mirrors(url: str) -> List[str]:
        return [url, *post.mirrors.get(url, [])]

    def write() -> None:
        if not _write(library, folder, facts, content(post, facts, words)):
            remarks["content_kept"] = True

    write()
    try:
        if wish.media != "none":
            facts["images"] = media.save_images(session, reader, [mirrors(url) for url in post.images], place, facts["images"])
            facts["cover"] = media.save_cover(session, reader, post.cover, place)
        for row, url in zip(facts["videos"], post.videos) if wish.media == "all" else ():
            if not row.get("path"):
                try:
                    row["path"] = media.save_video(session, reader, mirrors(url), place / _clip(row, facts), wish.megabytes).name
                    del row["missing"]  # not before, an interruption must leave its mark
                except SaveError as exc:
                    row.update(missing=exc.code, **{key: exc.details[key] for key in ("megabytes",) if key in exc.details})
        facts["missing"] = gaps(facts)
        if facts["missing"]:
            facts["tries"] = 1 + (old.get("tries", 0) if facts["missing"] == old.get("missing") else 0)
    finally:
        write()
    if needed(facts, wish) and wish.engine and post.videos and not facts["transcript"]:
        remarks.update(speak(library, folder, wish, lambda row, spare: media.save_video(
            session, reader, mirrors(post.videos[row["index"] - 1]), spare / _clip(row, facts), wish.megabytes)))
    return folder, remarks


def speak(library: Library, folder: str, wish: Wish, fetch: Optional[Callable[[Dict[str, Any], Path], Path]] = None) -> Dict[str, Any]:
    """Add the words of every video of a stored work. A video that is not kept is fetched for the moment only."""
    facts, place = {**library.items[folder]}, library.root / folder
    texts, record, failed, engine = [], {}, None, wish.engine or ""
    try:
        if companions.find_asr() is None:  # before anything is downloaded for it
            raise SaveError("companion_missing", "转文字要用 yichen-asr，还没有安装。", install=companions.ASR_INSTALL)
        with tempfile.TemporaryDirectory(dir=place, prefix=".speech-") as spare:
            for row in facts["videos"]:
                source = place / row["path"] if row.get("path") or fetch is None else fetch(row, Path(spare))
                text, record = companions.transcribe(source, place, engine, facts.get("title") or facts["id"])
                texts.append(text)
    except SaveError as exc:
        failed = exc
    facts["transcript_missing"] = failed.code if failed and not texts else None
    if texts:
        words = "\n\n".join(texts)
        facts["transcript"] = {**record, **({"partial": failed.code} if failed else {})}
        replace_text(place / "transcript.txt", words + "\n")
    before, facts["missing"] = facts["missing"], gaps(facts)
    if failed and facts["missing"] == before:
        facts["tries"] = facts.get("tries", 0) + 1
    known = _words(place, "content.md") or ""
    kept = _write(library, folder, facts, known + _section(facts, "\n\n".join(texts)) if texts else None)
    paid = engine == "stepfun" and (bool(texts) or bool(failed and failed.details.get("started")))
    return {**({"paid_engine_used": True} if paid else {}), **({} if kept else {"content_kept": True}),
            **({"install": failed.details["install"]} if failed and failed.details.get("install") else {})}


def _write(library: Library, folder: str, facts: Dict[str, Any], text: Optional[str]) -> bool:
    """Write metadata and text. False means the user changed content.md, and their version was left alone.

    The metadata names the text it belongs to and is written first, so a later run can tell the two apart.
    """
    facts["missing"] = gaps(facts)
    path = library.root / folder / "content.md"
    changed = path.exists() and digest(path) != facts.get("content_sha256")
    if text is not None and not changed:
        text = text.rstrip() + "\n"
        facts["content_sha256"] = text_digest(text)
    library.write(folder, {name: value for name, value in facts.items() if name != "lost_text"})
    if text is not None and not changed:
        replace_text(path, text)
    return not changed


def _clip(row: Dict[str, Any], facts: Dict[str, Any]) -> str:
    return "video.mp4" if len(facts["videos"]) == 1 else f"video-{row['index']}.mp4"


def _words(place: Path, name: str = "transcript.txt") -> Optional[str]:
    try:
        return (place / name).read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def gaps(facts: Dict[str, Any]) -> List[str]:
    """What was asked for and did not arrive."""
    found = []
    for kind in ("images", "videos"):
        reasons = [row["missing"] for row in facts[kind] if row.get("missing", "not_requested") != "not_requested"]
        found += [f"{kind}:{len(reasons)}:{reasons[0]}"] if reasons else []
    if facts.get("transcript_missing") and not facts.get("transcript"):
        found.append("transcript:" + facts["transcript_missing"])
    return found


def _section(facts: Dict[str, Any], words: str) -> str:
    return f"\n\n## 文字稿\n\n来源：{SOURCES.get((facts.get('transcript') or {}).get('source'), '转写')}\n\n{words}"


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
    """One pass over a list of links."""

    def __init__(self, library: Library, wish: Wish, limit: int, minutes: float) -> None:
        self.library, self.wish, self.limit = library, wish, limit
        self.deadline = time.monotonic() + minutes * 60
        self.rows: List[Dict[str, Any]] = []
        self.sessions: Dict[str, Session] = {}
        self.refusals: Dict[str, int] = {}
        self.walls: List[Tuple[Work, Dict[str, Any], SaveError]] = []
        self.changed: Set[str] = set()  # platforms whose pages no longer look as expected
        self.last: Dict[str, float] = {}
        self.worked = 0
        self.stopped: Optional[str] = None

    def go(self, links: List[str]) -> None:
        seen: Dict[str, int] = {}
        for number, link in enumerate(links, 1):
            row: Dict[str, Any] = {"input": number}
            self.rows.append(row)
            try:
                work = identify(link)
            except SaveError as exc:
                row.update(status="unsupported", source=recorded(link), reason=exc.code, message=exc.message)
                continue
            row.update(platform=work.platform, source=recorded(work.url))
            if work.key in seen:
                row.update(status="repeated", same_as=seen[work.key])
                continue
            seen[work.key] = number
            self._one(work, row)
        for work, row, exc in self.walls:
            if self.refusals.get(work.platform):  # nothing worked since
                self._rest(work.platform)
            elif work.platform not in self.library.resting:  # others went through, so it is this link
                row["status"] = "failed"
                self._remember(work, exc)

    def _rest(self, platform: str) -> None:
        self.library.resting[platform] = now(REST)
        self.refusals[platform] = 0

    def _one(self, work: Work, row: Dict[str, Any]) -> None:
        library, reader, folder = self.library, READERS[work.platform], self.library.find(work.key)
        known = library.unavailable.get(work.key, {})
        gone = settled(known, recorded(work.url)) and not self.wish.again
        task = needed(library.items[folder], self.wish) if folder else "read"
        if folder and (task is None or (task == "read" and gone)):
            self._existing(folder, work.key, row)
            return
        if task == "read":
            try:
                ready(work)
            except SaveError as exc:
                row.update(status="failed", reason=exc.code, message=exc.message)
                return
            if gone:
                row.update(status="unavailable", reason=known["reason"], message=known.get("message"))
                return
            if library.resting.get(work.platform, "") > now() and not self.wish.again:
                row.update(status="remaining", reason="resting")
                return
        if self.stopped or self.worked >= self.limit or time.monotonic() >= self.deadline:
            row.update(status="remaining")
            return
        if shutil.disk_usage(library.root).free < SPARE:
            self.stopped = "disk_low"
            row.update(status="remaining", reason="disk_low", message="磁盘剩余不到 1 GB，已停下。")
            return
        self.worked += 1
        row["status"] = "interrupted"
        try:
            if folder and task == "speech":
                self._done(folder, speak(library, folder, self.wish), row)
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
        target = retry(lambda: follow(work, session))
        folder = library.find(target.key)
        if folder and needed(library.items[folder], self.wish) is None:
            self._existing(folder, work.key, row)
            return
        post = retry(lambda: reader.read(target, session))
        self.refusals[platform] = 0
        library.resting.pop(platform, None)
        keys = list(dict.fromkeys([target.key, f"{platform}:{post.id}", work.key, *(f"{platform}:{name}" for name in post.aliases)]))
        folder, remarks = store(library, session, platform, post, keys, folder or library.find(*keys), self.wish)
        for key in keys:
            library.unavailable.pop(key, None)
        self._done(folder, remarks, row)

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
        row.update(status="existing", path=folder)

    def _refused(self, work: Work, row: Dict[str, Any], exc: SaveError) -> None:
        weight = REFUSALS.get(exc.code, 0)
        self.refusals[work.platform] = self.refusals.get(work.platform, 0) + weight if weight else 0
        if exc.code in WALLS:
            self.walls.append((work, row, exc))
        elif exc.code not in TRANSIENT:
            self._remember(work, exc)
        if self.refusals[work.platform] >= PATIENCE:
            self._rest(work.platform)
            if exc.code == "unexpected_response":
                self.changed.add(work.platform)
        row.update(status="remaining" if exc.code in WALLS else "unavailable" if exc.code in FINAL else "failed",
                   reason=exc.code, message=exc.message,
                   **{key: value for key, value in exc.details.items() if key in {"migrated_to", "http_status"} and value})

    def _remember(self, work: Work, exc: SaveError) -> None:
        source, old = recorded(work.url), self.library.unavailable.get(work.key, {})
        self.library.unavailable[work.key] = {
            "platform": work.platform, "source": source, "reason": exc.code, "message": exc.message, "checked_at": now(),
            "tries": 1 + (old.get("tries", 0) if old.get("source") == source else 0)}
