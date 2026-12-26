"""What the free ways do not give, bought from SocialBatchAPI with the user's own account.

Always in two steps: a free quote, then an order with a limit the user agreed to. The service itself keeps an order below
that limit. An order is written down before it leaves. When its answer gets lost it is looked up under its name. An order
from an earlier run that never arrived is sealed and not sent again, since the user may have stopped it on purpose.

An order goes through these states, and its file always names the last one that is certain:
sent, accepted, delivered (the answers are on disk), done (the user was told what it cost). Or refused, or void.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.parse
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List, NamedTuple, Optional, Tuple

from . import __version__, article
from .files import SaveError, document, own_file, read_json, replace_json, safe_name
from .library import Library, current_videos, local_day
from .net import Session, recorded, retry
from .posts import Post, Work, clean, counts, dig, prose, rows
from .readers import READERS, identify
from .save import SOURCE_PAID, Wish, _paragraphs, add_words, beside, now, store

HOST, KEY = "socialbatchapi.com", "SOCIALBATCH_API_KEY"
SITE = "https://" + HOST
SIGN_UP = SITE + "/zh/docs/authentication?utm_source=content_archive&utm_medium=skill"  # how to get a key. The console itself records no source
TOP_UP = SITE + "/zh/console/billing#topup"
THEIRS = {"wechat": "wechat_mp"}  # their name of a platform where it differs from ours
OURS = {name: platform for platform, name in THEIRS.items()}
SPOKEN = frozenset({"wechat_channels", "douyin", "kuaishou", "bilibili", "youtube", "tiktok"})  # what is said matters more than the caption
PER_ORDER = 100
PER_PAGE = 20  # long transcripts add up, and an answer may not be larger than a page
MOST_POSTS = 200
RECENT = timedelta(hours=24)  # a list bought this recently is not bought again
CREDITS = 10000  # for one US dollar
# Free reading ended here although the work may well be public.
CLOSED = frozenset({"blocked_or_verification", "login_required", "not_available", "rate_limited", "share_link_needed"})


# A list of such an account leads to pages the free way does not open. The user hears that before paying for the list.
LOCKED = {
    "xiaohongshu": "小红书清单里的链接缺少访问参数，免费打不开。",
    "zhihu": "知乎的回答和专栏多数要登录，免费打不开。",
    "wechat_channels": "视频号的链接免费只能存到卡片。",
}


class Order(NamedTuple):
    action: str  # "post" or "profile"
    body: Dict[str, Any]  # as it will be sent, still without the limit
    works: Dict[str, Work]  # link in the body -> work
    usual: int  # credits when nobody speaks for longer than a minute
    most: int  # credits this order can never exceed
    minutes: Optional[int]  # of speech in each video that the limit covers
    platform: Optional[str] = None  # of the account whose list this is


def usd(credits: int) -> float:
    return round(credits / CREDITS, 4)


class Api:
    """The few calls this program needs. The key goes to this host only, and never into a file, a message or an error."""

    def __init__(self, key: str = "") -> None:
        self.key, self.line = key, Session((HOST,))

    def ask(self, path: str, body: Optional[Dict[str, Any]] = None, name: Optional[str] = None, timeout: float = 40.0) -> Tuple[int, Dict[str, Any]]:
        head = {"Accept": "application/json", "User-Agent": f"yichen-content-archive/{__version__}"}
        if self.key:
            head["Authorization"] = "Bearer " + self.key
        if name:
            head["Idempotency-Key"] = name
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        if data is not None:
            head["Content-Type"] = "application/json"
        page = self.line.get(SITE + path, head, data, timeout, follow=False)
        reply = page.json()
        return page.status, reply if isinstance(reply, dict) else {}

    def read(self, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """A call that changes nothing, so a dropped connection may be tried once more."""
        status, reply = retry(lambda: self.ask(path, body))
        if status != 200:
            raise refusal(status, reply)
        return reply

    def close(self) -> None:
        self.line.close()


def my_key() -> str:
    key = os.environ.get(KEY, "").strip()
    if not re.fullmatch(r"[\x21-\x7e]{12,400}", key):
        raise SaveError("missing_credential", f"付费补全要用你自己的 SocialBatchAPI 密钥，放在环境变量 {KEY} 里，不要贴进对话。没有下单。", sign_up=SIGN_UP)
    return key


def _account(key: str) -> str:
    """A short sign of the key an order was made with. An order can only be looked up with the same one."""
    return hashlib.sha256(b"content-archive:" + key.encode()).hexdigest()[:12]


def _error(reply: Dict[str, Any]) -> Dict[str, Any]:
    for found in (reply.get("error"), dig(reply, "detail", "error"), reply.get("detail")):
        if isinstance(found, dict):
            return found
    return {}


def refusal(status: int, reply: Dict[str, Any]) -> SaveError:
    """Why the service said no. Whatever it answers with 4xx has cost nothing."""
    error = _error(reply)
    code = str(error.get("code") or "")
    if status == 401:
        return SaveError("missing_credential", f"SocialBatchAPI 不认这把密钥，请检查环境变量 {KEY}。没有扣费。")
    if status == 402 or code == "insufficient_balance":
        numbers = {name: error[name] for name in ("required_credits", "available_credits", "shortfall_credits") if isinstance(error.get(name), int)}
        return SaveError("balance_low", "SocialBatchAPI 积分不够，没有下单，也没有扣费。", top_up=TOP_UP, **numbers)
    if code == "quote_changed":
        return SaveError("price_changed", "价格刚刚变了，没有下单。重新报价，再请用户确认。")
    if code in {"key_spend_limit", "platform_not_allowed", "account_suspended"}:
        return SaveError("not_permitted", "这把密钥的额度或权限不允许这一单，没有扣费。请到控制台查看。")
    if status == 429:
        return SaveError("rate_limited", "SocialBatchAPI 请求太密或排队已满，没有扣费，过几分钟再来。")
    if status >= 500:
        return SaveError("server_error", "SocialBatchAPI 这会儿出错了，稍后再来。")
    return SaveError("http_error", f"SocialBatchAPI 没有接受这个请求（{re.sub(r'[^a-z_]', '', code)[:40] or status}），没有扣费。")


# ---- What to buy, and what it costs ----------------------------------------------------------------------------------

def lacks(facts: Optional[Dict[str, Any]], words: bool) -> bool:
    """Whether buying would add something. What was bought once is never bought again by itself, unless nothing is left of it."""
    if facts is None:
        return True
    if (facts.get("paid") or {}).get("words" if words else "text"):
        return not words and bool(facts.get("lost_text"))
    if words:
        return not facts.get("transcript") or bool(facts["transcript"].get("partial"))
    return bool(facts.get("text_gap") or facts.get("lost_text"))


def _number(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise SaveError("unexpected_response", "SocialBatchAPI 的报价看不懂，没有下单。")
    return value


def _quote(api: Api, body: Dict[str, Any], action: str) -> Dict[str, Any]:
    found = api.read("/v1/quote", {"action": action, **body})
    if found.get("action") != action or not rows(found.get("items")):
        raise SaveError("unexpected_response", "SocialBatchAPI 的报价看不懂，没有下单。")
    return found


def _leads_elsewhere(work: Work, canonical: Any) -> bool:
    """Whether the service would read another work, such as the first part of a video instead of the second."""
    found = _named(canonical)
    unsure = bool(found and found.id and found.key != work.key and work.platform not in NUMBERED)  # refusing costs nothing yet
    return unsure or _differ(work, found)


def plan_posts(api: Api, works: List[Tuple[Work, bool]], minutes: int) -> Tuple[List[Order], List[Dict[str, Any]]]:
    """(orders, links the service does not take). One order for each platform, since the limit for a video depends on it."""
    orders: List[Order] = []
    refused: List[Dict[str, Any]] = []
    groups: Dict[Tuple[str, bool], List[Work]] = defaultdict(list)
    for work, words in works:
        groups[work.platform, words].append(work)
    listed = api.read("/v1/pricing") if groups else {}
    prices = {row.get("platform"): row for row in rows(listed.get("platforms"))}
    for (platform, words), group in groups.items():
        for start in range(0, len(group), PER_ORDER):
            part = {work.url: work for work in group[start:start + PER_ORDER]}
            body: Dict[str, Any] = {"urls": list(part), "include_transcript": words}
            short = 0
            if words:  # the estimate of the service supposes captions. Where there are none, listening is paid by the minute
                price = prices.get(THEIRS.get(platform, platform)) or {}
                post, media, captions = (_number(price.get(name)) for name in ("post_credits", "stt_media_credits", "transcript_addon_credits"))
                minute = _number(listed.get("stt_per_minute_credits"))
                short = post + max(captions, media + minute)
                body["transcript_budget_credits"] = post + max(captions, media + minutes * minute)
            quote = _quote(api, body, "post")
            wrong = {}
            for row in rows(quote["items"]):
                work = part.get(str(row.get("input")))
                if work and row.get("valid") is not True:
                    wrong[work.url] = "SocialBatchAPI 也不支持这种链接。"
                elif work and _leads_elsewhere(work, row.get("canonical")):
                    wrong[work.url] = "SocialBatchAPI 会取到另一条内容，没有列入。"
            refused += [{"platform": platform, "source": recorded(url), "reason": "unsupported", "message": why} for url, why in wrong.items()]
            if wrong:  # quote again without them, so that the sum fits what is ordered
                part = {url: work for url, work in part.items() if url not in wrong}
                if not part:
                    continue
                body["urls"] = list(part)
                quote = _quote(api, body, "post")
            most = _number(quote.get("max_total_credits_paid_tier") if words else quote.get("reserved_total_credits"))
            usual = max(_number(quote.get("estimated_total_credits")), short * len(part))
            if words and dig(quote, "transcript_pricing", "transcript_budget_credits") != body["transcript_budget_credits"]:
                raise SaveError("unexpected_response", "SocialBatchAPI 没有确认每条的上限，没有下单。")
            orders.append(Order("post", body, part, min(usual, most), most, minutes if words else None))
    return orders, refused


def account_target(link: str) -> Tuple[str, Optional[str]]:
    """(the account as the service wants to have it, its name if known). For WeChat, any article of the account names it."""
    try:
        work = identify(link)
    except SaveError:
        return link, None
    if work.platform != "wechat":
        raise SaveError("invalid_option", "--account 要给账号主页的链接。公众号给它的任意一篇文章就行。")
    page = retry(lambda: Session(READERS["wechat"].HOSTS).get(work.url, dict(article.HEADERS)))
    found = re.search(r"""\buser_name["']?\s*[:=]\s*(?:"" \|\| )?["'](gh_[A-Za-z0-9_-]{3,64})["']""", page.text()) if page.status == 200 else None
    if not found:
        raise SaveError("not_available", "这篇文章的页面里没有读到公众号编号。换这个号的另一篇文章试试。")
    return "wechat_mp:" + found[1], clean(article.extract_page(page.text()).account_name)


def plan_account(api: Api, target: str, posts: int) -> Order:
    body: Dict[str, Any] = {"targets": [target], "include_posts": True, "limit": posts}
    if target.startswith("wechat_mp:gh_"):
        body["history_only"] = True  # titles and links. The articles themselves are free to save
    quote = _quote(api, body, "profile")
    row = rows(quote["items"])[0]
    if row.get("valid") is not True:
        raise SaveError("wrong_link_type", "SocialBatchAPI 不认这个账号链接。请打开账号主页再复制链接。")
    most = _number(quote.get("reserved_total_credits"))
    return Order("profile", {**body, "limit": min(posts, _number(row.get("effective_limit")) or posts)}, {}, min(_number(quote.get("estimated_total_credits")), most), most, None,
                 OURS.get(str(row.get("platform")), row.get("platform")))


# ---- Orders ----------------------------------------------------------------------------------------------------------

OPEN = frozenset({"sent", "accepted", "delivered"})
STATES = OPEN | {"done", "refused", "void"}
UNKNOWN = "有一单发出去了，但没有收到回执。用同样的命令再跑一次，会先按单号去查，不会重复下单。"


def _file(library: Library, entry: Dict[str, Any]) -> Path:
    return library.root / "orders" / f"{entry['made'][:10]}-{entry['name'][4:16]}.json"


def _answers(library: Library, entry: Dict[str, Any]) -> Path:
    return _file(library, entry).with_suffix(".results.json")


def _note(library: Library, entry: Dict[str, Any], **changes: Any) -> Dict[str, Any]:
    """Write an order down so that it survives a crash and a power cut."""
    entry.update(changes)
    path = _file(library, entry)
    partial = path.with_name(path.name + ".tmp")
    with partial.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)
    return entry


def _is_order(entry: Any) -> bool:
    return (isinstance(entry, dict) and entry.get("schema") == "content-archive/order/1" and entry.get("state") in STATES
            and bool(re.fullmatch(r"yca-[0-9a-f]{32}", str(entry.get("name")))) and entry.get("action") in ("post", "profile")
            and bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", str(entry.get("made"))))
            and isinstance(entry.get("body"), dict) and isinstance(entry.get("works"), dict)
            and (entry["state"] not in ("accepted", "delivered") or bool(_batch(entry.get("batch"))))
            and (entry["state"] != "delivered" or type(entry.get("charged")) is int))


def entries(library: Library) -> List[Dict[str, Any]]:
    """Every order of this library. One that cannot be read may still be open, so nothing new is ordered before it is cleared up."""
    found = []
    away = next((path for part in ("orders", "items") for path in (library.root / part).rglob(".*.json.icloud")), None)
    if away:  # what was bought cannot be seen from here
        raise SaveError("icloud_only", f"资料库里的 {away.name[1:-7]} 只在 iCloud 云端，看不出买过什么。先把整个资料库下载到本机再跑。这次没有下单。")
    for path in sorted((library.root / "orders").glob("*.json")):
        if path.name.endswith(".results.json"):
            continue
        entry = read_json(path)
        if re.fullmatch(r"\d{4}-\d\d-\d\d-[0-9a-f]{12}\.json", path.name):
            if not _is_order(entry) or _file(library, entry) != path:
                raise SaveError("order_unknown", f"orders 文件夹里的 {path.name} 读不懂，可能是没完成的单。先到 SocialBatchAPI 控制台核对，再把这个文件移走。这次没有下单。")
            found.append(entry)
        elif _is_order(entry) and not _file(library, entry).exists():  # a copy beside its original does no harm
            raise SaveError("order_unknown", f"orders 文件夹里的 {path.name} 改过名，认不出是哪一单。改回 {_file(library, entry).name} 再跑。这次没有下单。")
    return found


def still_open(library: Library, told: Iterable[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """What may be charged, or was charged and will be reported by the next run."""
    names = {entry["name"] for entry in told}
    return [{"links": len(entry["works"]) or 1, "at_most_credits": entry["body"].get("max_credits"), "made": entry["made"],
             **({"charged_credits": entry["charged"]} if entry["state"] == "delivered" else {})}
            for entry in entries(library) if entry["state"] in OPEN and entry["name"] not in names]


def close(library: Library, told: Iterable[Dict[str, Any]]) -> None:
    """The report with these orders is on the screen. Until then the next run would have told them again."""
    for entry in told:
        _note(library, entry, state="done")


def _age(entry: Dict[str, Any]) -> timedelta:
    try:
        return datetime.now(timezone.utc) - datetime.fromisoformat(str(entry.get("made")).replace("Z", "+00:00"))
    except ValueError:
        return timedelta.max  # not a recent one


def _batch(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and re.fullmatch(r"bat_[A-Za-z0-9_-]{4,80}", value) else None


def address(target: Any) -> str:
    """A link without its share token, also when it was pasted without https://. Another name of an account stays as it is."""
    text = str(target)
    return recorded(text) if re.match(r"https?://", text, re.I) else recorded("https://" + text)[8:] if "/" in text else text


