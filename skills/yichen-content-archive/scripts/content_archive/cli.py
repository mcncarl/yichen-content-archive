"""Three commands: save, search, status. Each prints one JSON object, progress goes to stderr."""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shutil
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import __version__, companions, paid
from .files import SaveError, replace_json
from .library import Library, default_root, look
from .net import TRANSIENT, Session, recorded, retry
from .readers import READERS, follow, identify, read_links, ready
from .readers.wechat_channels import channels_film
from .posts import Work
from .save import ROUNDS, Run, Wish, already_refused, needed, now
from .tools import stop_signals

MAX_FILE = 8 * 1024 * 1024
SHOWN = 60  # rows in the printed report. The full list is in the run record


VISIBLE = {"douyin": READERS["douyin"].douyin_article, "zhihu": READERS["zhihu"].zhihu_browser}  # readers of visible pages, if this build has them


def _browser_default(platform: str) -> str:
    return "auto" if VISIBLE[platform] and os.environ.get(f"YICHEN_ARCHIVE_{platform.upper()}_BROWSER") == "auto" else "off"


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="archive.py", description="Keep a personal, searchable copy of public posts.")
    top.add_argument("--version", action="version", version=__version__)
    sub = top.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--library", metavar="DIR", help=f"Archive folder. Default: $YICHEN_ARCHIVE_HOME or {default_root()}")

    cmd = sub.add_parser("save", parents=[common], help="Save links that are not stored yet and fill earlier gaps")
    cmd.add_argument("links", nargs="*", help="Links of single posts, articles or videos")
    cmd.add_argument("--from", dest="source", metavar="FILE", help="A text file with links, - for standard input, "
                     "or fieldtheory for the X bookmarks Field Theory keeps on this computer")
    cmd.add_argument("--collection", metavar="NAME", help="Remember where the links came from, such as 抖音收藏")
    cmd.add_argument("--media", choices=("all", "images", "none"), default="all", help="all (default) stores video files as well")
    cmd.add_argument("--transcribe", choices=companions.ENGINES, help="Turn speech into text through an installed yichen-asr. "
                     "whisper runs locally, doubao and stepfun send audio to a provider and may cost money")
    cmd.add_argument("--high-quality", action="store_true", help="Prefer higher resolution on X, Kuaishou and Bilibili for new downloads")
    for platform, reader in VISIBLE.items():
        if reader:
            cmd.add_argument(f"--{platform}-browser", choices=("auto", "off"), default=_browser_default(platform), help=reader.HELP)
        else:
            cmd.set_defaults(**{f"{platform}_browser": "off"})
    cmd.add_argument("--channels-share", metavar="URL", action="append",
                     help="Check one public Channels share against the single embedded card of one WeChat article")
    cmd.set_defaults(channels_resolver=None, channels_lookup=None)
    if channels_film:
        channels_film.add_options(cmd)
    cmd.add_argument("--max-video", type=int, default=500, metavar="MB", help="Leave out larger video files (default 500)")
    cmd.add_argument("--limit", type=int, default=30, metavar="N", help="Work on at most N links in this run (default 30)")
    cmd.add_argument("--minutes", type=float, default=8, help="Start nothing new after this time (default 8)")
    cmd.add_argument("--retry", action="store_true", help="Also ask again for links and files recorded as unavailable")
    cmd.add_argument("--preview", action="store_true", help="Offline. Show what a run would do and who would be asked")

    buy = argparse.ArgumentParser(add_help=False)
    buy.add_argument("links", nargs="*", help="Links the free way could not read in full")
    buy.add_argument("--from", dest="source", metavar="FILE", help="A text file with links, or - for standard input")
    buy.add_argument("--account", metavar="LINK", help="The posts of one account as a list of links. For WeChat, any article of the account")
    buy.add_argument("--posts", type=int, default=20, metavar="N", help=f"With --account: how many recent posts (default 20, at most {paid.MOST_POSTS})")
    buy.add_argument("--max-minutes", type=int, default=15, metavar="N", help="Longest speech to pay for in one video. Longer ones are left out, free of charge (default 15)")
    buy.add_argument("--rebuy", action="store_true", help="Also buy again what was paid for before and could not be stored")
    buy.set_defaults(collection=None)
    words = buy.add_mutually_exclusive_group()
    words.add_argument("--with-transcript", action="store_true", help="Also the spoken words where the platform is mostly text")
    words.add_argument("--text-only", action="store_true", help="No spoken words, also not for video platforms")
    sub.add_parser("quote", parents=[common, buy], help=f"Free, no key. The links go to {paid.HOST}, which answers what filling the gaps would cost")
    cmd = sub.add_parser("fill", parents=[common, buy], help=f"Paid, with your own {paid.HOST} account. Buys what a quote has shown and stores it")
    cmd.add_argument("--max-credits", type=int, required=True, metavar="N", help="The limit the user agreed to for what this run orders. The service enforces it")
    cmd.add_argument("--minutes", type=float, default=8, help="Wait at most this long for results (default 8). A later run goes on from there")

    cmd = sub.add_parser("search", parents=[common], help="Find stored works. Every word must occur. Without words, list the newest")
    cmd.add_argument("words", nargs="*")
    cmd.add_argument("--platform", choices=tuple(READERS))
    cmd.add_argument("--collection", metavar="NAME")
    cmd.add_argument("--since", metavar="YYYY-MM-DD", help="Published on this day or later")
    cmd.add_argument("--until", metavar="YYYY-MM-DD", help="Published on this day or earlier")
    cmd.add_argument("--limit", type=int, default=20)

    sub.add_parser("status", parents=[common], help="Offline. What is stored, what is missing, which companions are installed")
    return top