def _settled(entry: Dict[str, Any]) -> Dict[str, Any]:
    """An order that will not be sent again, without the share tokens of its links."""
    body = {**entry["body"], **{name: [address(link) for link in entry["body"][name]] for name in ("urls", "targets") if name in entry["body"]}}
    return {"body": body, "works": {address(link): key for link, key in entry["works"].items()}}


def _tokenless(value: Any, whole: Tuple[str, ...]) -> Any:
    """An answer whose addresses carry no share token and no signature. The fields named in whole stay as they are."""
    if isinstance(value, dict):
        return {name: part if name in whole else _tokenless(part, whole) for name, part in value.items()}
    if isinstance(value, list):
        return [_tokenless(part, whole) for part in value]
    return recorded(value) if isinstance(value, str) and re.fullmatch(r"https?://\S+", value) else value


def ready(api: Api) -> None:
    """Only a service that keeps the limit and can look up an order by its name gets one."""
    safety = api.read("/v1/status").get("order_safety")
    if not (isinstance(safety, dict) and safety.get("version") == 1 and all(safety.get(name) is True for name in ("lookup", "durable", "close_unsubmitted"))):
        raise SaveError("not_available", "SocialBatchAPI 现在不能保证封顶和查单，没有下单。请更新这个 Skill 再试。")