def _input(args: argparse.Namespace) -> Tuple[List[str], Optional[str], int]:
    """(links in order, name of the collection, links that stand in comment lines and are left out)."""
    links, name, commented = list(args.links), args.collection, 0
    for link in links:
        if not re.match(r"https?://", link, re.I):
            raise SaveError("invalid_url", "链接要以 http:// 或 https:// 开头。")
    if args.source == "fieldtheory":
        links += companions.field_theory()
        name = name or "X 书签"
    elif args.source:
        path = Path(args.source).expanduser()
        try:
            raw = sys.stdin.buffer.read(MAX_FILE + 1) if args.source == "-" else path.open("rb").read(MAX_FILE + 1)
            text = raw.decode("utf-8-sig")
        except OSError:
            raise SaveError("no_link_file", "链接文件读不到，请检查路径。") from None
        except UnicodeDecodeError:
            raise SaveError("no_link_file", "链接文件要是 UTF-8 文本。") from None
        if len(raw) > MAX_FILE:
            raise SaveError("no_link_file", "链接文件太大，请分成几份。")
        found, commented = read_links(text)
        if not found:
            raise SaveError("no_links", "文件里没有找到链接。")
        links += found
        header = re.search(r"^#\s*collection:\s*(\S.{0,40}?)\s*$", text, re.M)
        name = name or (header[1] if header else None)
    if not links:
        raise SaveError("no_links", "给一个链接，或者用 --from 指定链接文件。")
    return links, name, commented


def _library(args: argparse.Namespace, create: bool = False) -> Library:
    return Library(Path(args.library) if args.library else default_root(), create=create)


def _preview(args: argparse.Namespace, links: List[str], wish: Wish) -> Dict[str, Any]:
    try:
        library: Optional[Library] = _library(args)
    except SaveError as exc:
        if exc.code != "no_archive":
            raise
        library = None
    tally: Counter = Counter()
    refused, asked, seen = [], {}, set()
    for number, link in enumerate(links, 1):
        try:
            work = identify(link)
            folder = library.find(work.key) if library else None
            if not folder:
                ready(work)
        except SaveError as exc:
            tally["unsupported"] += 1
            refused.append({"input": number, "source": recorded(link), "reason": exc.code, "message": exc.message})
            continue
        if work.key in seen:
            tally["repeated"] += 1
            continue
        seen.add(work.key)
        gone = bool(library) and already_refused(library.unavailable.get(work.key, {}), work, wish)
        task = needed(library.items[folder], wish) if library and folder else "read"
        if folder and (task is None or (task == "read" and gone)):
            tally["existing"] += 1
        elif task == "speech":
            tally["speech_only"] += 1
        elif gone:
            tally["unavailable"] += 1
        else:
            tally["to_do"] += 1
            reader = READERS[work.platform]
            group = asked.setdefault(work.platform, {"name": reader.NAME, "links": 0, "asks": sorted(
                {*getattr(reader, "READER", reader.HOSTS), *(reader.MEDIA if wish.media != "none" or wish.engine else ())})})
            group["links"] += 1
            if work.platform == "douyin" and wish.douyin_browser:
                group["fallback"] = VISIBLE["douyin"].FALLBACK
            if work.platform == "wechat" and (wish.media == "all" or wish.engine):
                group["asks"] = sorted({*group["asks"], *reader.VIDEO_HOSTS})
            if work.platform == "wechat" and wish.media == "all":
                group["asks"] = sorted({*group["asks"], "channels.weixin.qq.com"})
                group["channels"] = ("向微信核对另附短链的公开账号和说明，匹配才关联。" if wish.channels_share else
                                     "原文单列一条视频号短链时，可能向微信核对其公开账号和说明。")
            if work.platform in {"wechat_channels", "wechat"} and wish.channels_resolver:
                channels_film.plan(group, wish)
            if work.platform == "zhihu" and wish.zhihu_browser and work.id.startswith(("answer-", "article-")):
                group["fallback"] = VISIBLE["zhihu"].FALLBACK
    out: Dict[str, Any] = {"command": "save", "mode": "offline_preview", "library": str(library.root if library else
                           Path(args.library or default_root()).expanduser().absolute()),
                           "counts": {"links": len(links), **tally}, "platforms": asked}
    if wish.engine:
        out["speech"] = "yichen-asr，本机免费" if wish.engine == "whisper" else f"yichen-asr，声音会发给{companions.PAID[wish.engine]}，可能按你的账号计费"
    if refused:
        out["unsupported"] = refused[:SHOWN]
    return out