def place(api: Api, library: Library, order: Order, label: Optional[str] = None) -> Dict[str, Any]:
    """Write an order down, then send it."""
    (library.root / "orders").mkdir(exist_ok=True)
    entry = _note(library, {
        "schema": "content-archive/order/1", "name": "yca-" + uuid.uuid4().hex, "account": _account(api.key), "action": order.action,
        "body": {**order.body, "wait": False, "format": "json", "order_safety": 1, "max_credits": order.most},
        "works": {link: work.key for link, work in order.works.items()}, "words": order.minutes is not None, "platform": order.platform,
        "label": label, "made": now(), "state": "sent"})
    return _send(api, library, entry)


def _send(api: Api, library: Library, entry: Dict[str, Any], last: bool = False) -> Dict[str, Any]:
    try:
        status, reply = api.ask("/v1/posts" if entry["action"] == "post" else "/v1/profiles", entry["body"], entry["name"], 60)
    except SaveError:
        return find(api, library, entry, last)  # it may have arrived all the same
    batch = _batch(dig(reply, "batch", "id") or reply.get("batch_id"))
    if status in (200, 202) and batch:
        return _note(library, entry, state="accepted", batch=batch, **_settled(entry))
    # Only the first answer to an order can prove that there is none. The first one may still be under way when the second is refused.
    if 400 <= status < 500 and status != 408 and _error(reply).get("code") != "idempotency_key_reused" and not last:
        problem = refusal(status, reply)
        _note(library, entry, state="refused", reason=problem.code, charged=0, **_settled(entry))
        raise problem
    return find(api, library, entry, last)


def find(api: Api, library: Library, entry: Dict[str, Any], last: bool = False) -> Dict[str, Any]:
    """An order of this run without an answer. The service knows it by its name, or has never seen it and gets it once more."""
    try:
        status, reply = retry(lambda: api.ask("/v1/batches/by-idempotency", name=entry["name"]))
    except SaveError:
        raise SaveError("order_unknown", UNKNOWN) from None
    batch = _batch(reply.get("batch_id"))
    if status == 200 and batch:
        return _note(library, entry, state="accepted", batch=batch, **_settled(entry))
    if status == 404 and _error(reply).get("code") == "idempotency_not_found" and not last:
        return _send(api, library, entry, last=True)
    raise SaveError("order_unknown", UNKNOWN)


def arrived(api: Api, library: Library, entry: Dict[str, Any]) -> bool:
    """Whether an order that an earlier run left without an answer exists. If not, its name is sealed in the same step, so that
    it cannot arrive late. It is not sent again: that run may have been stopped on purpose, and this one has a limit of its own."""
    text = json.dumps({"entry": "rest", "action": entry["action"], "body": entry["body"]}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    try:
        status, reply = retry(lambda: api.ask("/v1/batches/close-unsubmitted", {"request_hash": hashlib.sha256(text.encode()).hexdigest()}, entry["name"]))
    except SaveError:
        raise SaveError("order_unknown", UNKNOWN) from None
    batch = _batch(reply.get("batch_id"))
    if status == 200 and reply.get("closed") is False and batch:
        _note(library, entry, state="accepted", batch=batch, **_settled(entry))
        return True
    if status == 200 and reply.get("closed") is True and not batch:
        _note(library, entry, state="void", charged=0, **_settled(entry))
        return False
    if status == 401:
        raise SaveError("missing_credential", f"SocialBatchAPI 不认这把密钥，请检查环境变量 {KEY}。上次有一单还没核对，有没有扣费要等查到才知道。")
    raise SaveError("order_unknown", UNKNOWN)


def _not_fetched(library: Library, entry: Dict[str, Any], exc: SaveError) -> SaveError:
    """The order stands and will be charged, only its answers did not come through."""
    why = {"missing_credential": f"密钥没有被接受，请检查环境变量 {KEY}", "rate_limited": "请求太密", "not_permitted": "这把密钥的权限不够",
           "unexpected_response": "返回的内容看不懂"}.get(exc.code, "网络或服务出了问题")
    return SaveError("order_running", f"这一单已经下了，会在 {entry['body'].get('max_credits')} 积分以内扣费，只是这次没取到结果（{why}）。"
                     f"过几分钟用同样的命令再跑，会接着取，不会重复下单。一直取不到时，到控制台核对，再把 orders 文件夹里的 {_file(library, entry).name} 移走。")


def collect(api: Api, library: Library, entry: Dict[str, Any], deadline: float) -> List[Dict[str, Any]]:
    """Wait for an accepted order. The raw answers are written down before anything is done with them: they were paid for."""
    def page(offset: int, size: int = PER_PAGE) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        try:
            reply = api.read(f"/v1/batches/{entry['batch']}?format=json&limit={size}&offset={offset}")
        except SaveError as exc:
            if exc.code == "unexpected_response" and size > 1:  # maybe only too much at once
                return page(offset, max(1, size // 5))
            raise _not_fetched(library, entry, exc) from None
        head = reply.get("batch")
        if not isinstance(head, dict) or head.get("id") != entry["batch"]:
            raise _not_fetched(library, entry, SaveError("unexpected_response", ""))
        return head, rows(reply.get("items"))

    pause = 2.0
    while True:
        batch, done = page(0)
        if not (batch.get("queued") or batch.get("processing") or batch.get("status") in {"queued", "processing"}):
            seen = {job.get("id") for job in done}
            while len(done) < (batch.get("total") or 0):
                more = [job for job in page(len(done))[1] if job.get("id") not in seen]
                if not more:
                    raise _not_fetched(library, entry, SaveError("unexpected_response", ""))
                seen.update(job.get("id") for job in more)
                done += more
            if all(job.get("status") in ("completed", "failed") for job in done) or _age(entry) > RECENT:  # a state nobody knows is not waited for for ever
                break
        if time.monotonic() + pause >= deadline:
            raise SaveError("order_running", "这一单还在处理。过几分钟用同样的命令再跑，会接着取结果，不会重复下单。")
        time.sleep(pause)
        pause = min(10.0, pause * 1.5)
    # The links of a list are there to be opened, so they stay whole.
    done = [{**_tokenless(job, ("text", "title") if entry["action"] == "post" else ("text", "title", "url")), "target": address(job.get("target"))} for job in done]
    charged = batch.get("charged_credits")
    replace_json(_answers(library, entry), {"batch": entry["batch"], "items": done})
    _note(library, entry, state="delivered", charged=charged if type(charged) is int else sum(_credits(job) for job in done))
    return done


def _credits(job: Dict[str, Any]) -> int:
    return job["charged_credits"] if type(job.get("charged_credits")) is int else 0


# ---- Into the library ------------------------------------------------------------------------------------------------

def _moment(value: Any) -> Optional[str]:
    text = clean(value) or ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    try:
        found = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (found if found.tzinfo else found.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _part(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _post(work: Work, result: Dict[str, Any]) -> Post:
    stats, author = _part(result.get("stats")), result.get("author")
    author = author if isinstance(author, dict) else {"name": author}
    title, text = clean(result.get("title")), result.get("text") or result.get("title")
    if title and (clean(text) or "").startswith(title.rstrip("…. ")):  # the first line of the text is not a title of its own
        title = None
    seconds, tags = result.get("duration_sec"), result.get("hashtags")
    notes = ["source:" + SOURCE_PAID]
    if result.get("text_truncated") is True:
        notes.append("text:only_the_beginning")
    notes.append("video:unavailable" if work.platform in SPOKEN else "images:not_included")  # words and numbers, never a file
    return Post(
        id=work.id, url=work.url, kind="video" if work.platform in SPOKEN else "article", title=title, body=prose(text) or "",
        author=clean(author.get("name")), handle=clean(author.get("handle")), published_at=_moment(result.get("published_at")),
        duration=int(seconds) if isinstance(seconds, (int, float)) and 0 < seconds < 10 ** 6 else None,
        metrics=counts(likes=stats.get("likes"), comments=stats.get("comments"), shares=stats.get("shares"), bookmarks=stats.get("collects"),
                       views=stats.get("views")),
        tags=[tag for tag in tags if clean(tag)] if isinstance(tags, list) else [], notes=notes)


def keep(library: Library, work: Work, result: Dict[str, Any], words: bool) -> Tuple[str, Dict[str, Any]]:
    """Add one bought result to the work it belongs to, or create that work. Files and notes that are there stay, and so
    does every text the bought one does not contain. Doing it twice changes nothing."""
    alias = _named(result.get("url"))  # an article has a short and a long name, a video an av and a BV number
    twice = alias and alias.id and alias.platform == work.platform and work.platform in ("wechat", "bilibili") and not _differ(work, alias)
    names = list(dict.fromkeys([work.key, *([alias.key] if alias and twice else [])]))
    folder = library.find(*names)
    facts = library.items[folder] if folder else None
    remarks: Dict[str, Any] = {}
    said = prose(clean(dig(result, "transcript", "text"))) if words else None
    if folder is None or facts is None or facts.get("text_gap") or facts.get("lost_text"):
        post = _post(work, result)
        if facts is None and not post.body and not said:
            raise SaveError("not_available", "SocialBatchAPI 没有给出这条的文字。")
        new, known = set(_paragraphs(post.title, post.body)), set((facts or {}).get("paragraphs") or [])
        if facts and folder:
            for kind in ("images", "videos"):  # files that are there already stay in their place
                setattr(post, kind, [row["source"] for row in facts[kind] if not row.get("gone")])
            for name in ("author", "handle", "published_at", "duration", "tags"):  # what the answer does not say stays as it was
                setattr(post, name, getattr(post, name) or facts.get("author_handle" if name == "handle" else name) or getattr(post, name))
            post.metrics = {**(facts.get("metrics") or {}), **(post.metrics or {})}
            if new - known:
                name = beside(library.root / folder, facts, document([("source", recorded(post.url))], post.title, post.body))
                remarks.update({"bought_text": name} if name else {})
        if not facts or facts.get("lost_text") or not new < known:  # less than what is there would be no gain
            folder, stored = store(library, Session(()), work.platform, post, [work.key], folder, Wish(media="none"), float("inf"))
            remarks.update(stored)
    if said and (library.items[folder].get("paid") or {}).get("words") != "yes":
        language = dig(result, "transcript", "language")
        remarks.update(add_words(library, folder, said, {
            "source": SOURCE_PAID, "language": language if isinstance(language, str) else None, "videos": len(current_videos(library.items[folder]))}))
    facts = library.items[folder]  # it answers to every name from now on, so that no other link to it is paid for again
    library.write(folder, {**facts, "keys": list(dict.fromkeys([*facts["keys"], *(name for name in names if library.find(name) in (None, folder))])),
                           "paid": {**(facts.get("paid") or {}), "text": True, **({"words": "yes" if said else "none"} if words else {})}})
    return folder, remarks


# Platforms where a work has one number, whatever its link looks like.
NUMBERED = frozenset({"douyin", "xiaohongshu", "x", "weibo", "bilibili", "tiktok", "instagram", "threads", "youtube", "reddit", "zhihu", "wechat"})


def _named(link: Any) -> Optional[Work]:
    try:
        return identify(link) if isinstance(link, str) else None
    except SaveError:
        return None


def _differ(one: Optional[Work], other: Optional[Work]) -> bool:
    """Whether two links certainly lead to different works."""
    if not (one and other and one.id and other.id and one.key != other.key and one.platform in NUMBERED and other.platform in NUMBERED):
        return False
    if one.platform == other.platform == "wechat":  # an article has a short name as well that says nothing about the long one
        return all(re.search(r"_\d+_\d+$", work.id) for work in (one, other))
    if one.platform == other.platform == "bilibili" and one.id[:2] != other.id[:2]:  # av170001 and its BV number, but not another part of it
        return one.id.partition("-p")[2] != other.id.partition("-p")[2]
    return True


def _whose(entry: Dict[str, Any], job: Dict[str, Any]) -> Optional[Work]:
    """The work a delivered job belongs to, by its links. A transcript under the wrong video is worse than none."""
    known: Dict[str, str] = entry["works"]
    asked, answered = _named(job.get("target")), _named(dig(job, "result", "url"))
    if _differ(asked, answered):
        return None
    for link, work in ((job.get("target"), asked), (dig(job, "result", "url"), answered)):
        for ours, key in known.items():
            if link == ours or (work and work.key == key):
                return _named(ours)
    if len(known) == 1:  # one link and one answer. Only WeChat gives an article two names that do not resemble each other
        work = _named(next(iter(known)))
        if work and job.get("platform") == THEIRS.get(work.platform, work.platform) and not _differ(work, asked) and not _differ(work, answered) and (
                work.platform == "wechat" or not (asked or answered)):
            return work
    return None


GONE = "已经扣过费，但结果过了保留期（试用账户 1 天，付费账户 3 天），取不回来了。用户确实要再买一次时加 --rebuy，先重新报价。"
KEPT = "已经扣过费，原始结果留在 orders 文件夹里。"
FAILED = {
    "not_found": "这条已删除、不公开，或链接不对。没有扣积分。",
    "transcript_unavailable": "这条没有字幕，也没听到人说话。没有扣积分。",
    "transcript_budget_too_low": "视频比同意的分钟数长，没有做，也没有扣积分。想要就加大 --max-minutes 重新报价。",
    "transcript_duration_limit": "视频超过这个账户每条能转写的时长，没有扣积分。加大 --max-minutes 重新报价，试用账户每条最多 15 分钟。",
    "upstream_failed": "平台这会儿取不到，没有扣积分。稍后再试。",
    "insufficient_balance": "积分不够，这条没有做，也没有扣。",
}


def _failure(job: Dict[str, Any], otherwise: str) -> Dict[str, Any]:
    """A job without a result, in words. That it cost nothing is said only where that is so."""
    code = re.sub(r"[^a-z_]", "", str(job.get("error_code") or "not_available"))[:40]
    return {"reason": code, "message": f"{otherwise}。扣了 {_credits(job)} 积分，请到控制台核对。" if _credits(job) else FAILED.get(code, otherwise + "，没有扣积分。")}


def _shelve(library: Library, entry: Dict[str, Any], job: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """(what to tell about one job, the work it belongs to). An odd answer must cost neither the others nor later orders."""
    work = _whose(entry, job)
    row: Dict[str, Any] = {"platform": work.platform if work else None, "source": recorded(work.url if work else clean(job.get("target")) or ""),
                           "credits": _credits(job)}
    result = job.get("result")
    if job.get("status") not in ("completed", "failed"):
        row.update(status="failed", reason="unexpected_response", message="这条停在一个看不懂的状态。有没有扣费请到控制台核对。")
    elif job["status"] == "failed":
        row.update(status="failed", **_failure(job, "这条没有取到"))
    elif not isinstance(result, dict):
        row.update(status="failed", reason="result_gone", message="这条" + GONE)
    elif work is None:
        row.update(status="failed", reason="target_mismatch", message="取回的内容对不上是哪一条，没有放进资料库。" + KEPT)
    else:
        try:
            folder, remarks = keep(library, work, result, bool(entry.get("words")))
        except SaveError as exc:
            row.update(status="failed", reason=exc.code, message=exc.message + KEPT)
        except OSError:
            row.update(status="failed", reason="write_failed", message="写不进磁盘，请检查空间和权限。" + KEPT + "下次运行会再放一次，不再扣费。")
        except Exception as exc:
            row.update(status="failed", reason="unexpected_response", message=f"这条放不进资料库（{type(exc).__name__}）。" + KEPT)
        else:
            facts = library.items[folder]
            row.update(status="filled", title=facts.get("title"), path=folder, transcript=bool(facts.get("transcript")),
                       **({"missing": facts["missing"]} if facts["missing"] else {}), **remarks)
    return row, work.key if work else None


def shelve(library: Library, entry: Dict[str, Any], jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Put the results of a delivered order into the library, and remember what was paid for and is not there."""
    done = [(job, *_shelve(library, entry, job)) for job in jobs]
    told = [row for _, row, _ in done]
    clear = entry["charged"] == sum(row["credits"] for row in told)  # the sum of the order is what counts
    owed = set(entry["works"].values())
    for job, row, key in done:
        if row["status"] == "filled" or (clear and not row["credits"] and job.get("status") == "failed"):
            owed.discard(str(key))
        elif not clear and not row["credits"]:
            row["message"] = f"这条没有放进资料库。这一单共扣 {entry['charged']} 积分，和逐条明细对不上，这条有没有扣请到控制台核对。"
    _note(library, entry, unshelved=sorted(owed) if not clear or any(row["status"] == "failed" and (row["credits"] or job.get("status") != "failed") for job, row, _ in done) else [])
    return told


def _shelve_later(library: Library, entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Another try for bought results that did not fit into the library when they came, for example on a full disk."""
    kept, told = read_json(_answers(library, entry)), []
    places = {key: library.find(key) for key in entry["unshelved"]}
    left = {key for key, folder in places.items() if folder is None or lacks(library.items[folder], bool(entry.get("words")))}  # others came another way
    for job in rows(kept.get("items")) if left and isinstance(kept, dict) else []:
        work = _whose(entry, job) if isinstance(job.get("result"), dict) and job.get("status") == "completed" else None
        if work is None or work.key not in left:
            continue
        row, _ = _shelve(library, entry, job)
        if row["status"] == "filled":
            left.discard(work.key)
            told.append({**row, "credits": 0})
    if left != set(entry["unshelved"]):
        _note(library, entry, unshelved=sorted(left))
    return told


def unshelved(orders: Iterable[Dict[str, Any]]) -> FrozenSet[str]:
    """Works that were paid for and are not in the library. They are bought again only when the user says so."""
    return frozenset(key for entry in orders for key in entry.get("unshelved") or [])


def _raw(library: Library, keys: Iterable[str]) -> Iterator[Tuple[Work, Dict[str, Any]]]:
    """What was bought about a work, as it came, the newest first."""
    names = set(keys)
    for entry in sorted(entries(library), key=lambda entry: str(entry["made"]), reverse=True):
        kept = read_json(_answers(library, entry)) if entry["state"] in ("delivered", "done") and names & set(entry["works"].values()) else None
        for job in rows(kept.get("items")) if isinstance(kept, dict) else []:
            work = _whose(entry, job)
            if work and work.key in names and job.get("status") == "completed" and isinstance(job.get("result"), dict):
                yield work, job["result"]


def bought(library: Library, keys: Iterable[str]) -> Optional[Post]:
    """The bought text of a work, or None. A free preview does not take its place."""
    try:
        return next((post for post in (_post(work, result) for work, result in _raw(library, keys)) if post.body), None)
    except SaveError:  # an order that cannot be read is a matter for the next fill
        return None


def restore(library: Library, key: str) -> List[Dict[str, Any]]:
    """Write the bought text of a work again when its content.md is gone. It is still in orders/, so it is not bought twice."""
    folder = library.find(key)
    facts = library.items[folder] if folder else {}
    if not facts.get("lost_text") or not (facts.get("paid") or {}).get("text"):
        return []
    found = next(((work, result) for work, result in _raw(library, facts["keys"]) if _post(work, result).body), None)
    if not found:
        return []
    row: Dict[str, Any] = {"platform": found[0].platform, "source": recorded(found[0].url), "credits": 0}
    try:
        keep(library, *found, False)
    except (SaveError, OSError):
        return [{**row, "status": "failed", "reason": "write_failed", "message": "正文不见了，从 orders 文件夹里取回来时写不进磁盘。请检查空间和权限。"}]
    return [{**row, "status": "filled", "restored": True, "title": facts.get("title"), "path": folder}]


def write_list(library: Library, entry: Dict[str, Any], jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The posts of one account as a list of links, ready for save --from or quote --from. Or why there is none, and what that cost."""
    if entry.get("found"):  # written by a run that was stopped before it could tell
        return _found(library, entry)
    job = jobs[0] if jobs else {}
    result = job.get("result")
    platform = clean(dig(result, "profile", "platform")) or ""
    platform = next((name for name in (OURS.get(platform, platform), str(entry.get("platform"))) if name in READERS), "account")
    name = re.sub(r"\s+", " ", clean(dig(result, "profile", "name")) or clean(entry.get("label")) or "账号")
    cost = entry["charged"]
    found = {"account": name, "platform": platform, "posts": 0, "free_to_save": 0, "credits": cost}
    lines, seen = [], set()
    for row in rows(result.get("recent_posts")) if isinstance(result, dict) else []:
        link = clean(row.get("url")) or ""
        if not re.match(r"https?://\S+$", link) or link in seen:
            continue
        seen.add(link)
        try:
            identify(link)
            found["free_to_save"] += 1
        except SaveError:
            pass
        words = re.sub(r"\s+", " ", clean(row.get("title")) or "").replace("://", " ")  # no further link hides in a title
        lines.append(f"{link}  {words[:80]}".rstrip())
    if job.get("status") != "completed":
        found.update(_failure({**job, "charged_credits": cost}, "没有取到这个账号的作品"))
    elif not isinstance(result, dict):
        found.update(reason="result_gone", message="这份清单" + GONE)
    elif not lines:
        found.update(reason="no_posts", message="这个账号没有返回公开的作品。" + (f"查询扣了 {cost} 积分。" if cost else "没有扣积分。"))
    else:
        folder = library.root / "lists"
        folder.mkdir(exist_ok=True)
        day = local_day(entry["made"])
        text = "\n".join([f"# collection: {name[:40]}", f"# {getattr(READERS.get(platform), 'NAME', platform)}，{day} 由 SocialBatchAPI 取得 {len(lines)} 条",
                          *lines]) + "\n"
        path = own_file(folder, f"{day}-{platform}-{safe_name(name, chars=40)}", ".txt", text)
        found["posts"] = len(lines)
        _note(library, entry, list=path.relative_to(library.root).as_posix())
    _note(library, entry, found=found)
    return _found(library, entry)


def _found(library: Library, entry: Dict[str, Any]) -> Dict[str, Any]:
    """The library may have been moved since, so only the place of a list inside it is written down."""
    return {**({"list": str(library.root / entry["list"])} if entry.get("list") else {}), **entry["found"]}


# ---- One pass --------------------------------------------------------------------------------------------------------

class Report:
    """What a run has to tell, collected as it goes, so that a stop in the middle hides nothing that was charged."""

    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []
        self.lists: List[Dict[str, Any]] = []
        self.orders: List[Dict[str, Any]] = []
        self.earlier: List[str] = []  # names of orders an earlier run has sent

    def add(self, library: Library, entry: Dict[str, Any], jobs: List[Dict[str, Any]], earlier: bool = False) -> None:
        mark = {"ordered_earlier": True} if earlier else {}
        if entry["action"] == "post":
            self.rows += [{**row, **mark} for row in shelve(library, entry, jobs)]
        else:
            self.lists.append({**write_list(library, entry, jobs), **mark})
        self.earlier += [entry["name"]] if earlier else []
        self.orders.append(entry)

    def charged(self, earlier: bool = False) -> int:
        """Credits, as the service counts them for whole orders."""
        return sum(entry["charged"] for entry in self.orders if not earlier or entry["name"] in self.earlier)


def settle(api: Api, library: Library, deadline: float, report: Report) -> None:
    """Finish what earlier runs have left open, and tell what they could not tell any more."""
    for entry in entries(library):
        if entry["state"] == "done" and entry.get("unshelved"):
            report.rows += [{**row, "ordered_earlier": True} for row in _shelve_later(library, entry)]
        if entry["state"] not in OPEN:
            continue
        kept = read_json(_answers(library, entry)) if entry["state"] == "delivered" else None
        jobs = rows(kept.get("items")) if isinstance(kept, dict) and kept.get("batch") == entry["batch"] else None
        if jobs is None:
            if entry.get("account") != _account(api.key):
                raise SaveError("order_unknown", "有一单是用另一把密钥下的，还没取完。换回那把密钥再跑，或到控制台核对。这次没有下新单。")
            if entry["state"] == "sent" and not arrived(api, library, entry):
                continue
            jobs = collect(api, library, entry, deadline)
        report.add(library, entry, jobs, earlier=True)


def recent_list(library: Library, order: Order, report: Report, rebuy: bool = False) -> Optional[Dict[str, Any]]:
    """The same list, bought within a day or settled in this very run, or paid for and lost. An attempt that cost nothing does not
    count. With rebuy, a list that never came does not count either, once the user has heard of it."""
    def same(entry: Dict[str, Any]) -> bool:
        body = entry["body"]
        return bool(entry.get("found") and entry.get("charged")) and [address(link) for link in body.get("targets") or []] == [
            address(link) for link in order.body["targets"]] and all(body.get(name) == order.body.get(name) for name in ("limit", "history_only"))

    for entry in report.orders:
        if same(entry):
            return _found(library, entry)
    last = max((entry for entry in entries(library) if entry["state"] == "done" and same(entry)),
               key=lambda entry: (str(entry["made"]), bool(entry.get("list"))), default=None)
    if not last or (rebuy and not last.get("list")) or not (last["found"].get("reason") == "result_gone" or abs(_age(last)) < RECENT):
        return None
    if last.get("list") and not (library.root / last["list"]).is_file():  # renamed or deleted since. Its answer is still there
        kept = read_json(_answers(library, last))
        return write_list(library, {**last, "found": None, "list": None}, rows(kept.get("items"))) if isinstance(kept, dict) else None
    return _found(library, last)


def hints(run_rows: Iterable[Dict[str, Any]]) -> List[str]:
    """What the free way does not reach, said once at the end of a run. What to do about it is said when the user asks, and a
    platform that only wants a pause is no case for it."""
    listed = list(run_rows)
    found = []
    if any(row.get("platform") == "wechat_channels" and "text:preview_only" in row.get("missing", []) for row in listed):
        found.append("视频号免费只能存到卡片，视频里说了什么拿不到。")
    closed = sum(row.get("status") in {"failed", "unavailable", "unsupported"} and row.get("reason") in CLOSED and bool(row.get("platform"))
                 for row in listed)
    if closed:
        found.append(f"有 {closed} 条免费读不到正文。")
    return [*found, "如实告诉用户缺什么。用户问怎么拿到时，用 quote 加链接免费查价，不要主动推荐付费。"] if found else []