def save(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    if args.limit < 1 or args.max_video < 1 or not args.minutes > 0:
        raise SaveError("invalid_option", "--limit、--max-video 和 --minutes 都要大于 0。")
    candidate = None
    if args.channels_share:
        from .readers.wechat_card import share_url
        candidate = share_url({"href": args.channels_share[0]})
        if (len(args.channels_share) != 1 or not candidate or args.source or len(args.links) != 1
                or args.media != "all" or identify(args.links[0]).platform != "wechat"):
            raise SaveError("invalid_option", "--channels-share 只用于完整保存一篇公众号原文时核对一条公开短链。不能与清单合用。")
    if args.channels_resolver or args.channels_lookup:
        channels_film.check(args, identify(args.links[0]).platform if len(args.links) == 1 and not args.source else None)
    links, name, commented = _input(args)
    wish = Wish(args.media, args.transcribe, args.max_video, args.minutes, args.retry, name, args.high_quality,
                args.zhihu_browser == "auto", args.channels_resolver, args.douyin_browser == "auto", candidate, args.channels_lookup)
    if args.preview:
        return 0, _preview(args, links, wish)
    library = _library(args, create=True)
    run = Run(library, wish, args.limit, paid.bought)
    with library.locked(), stop_signals():
        library.scan()  # another run may have finished in between
        library.prepare()
        started, again, advice = datetime.now(), None, []
        try:
            run.go(links)
            again, advice = _advice(run)
            if again is None:  # nothing is left of a pass of --retry
                library.retry = {}
        finally:
            counts = dict(Counter(row.get("status", "interrupted") for row in run.rows))
            library.publish()
            library.prepare()  # the user may have cleared these folders away meanwhile
            record = library.root / "runs" / f"{started:%Y%m%d-%H%M%S-%f}.json"
            replace_json(record, {"schema": "content-archive/run/1", "version": __version__, "finished_at": now(), "media": wish.media,
                                  "collection": name, "counts": {"links": len(links), **counts}, "items": run.rows})
    changed = [row for row in run.rows
               if row.get("check_billing") or row.get("channels_check")
               or (row["status"] not in {"existing", "repeated"} and (row["status"] != "remaining" or row.get("reason")))]
    good = counts.get("saved", 0) + counts.get("incomplete", 0) + counts.get("existing", 0)
    out: Dict[str, Any] = {"command": "save", "library": str(library.root), "open_first": str(library.root / "index.md"),
                           "counts": {"links": len(links), **counts}, "items": changed[:SHOWN],
                           "record": str(record.relative_to(library.root))}
    if len(changed) > SHOWN:
        out["more_items_in_record"] = len(changed) - SHOWN
    lacking = sum(row["status"] == "existing" and bool(row.get("missing")) for row in run.rows)
    if lacking:
        out["existing_but_incomplete"] = lacking
    if commented:
        out["links_in_comments"] = commented
    if name:
        out["collection"] = name
    out["again"], out["next"] = again, advice
    return (0 if good or counts.get("remaining") else 1), {key: value for key, value in out.items() if value}


def _to_buy(args: argparse.Namespace, links: List[str], library: Optional[Library], settled: Iterable[Dict[str, Any]] = ()) -> Tuple[
        List[Tuple[Work, bool]], List[Dict[str, Any]], List[str]]:
    """(works with the wish for their words, links that cannot be bought, names of works that lack nothing). settled are the orders this run
    has just finished. The user has not heard yet how they ended, so not even --rebuy repeats them."""
    wanted: Dict[str, Tuple[Work, bool]] = {}
    refused: List[Dict[str, Any]] = []
    there: List[str] = []
    owed = paid.unshelved(settled if args.rebuy else paid.entries(library)) if library else frozenset()
    for link in links:
        try:
            work = identify(link)
            if not work.id:  # a short link says nothing about what it leads to
                work = retry(lambda work=work: follow(work, Session(READERS[work.platform].HOSTS)))
        except SaveError as exc:
            refused.append({"source": recorded(link), "reason": exc.code, "message": exc.message})
            continue
        if library and library.unavailable.get(work.key, {}).get("reason") == "unsupported":  # paying would only bring its title
            refused.append({"platform": work.platform, "source": recorded(work.url), "reason": "unsupported", "message": "这类内容 SocialBatchAPI 也给不出正文。"})
            continue
        words = args.with_transcript or (work.platform in paid.SPOKEN and not args.text_only)
        folder = library.find(work.key) if library else None
        facts = library.items[folder] if library and folder else None
        if not paid.lacks(facts, words) or (library and facts and not words and facts.get("lost_text") and paid.bought(library, facts["keys"])):
            there += [work.key] if work.key not in there else []
        elif work.key in owed:
            refused.append({"platform": work.platform, "source": recorded(work.url), "reason": "paid_already",
                            "message": "这条付过费，但没能放进资料库，不会自动再买。原始结果在 orders 文件夹里。用户确实要再买一次时加 --rebuy。"})
        else:
            wanted.setdefault(work.key, (work, words))
    return list(wanted.values()), refused, there


def _checked(args: argparse.Namespace) -> None:
    if args.account and (args.links or args.source):
        raise SaveError("invalid_option", "--account 单独用，一次一个账号，不和链接、清单一起给。")
    if not 1 <= args.posts <= paid.MOST_POSTS or not 1 <= args.max_minutes <= 240:
        raise SaveError("invalid_option", f"--posts 是 1 到 {paid.MOST_POSTS}，--max-minutes 是 1 到 240。")


def _locked(platform: Optional[str]) -> str:
    """Why the links of a bought list cannot be saved for free, or nothing."""
    return "" if VISIBLE.get(str(platform)) else paid.LOCKED.get(str(platform), "")


def _priced(orders: List[paid.Order]) -> Dict[str, Any]:
    usual, most = sum(order.usual for order in orders), sum(order.most for order in orders)
    return {"usual_credits": usual, "usual_usd": paid.usd(usual), "at_most_credits": most, "at_most_usd": paid.usd(most)}


def quote(args: argparse.Namespace) -> Dict[str, Any]:
    _checked(args)
    try:
        library: Optional[Library] = _library(args)
    except SaveError as exc:
        if exc.code != "no_archive":
            raise
        library = None
    links = [] if args.account else _input(args)[0]
    api = paid.Api()
    out: Dict[str, Any] = {"command": "quote", "asked": paid.HOST, "charged_credits": 0}
    try:
        if args.account:
            order = paid.plan_account(api, paid.account_target(args.account)[0], args.posts)
            orders, refused, there = [order], [], []
            out["to_buy"] = [{"list_of": paid.address(args.account), "posts": order.body["limit"], "links_free_to_save": not _locked(order.platform), **_priced([order])}]
        else:
            wanted, refused, there = _to_buy(args, links, library)
            orders, more = paid.plan_posts(api, wanted, args.max_minutes) if wanted else ([], [])
            refused += more
            out["to_buy"] = [{"platform": READERS[next(iter(order.works.values())).platform].NAME, "links": len(order.works),
                              "transcript": order.minutes is not None, **({"longest_minutes": order.minutes} if order.minutes else {}),
                              **_priced([order])} for order in orders]
    finally:
        api.close()
    out.update(_priced(orders))
    if there:
        out["nothing_missing"] = len(there)
    if refused:
        out["not_possible"] = refused[:SHOWN]
    if orders:
        most = out["at_most_credits"]
        out["next"] = [f"先把价格告诉用户：一般 {out['usual_credits']} 积分（{out['usual_usd']} 美元），最多 {most} 积分（{out['at_most_usd']} 美元）。"
                       + ("一般价按每条说话 1 分钟以内算，更长的按分钟加，不会超过上限。" if any(order.minutes for order in orders) else "")
                       + "".join(f"买到的只是标题和链接。{_locked(order.platform)}要正文还得逐条另外付费，先跟用户说清楚。" for order in orders if _locked(order.platform))
                       + f"用户同意后，把 quote 换成 fill，其他参数不变，再加 --max-credits {most}。"]
    elif there and not refused:
        out["next"] = ["这些内容资料库里已经有了，不用买。"]
    return out


def fill(args: argparse.Namespace, say: Callable[[Dict[str, Any]], None]) -> int:
    """Finish earlier orders, then place what was agreed to. The report is out before an order counts as told, so a stop at any
    moment leaves a charge to the next report instead of hiding it."""
    _checked(args)
    if args.max_credits < 1 or not args.minutes > 0:
        raise SaveError("invalid_option", "--max-credits 填用户同意的积分上限，--minutes 要大于 0。")
    links = [] if args.account else _input(args)[0]  # a bad list is a reason to stop before anything else
    api = paid.Api(paid.my_key())
    library = _library(args, create=True)
    deadline = time.monotonic() + args.minutes * 60
    with library.locked(strict=True), stop_signals():
        library.scan()
        library.prepare()
        started, report, refused, there, stopped, label = datetime.now(), paid.Report(), [], [], None, None

        def tidy() -> None:
            api.close()
            library.publish()
            library.prepare()
            record = library.root / "runs" / f"{started:%Y%m%d-%H%M%S-%f}.json"
            replace_json(record, {"schema": "content-archive/run/1", "version": __version__, "command": "fill", "finished_at": now(),
                                  "charged_credits": report.charged(), "items": report.rows, "lists": report.lists})
        try:
            paid.settle(api, library, deadline, report)  # what an earlier run ordered comes first
            if args.account:
                target, label = paid.account_target(args.account)
                order = paid.plan_account(api, target, args.posts)
                known = paid.recent_list(library, order, report, args.rebuy)
                orders = [] if known else [order]
                if known and all(known != {name: value for name, value in found.items() if name != "ordered_earlier"} for found in report.lists):
                    report.lists.append({**known, "bought_before": True, "credits": 0})
            else:
                wanted, refused, there = _to_buy(args, links, library, report.orders)
                orders, more = paid.plan_posts(api, wanted, args.max_minutes) if wanted else ([], [])
                refused += more
                for key in there:
                    report.rows += paid.restore(library, key)
            most = sum(order.most for order in orders)
            if most > args.max_credits:
                raise SaveError("over_limit", f"这一单最多可能要 {most} 积分，超过了同意的 {args.max_credits}。没有下单。先用 quote 重新报价，再请用户确认。",
                                at_most_credits=most)
            if orders:
                paid.ready(api)
            for order in orders:
                entry = paid.place(api, library, order, label)
                report.add(library, entry, paid.collect(api, library, entry, deadline))
        except SaveError as exc:
            stopped = exc
        except KeyboardInterrupt:
            stopped = SaveError("interrupted", STOPPED)
        except OSError as exc:
            stopped = SaveError("write_failed", _trouble(exc) + "已经存好的都在。")
        except SystemExit:  # told to end at once. The next run gives the report
            tidy()
            raise
        try:
            tidy()
        except KeyboardInterrupt:
            stopped = stopped or SaveError("interrupted", STOPPED)
        except OSError as exc:
            stopped = stopped or SaveError("write_failed", _trouble(exc) + "已经存好的都在。")
        code, out = _bought(library, report, refused, len(there), stopped)
        say(out)
        for _ in range(2):  # a stop just now would only make the next run tell the same once more
            try:
                paid.close(library, report.orders)
                break
            except (OSError, KeyboardInterrupt):
                continue
    return code


STOPPED = "已停下。如果有一单已经发出，它会在上限内照常处理和扣费。再跑一次 fill 会先把它核对清楚，不会重复下单。"


def _bought(library: Library, report: paid.Report, refused: List[Dict[str, Any]], there: int, stopped: Optional[SaveError]) -> Tuple[int, Dict[str, Any]]:
    """(exit code, report) of a paid run."""
    told, lists, credits, advice = report.rows, report.lists, report.charged(), []
    try:
        open_ = paid.still_open(library, report.orders)
    except SaveError:
        open_ = []  # said already
    if open_:
        advice.append("还有没结的单，可能会在上限内扣费。用同样的命令再跑一次，会接着取，不会重复下单。")
    for found in lists:
        locked, name = _locked(found["platform"]), f"--from \"{found.get('list')}\""
        found["free_to_save"] = 0 if locked else found["free_to_save"]
        advice.append(found["message"] if found.get("message") else f"清单有 {found['posts']} 条。" + (
            f"用 save {name} 免费逐条存下来。" if found["free_to_save"] == found["posts"] else
            f"用 save {name} 能免费存 {found['free_to_save']} 条，其余用 quote {name} 查价。" if found["free_to_save"] else
            f"{locked}要正文就用 quote {name} 查价，用户同意再逐条买。"))
    filled = [row for row in told if row["status"] == "filled"]
    if filled:
        advice.append("报给用户：花了多少积分，补到了什么。" + ("视频号只有文字稿和数据，没有视频文件。" if any(row["platform"] == "wechat_channels" for row in filled) else ""))
    if any(row["status"] == "failed" and row["credits"] for row in told):
        advice.append("有扣了费但没放进资料库的，先告诉用户。不会自动再买。用户确实要再买一次时加 --rebuy，先重新报价。")
    out: Dict[str, Any] = {
        "command": "fill", "library": str(library.root), "counts": dict(Counter(row["status"] for row in told)), "charged_credits": credits,
        "charged_usd": paid.usd(credits), "items": told[:SHOWN], "lists": lists, "of_which_ordered_earlier": report.charged(earlier=True),
        "still_open": open_, "nothing_missing": there, "not_possible": refused[:SHOWN],
        **({"error": stopped.code, "message": stopped.message, **stopped.details} if stopped else {}), "next": advice}
    good = bool(filled) or any(found.get("list") for found in lists) or bool(there and not told)
    code = (130 if stopped.code == "interrupted" else 2) if stopped else 0 if good else 1
    return code, {key: value for key, value in out.items() if value or key == "charged_credits"}


def _advice(run: Run) -> Tuple[Optional[str], List[str]]:
    """("now", "later" or None for running the same command again, sentences for the user). Nothing happens by itself."""
    found, again, changed = [], None, False
    waiting = sum(row["status"] == "remaining" and not row.get("reason") for row in run.rows)
    if run.stopped == "disk_low":
        found.append("磁盘剩余不到 1 GB，先停下了。腾出空间，或用 --library 换一个位置。")
    elif waiting:
        again = "now"
        found.append(f"还有 {waiting} 条没轮到，现在用同样的命令再跑一次，会接着存。")
    gaps = run.fillable()
    if gaps and run.stopped != "disk_low":
        again = "now"
        found.append(f"有 {gaps} 条的图片、视频或文字还没下全，现在用同样的命令再跑一次就会补。")
    for platform, count in sorted(run.unsettled().items()):
        name, rest = READERS[platform].NAME, run.library.resting.get(platform)
        if rest and rest.get("changed"):
            changed = True
            found.append(f"{name}的页面可能改版了，还有 {count} 条没存成。先更新这个 Skill，再用同样的命令接着存。不更新就反复重跑没有用。")
        elif not rest:
            again = "now"
            found.append(f"{name}有 {count} 条因为网络或对方服务器没存成，现在再跑一次。")
        elif rest.get("rounds", 0) >= ROUNDS:
            found.append(f"{name}连着几轮都不放行或连不上，还有 {count} 条先放下了，半天以后再跑。急着要就加 --retry。")
        else:
            again = again or "later"
            moment = datetime.fromisoformat(rest["until"].replace("Z", "+00:00")).astimezone()
            found.append(f"{name}这会儿不放行或连不上，还有 {count} 条。{moment:%H:%M} 以后再用同样的命令接着存，在那之前不会去打扰它。")
            if platform == "xiaohongshu" and rest.get("reason") == "not_available":
                found.append("小红书连着几条都打不开，也可能是清单放久了、访问参数过期。重新导出一次收藏夹再存，比干等更快。")
    unclear = sum(row["status"] == "failed" and row.get("reason") not in TRANSIENT | {"share_link_needed", "write_failed", "login_required"} for row in run.rows)
    if unclear and not changed:
        found.append(f"有 {unclear} 条这次没取到，多半是删了或不公开。以后每次运行会再试，满三次就不再试。")
    if any(row.get("reason") == "share_link_needed" for row in run.rows):
        found.append("有小红书链接缺少访问参数，要从小红书重新复制或重新导出收藏夹。")
    lacks = [str(gap) for row in run.rows if row["status"] != "existing" for gap in row.get("missing") or []]
    if any(gap.endswith("video_too_large") for gap in lacks):
        found.append("有视频超过大小上限，确定要存就加大 --max-video 再跑。")
    if any(gap.endswith("out_of_time") for gap in lacks):
        found.append("有视频在限定时间里没处理完。放到后台跑，并加上 --minutes 60。")
    if any("video:missing_dependency" in row.get("missing", []) or any(gap.endswith(":missing_dependency") for gap in row.get("missing", [])
                                                                        if gap.startswith("videos:")) for row in run.rows):
        found.append("这几条的视频要靠 yt-dlp 和 ffmpeg 才能存。Mac 用 brew install yt-dlp ffmpeg，Windows 用 winget install yt-dlp.yt-dlp Gyan.FFmpeg。"
                     "装好后用同样的命令加 --retry。")
    if any("text:preview_only" in row.get("missing", []) for row in run.rows):
        found.append("部分作品只存到公开预览，不能当作全文或完整视频。")
    if channels_film:
        found += channels_film.advice(run)
    found += paid.hints(run.rows)
    if any("source:pullpush_snapshot" in row.get("limits", []) for row in run.rows):
        found.append("Reddit 内容来自 PullPush 历史快照，可能与最新原帖不同。")
    if any("text:unverified" in row.get("missing", []) for row in run.rows):
        found.append("存档中有文字或代码未核实，请按原链接核对。")
    if any(row.get("check_billing") and not any(call["result"] == "unknown" for call in row.get("paid_calls", [])) for row in run.rows):
        found.append("有未完成的云端转写可能已扣费。请先核对任务和账单，重试可能再次提交全部片段。")
    if any(row["status"] == "existing" and not row.get("check_billing") and not run.down and row.get("missing")
           and "text:preview_only" not in row["missing"] for row in run.rows):
        found.append("有以前存的还缺图片、视频或文字稿，已经试过几次。想再试就加 --retry。")
    if any(row.get("earlier_text") for row in run.rows):
        found.append("有作者改过文字。你当初存的那一版留在同一个文件夹里，搜索时也会找到，文件名见 items 里的 earlier_text。")
    if run.down and run.down.details.get("install"):
        found.append("转文字要先装好 yichen-asr 或它的依赖，安装命令见 items 里的 install。装好以后用同样的命令，会接着转。")
    elif run.down:
        found.append("转文字的引擎还没有配好，先看 yichen-asr 的说明。本机免费的是 --transcribe whisper。")
    if any(row.get("paid_engine_used") for row in run.rows):
        found.append(f"这次调用了{companions.PAID[run.wish.engine]}，可能产生费用。请以服务商账单为准，结果不明时先核对再重试。")
    return again, found


def status(args: argparse.Namespace) -> Dict[str, Any]:
    script = companions.find_asr()
    tools = {"yichen-asr": "installed" if script else companions.ASR_INSTALL,
             "fieldtheory": "installed" if shutil.which("ft") else companions.FT_INSTALL}
    tools.update({name: "installed" if shutil.which(name) else "missing" for name in ("yt-dlp", "ffmpeg", "ffprobe", *{
        reader.PROGRAM for reader in VISIBLE.values() if reader})})
    tools["socialbatchapi"] = "key found" if os.environ.get(paid.KEY) else f"optional, for paid gaps. The key goes into {paid.KEY}"
    capabilities = {"supported_platforms": list(READERS), "transcribe_choices": list(companions.ENGINES),
                    **{f"{platform}_browser": _browser_default(platform) for platform, reader in VISIBLE.items() if reader},
                    **({"channels_resolver": "off", "channels_choices": list(channels_film.CHOICES + channels_film.LOOKUPS)} if channels_film else {})}
    try:
        library = _library(args)
    except SaveError as exc:
        if exc.code != "no_archive":
            raise
        return {**capabilities, "command": "status", "library": exc.details["library"], "exists": False, "companions": tools}
    try:
        orders: Dict[str, Any] = {"open_orders": paid.still_open(library)}
    except SaveError as exc:
        orders = {"open_orders": exc.message}
    rows = library.rows()
    size = sum(path.stat().st_size for path in (library.root / "items").rglob("*") if path.is_file())
    return {**capabilities, "command": "status", "library": str(library.root), "exists": True, "works": len(rows), "megabytes": size // 1024 ** 2,
            "free_megabytes": shutil.disk_usage(library.root).free // 1024 ** 2,
            "platforms": dict(Counter(row["platform"] for row in rows)),
            "collections": dict(Counter(name for row in rows for name in row["collections"])),
            "with_video": sum(row["videos"] > 0 for row in rows), "with_transcript": sum(row["transcript"] for row in rows),
            "incomplete": [{"path": row["path"], "missing": row["missing"]} for row in rows if row["missing"]][:SHOWN],
            "unavailable": len(library.unavailable), "resting": {name: rest["until"] for name, rest in library.resting.items() if rest.get("until", "") > now()},
            **({key: value for key, value in orders.items() if value}), "companions": tools}


def search(args: argparse.Namespace) -> Dict[str, Any]:
    for day in (args.since, args.until):
        if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise SaveError("invalid_option", "日期要写成 2026-01-31 这样。")
    library = _library(args)
    found = look(library, args.words, args.platform, args.collection, args.since, args.until, max(1, args.limit))
    return {"command": "search", "library": str(library.root), "words": args.words, **found}


def _trouble(exc: OSError) -> str:
    if exc.errno == errno.ENOSPC:
        return "磁盘满了，腾出空间再跑一次。"
    if exc.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
        return "这个位置写不进去。可能是没有权限、磁盘只读，或者资料库里的文件正被别的程序打开。"
    return f"文件读写失败（{exc.strerror or type(exc).__name__}）。"


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to other encodings
    args, said = parser().parse_args(argv), []

    def say(out: Dict[str, Any]) -> None:
        print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
        said.append(True)

    try:
        if args.command == "fill":
            return fill(args, say)
        code, out = save(args) if args.command == "save" else (0, {"quote": quote, "status": status, "search": search}[args.command](args))
    except SaveError as exc:
        code, out = 2, {"command": args.command, "error": exc.code, "message": exc.message, **exc.details}
    except OSError as exc:
        code, out = 2, {"command": args.command, "error": "write_failed", "message": _trouble(exc) + "已经存好的都在。"}
    except KeyboardInterrupt:
        code, out = 130, {"command": args.command, "error": "interrupted", "message": STOPPED if args.command == "fill" else "已停下。存好的都在，再跑一次会接着来。"}
    if not said:
        say(out)
    return code
