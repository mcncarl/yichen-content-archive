"""A quote first, a limit the service keeps, one order for one agreement. The shop below forgets, drops and overcharges on demand."""

import io
import json
import os
import re
from pathlib import Path
from unittest.mock import patch

from content_archive import net, paid, save
from content_archive.library import Library

from .test_article import SHORT_CANONICAL, article_html
from .test_zhihu_channels import ANSWER, API, SPH, preview
from .wire import Answer, ArchiveCase, data, page, picture

SECRET = "sb_live_NEVER_ON_DISK_1234"
SAID = "大家好，今天说说手冲咖啡的水温。"
PRICES = {"wechat_channels": 540, "zhihu": 60, "douyin": 50, "wechat_mp": 275, "bilibili": 30, "x": 40, "xiaohongshu": 260, "kuaishou": 60}
VIDEO = "https://www.douyin.com/video/70000000000000000{}"


class Shop:
    """The service as far as this program sees it. An order is known by its name, and a repeated name is never charged twice."""

    def __init__(self, other=None):
        self.other, self.seen, self.batches, self.names, self.trouble = other or {}, [], {}, {}, []
        self.safety, self.sealed = {"version": 1, "lookup": True, "durable": True, "close_unsubmitted": True}, set()
        self.failing, self.results, self.busy, self.canonical, self.quote_changes, self.per_page = {}, {}, 0, {}, {}, 500
        self.instead = lambda path, sent, headers: None  # may answer in place of the shop

    def __call__(self, url, headers, body, timeout):
        self.seen.append((url, dict(headers), json.loads(body) if body else None))
        if not url.startswith(paid.SITE + "/v1/"):
            for part, found in self.other.items():
                if part in url:
                    found = found() if callable(found) else found
                    found._body.seek(0)
                    return found
            raise AssertionError("unexpected request " + url)
        path, sent = url[len(paid.SITE):], self.seen[-1][2]
        name = headers.get("Idempotency-Key")
        plan = self.trouble.pop(0) if self.trouble and path in ("/v1/posts", "/v1/profiles") else None
        if plan == "lost before":
            raise OSError("gone")
        if plan == "stopped":
            raise KeyboardInterrupt
        if isinstance(plan, tuple):
            return data({"error": {"code": plan[1], "message": SECRET, **(plan[2] if len(plan) > 2 else {})}}, status=plan[0])
        answer = self.instead(path, sent, headers) or self.answer(path, sent, headers, name)
        if plan == "lost after":
            raise OSError("gone")
        return answer

    def answer(self, path, sent, headers, name):
        if path == "/v1/pricing":
            return data({"stt_per_minute_credits": 50, "platforms": [
                {"platform": key, "post_credits": value, "transcript_addon_credits": 50, "stt_media_credits": 0} for key, value in PRICES.items()]})
        if path == "/v1/status":
            return data({"order_safety": self.safety})
        if path == "/v1/quote":
            return data({**self.quote(sent), **self.quote_changes})
        if headers.get("Authorization") != "Bearer " + SECRET:
            return data({"error": {"code": "invalid_api_key"}}, status=401)
        if path == "/v1/batches/by-idempotency":
            return data({"batch_id": self.names[name]}) if name in self.names else data({"error": {"code": "idempotency_not_found"}}, status=404)
        if path == "/v1/batches/close-unsubmitted":
            if name in self.names:
                return data({"closed": False, "batch_id": self.names[name]})
            self.sealed.add(name)
            return data({"closed": True, "request_hash": sent["request_hash"]})
        if path in ("/v1/posts", "/v1/profiles"):
            if name in self.sealed:
                return data({"error": {"code": "idempotency_closed"}}, status=409)
            if name not in self.names:
                self.names[name] = batch = f"bat_{len(self.batches) + 1:06d}"
                self.batches[batch] = self.jobs(sent)
            return data({"batch": {"id": self.names[name]}, "items": []}, status=202)
        found = re.fullmatch(r"/v1/batches/(bat_\d+)\?format=json&limit=(\d+)&offset=(\d+)", path)
        jobs, start = self.batches[found[1]], int(found[3])
        waiting, self.busy = self.busy, max(0, self.busy - 1)
        size = min(int(found[2]), self.per_page)
        return data({"batch": {"id": found[1], "total": len(jobs), "queued": 1 if waiting else 0, "processing": 0,
                               "status": "processing" if waiting else "completed", "charged_credits": sum(job["charged_credits"] for job in jobs)},
                     "items": [] if waiting else jobs[start:start + size]})

    @staticmethod
    def platform(link):
        return next(name for part, name in (("weixin.qq.com/sph", "wechat_channels"), ("mp.weixin", "wechat_mp"), ("zhihu", "zhihu"),
                                            ("douyin", "douyin"), ("bilibili", "bilibili"), ("kuaishou", "kuaishou"), ("xiaohongshu", "xiaohongshu"), ("x.com", "x")) if part in link)

    def quote(self, sent):
        if sent["action"] == "profile":
            return {"action": "profile", "estimated_total_credits": 100, "reserved_total_credits": 100,
                    "items": [{"input": sent["targets"][0], "valid": "bad" not in sent["targets"][0], "effective_limit": sent["limit"],
                               "platform": next(name for part, name in (("wechat_mp", "wechat_mp"), ("xiaohongshu", "xiaohongshu"), ("", "douyin"))
                                                if part in sent["targets"][0])}]}
        items, most, usual = [], 0, 0
        for link in sent["urls"]:
            valid = "p=2" not in link
            items.append({"input": link, "valid": valid, "canonical": self.canonical.get(link, link)})
            price = PRICES[self.platform(link)] if valid else 0
            usual += price + (50 if valid and sent["include_transcript"] else 0)
            most += sent["transcript_budget_credits"] if valid and sent["include_transcript"] else price
        found = {"action": "post", "items": items, "estimated_total_credits": usual, "reserved_total_credits": usual}
        if sent["include_transcript"]:
            found.update(max_total_credits_paid_tier=most, transcript_pricing={"transcript_budget_credits": sent["transcript_budget_credits"]})
        return found

    def jobs(self, sent):
        made = []
        for number, link in enumerate(sent.get("urls") or sent["targets"]):
            job = {"id": f"job_{number}", "target": link, "platform": "", "status": "completed"}
            if link in self.failing:
                job.update(status="failed", error_code=self.failing[link], error="UPSTREAM WORDS", charged_credits=0, result=None)
            elif "targets" in sent:
                job.update(platform="douyin", charged_credits=100, result=self.results.get(link))
            else:
                platform = self.platform(link)
                words = {"transcript": {"text": SAID, "language": "zh", "method": "speech_to_text"}} if sent["include_transcript"] else {}
                job.update(platform=platform, charged_credits=PRICES[platform] + (50 if words else 0), result={
                    "platform": platform, "id": "1", "url": link, "title": "咖啡的第一课", "text": "咖啡的第一课\n\n完整的说明文字 <b>粗</b>",
                    "published_at": "2026-02-27T14:02:35.000Z", "duration_sec": 33.0, "author": {"name": "咖啡实验室", "handle": "lab"},
                    "stats": {"likes": 100, "comments": 0, "collects": 7}, "hashtags": ["咖啡"], **words, **self.results.get(link, {})})
            made.append(job)
        return made

    def sent(self, *paths):
        return [row for row in self.seen if any(row[0].endswith(path) for path in paths or ("/v1/posts", "/v1/profiles"))]


class Paid(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.shop = Shop({API: lambda: preview(coverUrl=None)})
        for target in (patch.object(net.Session, "open", self.shop), patch.object(net.time, "sleep"), patch.object(paid.time, "sleep"),
                       patch.dict("os.environ", {paid.KEY: SECRET})):
            target.start()
            self.addCleanup(target.stop)

    def fill(self, *argv, code=0):
        return self.run_cli("fill", *argv, code=code)

    def orders(self):
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted((self.library / "orders").glob("*.json")) if ".results." not in path.name]

    def nothing_leaked(self, *shown):
        for path in self.library.rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET.encode(), path.read_bytes(), path)
        self.assertNotIn(SECRET, str(shown))


class Quote(Paid):
    def test_quote_is_free_needs_no_key_and_writes_nothing(self):
        with patch.dict("os.environ", {paid.KEY: ""}):
            out = self.run_cli("quote", SPH, "--max-minutes", "3")
        self.assertEqual((out["usual_credits"], out["at_most_credits"], out["charged_credits"]), (590, 690, 0))
        self.assertIn("--max-credits 690", out["next"][0])
        self.assertFalse(self.library.exists())
        self.assertFalse(self.shop.sent())
        self.assertNotIn("Authorization", str(self.shop.seen))

    def test_what_is_complete_or_impossible_is_named_and_not_priced(self):
        self.fill(SPH, "--max-credits", "1290")
        out = self.run_cli("quote", SPH, ANSWER, "https://www.bilibili.com/video/BV1am4y1k7rz/?p=2", "https://example.com/x")
        self.assertEqual((out["nothing_missing"], out["at_most_credits"]), (1, 60))
        self.assertEqual([row["reason"] for row in out["not_possible"]], ["unsupported", "unsupported"])

    def test_a_link_that_leads_the_service_elsewhere_is_left_out_before_paying(self):
        self.shop.canonical[VIDEO.format(1)] = VIDEO.format(2)
        out = self.run_cli("quote", VIDEO.format(1), VIDEO.format(3), "--max-minutes", "1")
        self.assertEqual(out["at_most_credits"], 100)
        self.assertIn("另一条", out["not_possible"][0]["message"])

    def test_unreadable_quotes_never_become_orders(self):
        for change in ({"max_total_credits_paid_tier": None}, {"max_total_credits_paid_tier": -5}, {"max_total_credits_paid_tier": True}, {"items": []},
                       {"action": "comments"}, {"estimated_total_credits": "590"}, {"transcript_pricing": {"transcript_budget_credits": None}}):
            self.shop.quote_changes = change
            out = self.fill(SPH, "--max-credits", "5000", code=2)
            self.assertEqual(out["error"], "unexpected_response", change)
        self.assertFalse(self.shop.sent())

    def test_price_supposes_that_somebody_has_to_listen(self):
        self.shop.quote_changes = {"estimated_total_credits": 160}  # the service supposes captions, which cost less
        out = self.run_cli("quote", VIDEO.format(1), VIDEO.format(2), "--max-minutes", "3")
        self.assertEqual((out["usual_credits"], out["at_most_credits"]), (200, 400))

    def test_nothing_to_sell_for_what_the_free_way_calls_unsupported(self):
        self.save(SPH)
        path = self.library / "unavailable.json"
        path.write_text(json.dumps({"douyin:" + VIDEO.format(1).rsplit("/", 1)[1]: {"platform": "douyin", "reason": "unsupported", "run": 1}}), encoding="utf-8")
        out = self.run_cli("quote", VIDEO.format(1))
        self.assertEqual((out["at_most_credits"], out["not_possible"][0]["reason"]), (0, "unsupported"))

    def test_options_that_do_not_fit(self):
        for args in (("--account", "https://www.douyin.com/user/MS4abc", SPH), (SPH, "--max-minutes", "0"), ("--account", "https://x.com/a", "--posts", "9999"),
                     ("--account", ANSWER)):
            self.assertEqual(self.run_cli("quote", *args, code=2)["error"], "invalid_option", args)


class Fill(Paid):
    def test_one_order_with_a_name_and_a_limit_then_never_again(self):
        out = self.fill(SPH, "--max-credits", "1290")
        row = out["items"][0]
        body, meta = self.item(row)
        order = self.shop.sent()[0]
        self.assertEqual((order[2]["order_safety"], order[2]["max_credits"], order[2]["transcript_budget_credits"], order[2]["wait"]), (1, 1290, 1290, False))
        self.assertRegex(order[1]["Idempotency-Key"], r"^yca-[0-9a-f]{32}$")
        self.assertEqual((out["charged_credits"], out["charged_usd"], row["status"], row["missing"]), (590, 0.059, "filled", ["video:unavailable"]))
        self.assertIn(SAID, body)
        self.assertIn("来源：SocialBatchAPI", body)
        self.assertIn("&lt;b>", body)
        self.assertEqual(meta["metrics"], {"likes": 100, "comments": 0, "bookmarks": 7})
        self.assertEqual(meta["published_at"], "2026-02-27T14:02:35Z")
        self.assertEqual(self.run_cli("search", "手冲咖啡的水温")["found"], 1)
        again = self.fill(SPH, "--max-credits", "1290")
        self.assertEqual((again["nothing_missing"], again["charged_credits"]), (1, 0))
        self.assertEqual(len(self.shop.sent()), 1)
        self.nothing_leaked(out, again)

    def test_a_stored_card_is_filled_in_place(self):
        card = self.save(SPH)
        self.assertIn("quote", str(card["next"]))
        first = card["items"][0]
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        body, meta = self.item(row)
        self.assertEqual(row["path"], first["path"])
        self.assertNotIn("仅保存了公开预览", body)
        self.assertEqual((meta["kind"], meta["missing"]), ("video", ["video:unavailable"]))
        self.assertEqual(self.save(SPH)["counts"], {"links": 1, "existing": 1})

    def test_notes_of_the_user_stay(self):
        first = self.save(SPH)["items"][0]
        path = self.library / first["path"] / "content.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n我的笔记\n", encoding="utf-8")
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.assertIn("我的笔记", path.read_text(encoding="utf-8"))
        self.assertTrue(row["content_kept"])
        self.assertIn(SAID, (path.parent / "transcript.txt").read_text(encoding="utf-8"))

    def test_more_than_agreed_is_not_ordered(self):
        out = self.fill(SPH, "--max-credits", "600", code=2)
        self.assertEqual((out["error"], out["at_most_credits"], out["charged_credits"]), ("over_limit", 1290, 0))
        self.assertFalse(self.shop.sent())

    def test_platforms_get_orders_of_their_own_below_the_common_limit(self):
        out = self.fill(SPH, VIDEO.format(1), VIDEO.format(2), ANSWER, "--max-minutes", "2", "--max-credits", "1000")
        self.assertEqual(sorted(row[2]["max_credits"] for row in self.shop.sent()), [60, 300, 640])
        self.assertEqual((out["counts"], out["charged_credits"]), ({"filled": 4}, 590 + 200 + 60))
        texts = {row["platform"]: row["transcript"] for row in out["items"]}
        self.assertEqual(texts, {"wechat_channels": True, "douyin": True, "zhihu": False})
        text = next(self.item(row) for row in out["items"] if row["platform"] == "zhihu")
        self.assertIn("images:not_included", text[1]["limits"])  # said, but not counted as a gap
        self.assertEqual(text[1]["missing"], [])

    def test_service_without_the_promise_gets_no_order(self):
        for safety in (None, {}, {"version": 2, "lookup": True, "durable": True}, {"version": 1, "lookup": False, "durable": True}, {"version": 1, "lookup": True, "durable": True}):
            self.shop.safety = safety
            self.assertEqual(self.fill(SPH, "--max-credits", "1290", code=2)["error"], "not_available")
        self.assertFalse(self.shop.sent())

    def test_failed_items_cost_nothing_and_do_not_hide_the_others(self):
        self.shop.failing = {VIDEO.format(1): "transcript_unavailable", VIDEO.format(2): "SECRET<script>"}
        out = self.fill(VIDEO.format(1), VIDEO.format(2), VIDEO.format(3), "--max-credits", "9999")
        self.assertEqual((out["counts"], out["charged_credits"]), ({"failed": 2, "filled": 1}, 100))
        self.assertIn("没有扣积分", out["items"][0]["message"])
        self.assertNotRegex(str(out), "UPSTREAM|<script")

    def test_an_answer_about_another_work_is_kept_but_never_attached(self):
        self.shop.results = {ANSWER: {"url": "https://www.zhihu.com/question/456/answer/999"}, VIDEO.format(1): {"url": VIDEO.format(2)}}
        # The service names the wrong work in both places.
        real = self.shop.jobs
        self.shop.jobs = lambda sent: [{**job, "target": job["result"]["url"]} for job in real(sent)]
        for link in (ANSWER, VIDEO.format(1)):
            out = self.fill(link, "--max-credits", "9999", code=1)
            self.assertEqual(out["items"][0]["reason"], "target_mismatch")
        self.assertFalse(list(self.library.glob("items/*/*")))
        self.assertEqual(len(list((self.library / "orders").glob("*.results.json"))), 2)

    def test_many_results_arrive_on_several_pages(self):
        self.shop.per_page = 7
        links = [VIDEO.format(number) for number in range(1, 10)] + [f"https://www.douyin.com/video/7100000000000000{number:03d}" for number in range(15)]
        out = self.fill(*links, "--max-minutes", "1", "--max-credits", "2400")
        self.assertEqual(out["counts"], {"filled": 24})
        self.assertEqual(len(self.shop.sent()), 1)

    def test_short_text_of_an_article_is_replaced_and_pictures_stay(self):
        with patch.object(paid, "lacks", return_value=True):
            self.fill(ANSWER, "--max-credits", "60")
        row = self.fill(ANSWER, "--max-credits", "60")
        self.assertEqual(row["nothing_missing"], 1)


class Trouble(Paid):
    def once(self):
        self.assertEqual(len(self.shop.batches), 1)
        self.assertEqual(len({row[1]["Idempotency-Key"] for row in self.shop.sent()}), 1)

    def test_answer_lost_after_the_order_arrived(self):
        self.shop.trouble = ["lost after"]
        out = self.fill(SPH, "--max-credits", "1290")
        self.assertEqual((out["counts"], len(self.shop.sent())), ({"filled": 1}, 1))
        self.once()

    def test_order_that_never_arrived_is_sent_again_under_its_name(self):
        self.shop.trouble = ["lost before"]
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})
        self.assertEqual(len(self.shop.sent()), 2)
        self.once()

    def test_nobody_answers_and_the_next_run_finds_the_order(self):
        self.shop.trouble = ["lost before", "lost after"]
        real = self.shop.answer
        down = [True]

        def answer(path, *rest):
            if "/v1/batches/" in path and self.shop.names and down[0]:
                raise OSError("down")
            return real(path, *rest)
        self.shop.answer = answer
        out = self.fill(SPH, "--max-credits", "1290", code=2)
        self.assertEqual(out["error"], "order_unknown")
        self.assertEqual(self.orders()[0]["state"], "sent")
        down[0] = False
        posted = len(self.shop.sent())
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})
        self.assertEqual(len(self.shop.sent()), posted)
        self.once()

    def test_order_still_running_is_picked_up_later(self):
        self.shop.busy = 99999
        out = self.fill(SPH, "--max-credits", "1290", "--minutes", "0.0001", code=2)
        self.assertEqual(out["error"], "order_running")
        self.assertEqual((out["charged_credits"], out["still_open"][0]["at_most_credits"]), (0, 1290))
        self.shop.busy = 0
        self.assertEqual(self.fill(ANSWER, "--max-credits", "60")["counts"], {"filled": 2})  # the old order first, then the new one
        self.assertEqual(len(self.shop.batches), 2)

    def test_a_crash_before_shelving_uses_the_results_on_disk(self):
        with patch.object(paid, "shelve", side_effect=KeyboardInterrupt):
            self.run_cli("fill", SPH, "--max-credits", "1290", code=130)
        self.assertEqual(self.orders()[0]["state"], "delivered")
        polls = len(self.shop.seen)
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})
        self.assertFalse([row for row in self.shop.seen[polls:] if "/v1/batches/" in row[0]])
        self.once()

    def test_refusals_are_final_cost_nothing_and_leave_the_way_free(self):
        for plan, code in (((409, "quote_changed"), "price_changed"), ((402, "insufficient_balance", {"required_credits": 1290, "available_credits": 5}), "balance_low"),
                           ((403, "key_spend_limit"), "not_permitted"), ((429, "too_many_pending"), "rate_limited"), ((400, "invalid_option"), "http_error")):
            self.shop.trouble = [plan]
            out = self.fill(SPH, "--max-credits", "1290", code=2)
            self.assertEqual(out["error"], code)
            self.nothing_leaked(out)
        self.assertEqual(out["charged_credits"], 0)
        self.assertEqual({entry["state"] for entry in self.orders()}, {"refused"})
        self.assertFalse(self.shop.batches)
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})

    def test_open_order_of_another_key_blocks_new_ones(self):
        self.shop.busy = 99999
        self.fill(SPH, "--max-credits", "1290", "--minutes", "0.0001", code=2)
        with patch.dict("os.environ", {paid.KEY: "sb_live_ANOTHER_KEY_9999"}):
            out = self.fill(ANSWER, "--max-credits", "60", code=2)
        self.assertEqual(out["error"], "order_unknown")
        self.assertEqual(len(self.shop.batches), 1)

    def test_an_order_the_user_stopped_is_sealed_and_never_sent_by_a_later_run(self):
        self.shop.trouble = ["stopped"]
        self.assertIn("如果有一单已经发出", self.run_cli("fill", SPH, "--max-credits", "1290", code=130)["message"])
        self.assertEqual(self.orders()[0]["state"], "sent")
        self.assertEqual(self.run_cli("status")["open_orders"][0]["at_most_credits"], 1290)
        out = self.fill(ANSWER, "--max-credits", "60")
        self.assertEqual((out["charged_credits"], out["counts"]), (60, {"filled": 1}))
        self.assertEqual({entry["state"] for entry in self.orders()}, {"void", "done"})
        self.assertEqual(self.shop.sealed, {entry["name"] for entry in self.orders() if entry["state"] == "void"})
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})  # asked for again, ordered anew
        self.assertEqual(len(self.shop.batches), 2)

    def test_an_order_the_user_stopped_that_had_arrived_is_delivered_and_named(self):
        real = self.shop.answer

        def answer(path, *rest):
            found = real(path, *rest)
            if path == "/v1/posts" and len(self.shop.batches) == 1 and not self.shop.trouble:
                self.shop.trouble = ["never"]
                raise KeyboardInterrupt
            return found
        self.shop.answer = answer
        self.run_cli("fill", SPH, "--max-credits", "1290", code=130)
        self.shop.trouble = []
        self.shop.answer = real
        out = self.fill(ANSWER, "--max-credits", "60")
        self.assertEqual((out["charged_credits"], out["of_which_ordered_earlier"], len(self.shop.batches)), (650, 590, 2))
        self.assertEqual([row.get("ordered_earlier") for row in out["items"]], [True, None])

    def test_an_unreadable_order_stops_everything_new(self):
        self.fill(SPH, "--max-credits", "1290")
        path = next(path for path in (self.library / "orders").glob("*.json") if ".results." not in path.name)
        good = path.read_text(encoding="utf-8")
        for bad in ("", "{", "[]", good.replace("content-archive/order/1", "x"), good.replace('"yca-', '"zz-'), good.replace('"action": "post"', '"action": "../x"')):
            path.write_text(bad, encoding="utf-8")
            out = self.fill(ANSWER, "--max-credits", "60", code=2)
            self.assertIn(path.name, out["message"])
            self.assertIn(path.name, self.run_cli("status")["open_orders"])
        self.assertEqual(len(self.shop.batches), 1)
        path.write_text(good, encoding="utf-8")
        for beside in ("._" + path.name, path.stem + " 2.json", "notes.json"):  # left by an external drive, a sync program, the user
            (path.parent / beside).write_text("?", encoding="utf-8")
        self.assertEqual(self.fill(ANSWER, "--max-credits", "60")["counts"], {"filled": 1})
        self.assertNotIn("open_orders", self.run_cli("status"))

    def test_what_was_charged_is_said_even_when_the_result_is_gone(self):
        real = self.shop.jobs
        self.shop.jobs = lambda sent: [{**job, "result": None} for job in real(sent)]
        out = self.fill(SPH, "--max-credits", "1290", code=1)
        self.assertEqual((out["charged_credits"], out["items"][0]["reason"]), (590, "result_gone"))
        self.assertIn("已经扣过费", out["items"][0]["message"])
        self.assertNotIn("没有扣积分", str(out))

    def test_a_stop_at_any_moment_pays_once_and_loses_nothing(self):
        """Stop the run before and after each request and each file it puts in place, then run it again."""
        put, moments = os.replace, 0
        for moment in range(200):
            self.library, self.shop = self.library.with_name(f"library-{moment}"), Shop({API: lambda: preview(coverUrl=None)})
            left = [moment]

            def tick():
                left[0] -= 1
                if left[0] == -1:
                    raise KeyboardInterrupt

            def ask(_, *rest):
                tick()
                found = self.shop(*rest)
                tick()
                return found

            def place(*rest):
                tick()
                put(*rest)
                tick()
            with patch.object(net.Session, "open", ask), patch.object(os, "replace", place):
                first = self.run_cli("fill", SPH, ANSWER, "--max-credits", "1350", code=None)
            if left[0] >= 0:
                break
            moments += 1
            with self.subTest(moment=moment), patch.object(net.Session, "open", self.shop):
                self.assertIn(first.get("error"), ("interrupted", None))  # None: stopped while the books were closed, after the report
                again = self.fill(SPH, ANSWER, "--max-credits", "1350", code=None)
                told = [run.get("charged_credits", 0) for run in (first, again)]
                self.assertEqual(sum(told), 650) if first.get("error") else self.assertEqual((told[0], told[1] in (0, 60, 650)), (650, True))
                paid_for = sorted(tuple(row["target"] for row in jobs) for jobs in self.shop.batches.values())
                self.assertEqual(paid_for, sorted([(SPH,), (ANSWER,)]))
                self.assertNotIn("error", again)
                self.assertNotIn("still_open", again)
                self.assertTrue({entry["state"] for entry in self.orders()} <= {"done", "void"})
                texts = "".join(path.read_text(encoding="utf-8") for path in self.library.rglob("content.md"))
                self.assertIn(SAID, texts)
                self.assertIn("完整的说明文字", texts)
                self.assertEqual(self.run_cli("status")["works"], 2)
                self.assertEqual(self.fill(SPH, ANSWER, "--max-credits", "1350")["nothing_missing"], 2)
                self.assertEqual(len(self.shop.batches), 2)
        self.assertGreater(moments, 25)

    def test_no_usable_key_no_request(self):
        for key in ("", "short", "with space and more", "line\nbreak-1234567"):
            with patch.dict("os.environ", {paid.KEY: key}):
                out = self.fill(SPH, "--max-credits", "1290", code=2)
            self.assertEqual(out["error"], "missing_credential")
            self.assertIn("utm_source=content_archive", out["sign_up"])
        self.assertEqual(self.shop.seen, [])


class Kept(Paid):
    """What was paid for stays, is told, and is not bought a second time. Every case here once went wrong in a review."""

    def charged(self):
        return sum(job["charged_credits"] for jobs in self.shop.batches.values() for job in jobs)

    def texts(self, row):
        return {path.name: path.read_text(encoding="utf-8", errors="replace") for path in (self.library / row["path"]).iterdir() if path.suffix in (".md", ".txt")}

    def test_a_video_without_a_caption_keeps_its_words(self):
        self.shop.results = {VIDEO.format(1): {"title": None, "text": ""}}
        row = self.fill(VIDEO.format(1), "--max-credits", "800")["items"][0]
        self.assertIn(SAID, self.item(row)[0])
        self.assertEqual(self.fill(VIDEO.format(1), "--max-credits", "800")["nothing_missing"], 1)
        self.assertEqual(len(self.shop.batches), 1)

    def test_what_cannot_be_stored_is_bought_again_only_on_request(self):
        for number, harm in ((1, {"result": None}), (2, {"target": VIDEO.format(9), "result": {"url": VIDEO.format(9), "text": "别的视频"}})):
            link, before = VIDEO.format(number), len(self.shop.batches)
            real = self.shop.jobs
            with patch.object(self.shop, "jobs", lambda sent: [{**job, **harm} for job in real(sent)]):
                first = self.fill(link, "--max-credits", "800", code=1)
            self.assertEqual((first["charged_credits"], first["items"][0]["status"]), (100, "failed"))
            self.assertIn("--rebuy", str(first["next"]))
            for command in (("quote", link), ("fill", link, "--max-credits", "800")):
                refused = self.run_cli(*command, code=None)["not_possible"][0]
                self.assertEqual(refused["reason"], "paid_already")
            self.assertEqual(len(self.shop.batches), before + 1)
            self.assertTrue(self.run_cli("quote", link, "--rebuy")["to_buy"])
            self.assertEqual(self.fill(link, "--rebuy", "--max-credits", "800")["counts"], {"filled": 1})
            self.assertEqual(self.fill(link, "--max-credits", "800")["nothing_missing"], 1)
            self.assertEqual(len(self.shop.batches), before + 2)
        self.assertFalse([entry for entry in self.orders() if entry.get("unshelved")])

    def test_a_full_disk_costs_a_second_try_and_no_second_order(self):
        link = VIDEO.format(1)
        with patch.object(paid, "keep", side_effect=OSError(28, "No space left on device")):
            row = self.fill(link, "--max-credits", "800", code=1)["items"][0]
        self.assertEqual((row["reason"], row["credits"]), ("write_failed", 100))
        out = self.fill(ANSWER, "--max-credits", "60")
        self.assertEqual((out["charged_credits"], out["counts"]), (60, {"filled": 2}))
        self.assertEqual(self.fill(link, "--max-credits", "800")["nothing_missing"], 1)
        self.assertEqual(self.charged(), 160)

    def test_an_order_that_stands_is_never_called_free(self):
        for status, code in ((429, "rate_limited"), (401, "invalid_api_key"), (403, "platform_not_allowed"), (404, "batch_not_found"), (500, "oops")):
            self.library = self.root / f"kept-{status}"
            self.shop.instead = lambda path, sent, headers: data({"error": {"code": code}}, status=status) if path.startswith("/v1/batches/bat_") else None
            out = self.fill(SPH, "--max-credits", "1290", code=2)
            self.assertEqual(out["error"], "order_running")
            self.assertRegex(out["message"], "已经下了，会在 1290 积分以内扣费")
            self.assertNotRegex(str(out), "没有扣")
            self.assertEqual(out["still_open"][0]["at_most_credits"], 1290)
            self.shop.instead = lambda *_: None
            self.assertEqual(self.fill(SPH, "--max-credits", "1290")["charged_credits"], 590)

    def test_a_stop_between_two_orders_hides_no_charge(self):
        def hook(path, sent, headers):
            if path.startswith("/v1/batches/bat_000002"):
                raise KeyboardInterrupt
        self.shop.instead = hook
        first = self.run_cli("fill", SPH, ANSWER, "--max-credits", "1350", code=130)
        self.assertEqual((first["charged_credits"], first["still_open"][0]["at_most_credits"]), (590, 60))
        self.shop.instead = lambda *_: None
        self.assertEqual([self.fill(SPH, ANSWER, "--max-credits", "1350")["charged_credits"] for _ in range(2)], [60, 0])

    def test_the_sum_is_the_one_of_the_order(self):
        real = self.shop.answer

        def answer(path, *rest):
            found = real(path, *rest)
            if path.startswith("/v1/batches/bat_"):
                reply = json.loads(found.read())
                reply["batch"]["charged_credits"] = 640
                found = data(reply)
            return found
        self.shop.answer = answer
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["charged_credits"], 640)

    def test_odd_answers_cost_neither_the_others_nor_later_orders(self):
        self.shop.results = {VIDEO.format(1): {"author": "咖啡实验室", "stats": "?", "hashtags": 7, "transcript": {"text": SAID, "language": 5}},
                             VIDEO.format(2): {"text": ["?"], "title": 5, "transcript": "?"}}
        real = paid.keep
        with patch.object(paid, "keep", lambda library, work, *rest: 1 / 0 if work.url == VIDEO.format(3) else real(library, work, *rest)):
            out = self.fill(*map(VIDEO.format, (1, 2, 3, 4)), "--max-credits", "9999")
        self.assertEqual([row["status"] for row in out["items"]], ["filled", "failed", "failed", "filled"])
        self.assertEqual(self.item(out["items"][0])[1]["author"], "咖啡实验室")
        self.assertEqual(self.fill(ANSWER, "--max-credits", "60")["counts"]["filled"], 2)  # number three found its place now

    def test_a_job_in_an_unknown_state_is_waited_for(self):
        real = self.shop.jobs
        with patch.object(self.shop, "jobs", lambda sent: [{**job, "status": "settling"} for job in real(sent)]):
            self.assertEqual(self.fill(SPH, "--max-credits", "1290", "--minutes", "0.0001", code=2)["error"], "order_running")
        self.shop.batches["bat_000001"] = [{**job, "status": "completed"} for job in self.shop.batches["bat_000001"]]
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["counts"], {"filled": 1})

    def test_long_transcripts_arrive_in_smaller_parts(self):
        links = [f"https://www.douyin.com/video/7100000000000000{number:03d}" for number in range(30)]
        self.shop.results = {link: {"transcript": {"text": "说" * 5000, "language": "zh"}} for link in links}
        with patch.object(net, "MAX_PAGE", 40000):  # four of them and no more
            self.assertEqual(self.fill(*links, "--max-credits", "99999")["counts"], {"filled": 30})

    def test_a_purchase_is_remembered_after_the_work_was_read_again(self):
        self.shop.results = {SPH: {"text": "买来的完整说明。\n\n第二段。", "title": None}}
        row = self.fill(SPH, "--text-only", "--max-credits", "1290")["items"][0]
        self.save(SPH, "--retry", code=None)
        self.assertIn("第二段。", self.item(row)[0])  # and the free preview did not take its place
        self.assertEqual(self.fill(SPH, "--text-only", "--max-credits", "1290")["nothing_missing"], 1)
        self.assertEqual(len(self.shop.batches), 1)

    def test_a_refused_second_sending_proves_nothing(self):
        held = []

        def hook(path, sent, headers):
            if path == "/v1/posts" and len(held) < 2:
                held.append((path, sent, headers, headers["Idempotency-Key"]))
                if len(held) == 1:
                    raise TimeoutError("read timed out")
                return data({"error": {"code": "too_many_pending"}}, status=429)
        self.shop.instead = hook
        self.assertEqual(self.fill(SPH, "--max-credits", "1290", code=2)["error"], "order_unknown")
        self.shop.answer(*held[0])  # only now the first one is booked
        out = self.fill(SPH, "--max-credits", "1290")
        self.assertEqual((out["charged_credits"], len(self.shop.batches)), (590, 1))

    def test_a_longer_transcript_stays_beside_the_bought_one(self):
        row = self.save(SPH)["items"][0]
        long = "视频里说了很多很多话。" * 50
        library = Library(self.library)
        library.scan()
        save.add_words(library, row["path"], long, {"source": "whisper", "videos": 1, "partial": "timeout"})
        filled = self.fill(SPH, "--max-credits", "1290")["items"][0]
        texts = self.texts(filled)
        self.assertEqual((filled["earlier_transcript"], texts["transcript.txt"].strip(), texts["transcript-2.txt"].strip()), ("transcript.txt", long, SAID))
        self.assertIn(SAID, texts["content.md"])

    def test_what_a_card_says_is_not_lost_to_a_poorer_answer(self):
        text = "这是作者写的完整说明。\n\n还有第二段，讲水温。"
        self.shop.other[API] = lambda: preview(coverUrl=None, description=text)
        first = self.item(self.save(SPH)["items"][0])[1]
        self.shop.results = {SPH: {"text": None, "title": "短标题", "author": None, "published_at": None}}
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.assertIn("还有第二段，讲水温。", self.texts(row)[row["earlier_text"]])
        self.assertEqual([self.item(row)[1][name] for name in ("author", "published_at")], [first["author"], first["published_at"]])
        self.library = self.root / "second"  # an answer that is only a part of what is there changes nothing but the words
        self.save(SPH)
        self.shop.results = {SPH: {"text": "这是作者写的完整说明。", "title": None}}
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.assertNotIn("earlier_text", row)
        for words in ("还有第二段，讲水温。", SAID):
            self.assertIn(words, self.texts(row)["content.md"])

    def test_a_text_edited_in_any_encoding_stays_and_the_bought_one_goes_beside_it(self):
        self.shop.results = {SPH: {"text": "第一段。\n\n买来的第二段。", "title": None}}
        for encoding in ("utf-8", "gbk"):
            self.library = self.root / encoding
            path = self.library / self.save(SPH)["items"][0]["path"] / "content.md"
            path.write_bytes((path.read_text(encoding="utf-8") + "\n我的笔记\n").encode(encoding))
            row = self.fill(SPH, "--max-credits", "1290")["items"][0]
            self.assertIn("我的笔记", path.read_text(encoding=encoding))
            self.assertIn("买来的第二段。", (path.parent / row["bought_text"]).read_text(encoding="utf-8"))
            self.assertIn(SAID, (path.parent / "transcript.txt").read_text(encoding="utf-8"))

    def test_only_the_names_of_an_article_may_differ(self):
        long = "https://mp.weixin.qq.com/s?__biz={}&mid={}&idx=1&sn={}"
        one, other = long.format("MzA3MDM3NjE5NQ==", 2650000001, "0123456789abcdef0123456789abcdef"), long.format("MzA5OTk5OTk5OQ==", 2660000009, "fedcba9876543210fedcba9876543210")
        real = self.shop.jobs
        for asked, answered, status in ((one, other, "failed"), (SHORT_CANONICAL, one, "filled")):
            with patch.object(self.shop, "jobs", lambda sent: [{**job, "target": answered, "result": {**job["result"], "url": answered}} for job in real(sent)]):
                self.assertEqual(self.fill(asked, "--max-credits", "800", code=None)["items"][0]["status"], status)
        self.shop.results = {VIDEO.format(1): {"url": VIDEO.format(2)}}  # the link is ours, the answer is not
        self.assertEqual(self.fill(VIDEO.format(1), "--max-credits", "800", code=1)["items"][0]["reason"], "target_mismatch")

    def test_an_order_that_nobody_can_place_stops_everything_new(self):
        self.shop.busy = 99999
        self.fill(SPH, "--max-credits", "1290", "--minutes", "0.0001", code=2)
        self.shop.busy = 0
        path = next((self.library / "orders").glob("*.json"))
        good = path.read_text(encoding="utf-8")
        for name, text in ((path.name, good.replace('"accepted"', '"running"')), (path.stem + " 2.json", good), (f".{path.name}.icloud", ""),
                           ("../items/.metadata.json.icloud", "")):
            path.unlink(missing_ok=True)
            harmed = path.parent / name
            harmed.write_text(text, encoding="utf-8")
            out = self.fill(ANSWER, "--max-credits", "60", code=2)
            self.assertIn(out["error"], ("icloud_only",) if name.endswith(".icloud") else ("order_unknown",))
            self.assertIn("metadata.json" if "items" in name else path.stem, out["message"])
            harmed.unlink()
        self.assertEqual(len(self.shop.batches), 1)

    def test_a_drive_without_locks_gets_no_order(self):
        module, name = ("msvcrt", "locking") if os.name == "nt" else ("fcntl", "flock")
        with patch.object(__import__(module), name, side_effect=OSError("Operation not supported")):
            self.assertEqual(self.fill(SPH, "--max-credits", "1290", code=2)["error"], "no_lock")
            self.save(SPH)  # free, so it goes on as before
        self.assertFalse(self.shop.sent())

    def test_words_of_the_service_stay_words(self):
        account = "https://www.douyin.com/user/MS4wLjABAAAAabc"
        for number, platform in enumerate(('x";touch pwned;"', "douyin/x", "..")):
            self.shop.results = {account: {"profile": {"platform": platform, "name": "$(某人)`x`"}, "recent_posts": [
                {"url": VIDEO.format(1), "title": "看 HTTPS://www.douyin.com/video/7999999999999999991"}, {"url": VIDEO.format(2), "title": "hhttps://ttps://www.douyin.com/video/7999999999999999992"}]}}
            found = self.fill("--account", account, "--posts", str(number + 1), "--max-credits", "100")["lists"][0]
            self.assertEqual((Path(found["list"]).parent, found["platform"]), (self.library / "lists", "douyin"))
            self.assertNotRegex(Path(found["list"]).name, r"""["'`$;()]""")
            self.assertEqual(self.save("--from", found["list"], "--preview")["counts"]["links"], 2)
        real = self.shop.jobs
        self.shop.jobs = lambda sent: [{**job, "target": "https://www.douyin.com/video/\u009b2J\u202e", "result": {**job["result"], "url": None}} for job in real(sent)]
        self.assertNotRegex(str(self.fill(VIDEO.format(1), VIDEO.format(2), "--max-credits", "1600", code=1)["items"]), r"\\x9b|\\u202e")

    def test_share_tokens_are_not_written_down(self):
        note = "https://www.xiaohongshu.com/explore/64a1b2c3d4e5f60718293a4b?xsec_token=PRIVATE_TOKEN_123&xsec_source=app_share"
        self.assertEqual(self.fill(note, "--max-credits", "800")["counts"], {"filled": 1})
        self.assertEqual(self.shop.sent()[0][2]["urls"], [note])
        asked = self.run_cli("quote", "--account", note.replace("/explore/", "/user/profile/"))
        for path in self.library.rglob("*"):
            self.assertFalse(path.is_file() and b"PRIVATE_TOKEN_123" in path.read_bytes(), path)
        self.assertNotIn("PRIVATE_TOKEN_123", str(asked))

    def test_links_from_standard_input(self):
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(f"{SPH}\n{ANSWER}\n".encode()))):
            self.assertEqual(self.fill("--from", "-", "--max-credits", "1350")["counts"], {"filled": 2})


    def test_rebuy_is_one_purchase_however_often_the_command_is_repeated(self):
        link, account = VIDEO.format(1), "https://www.douyin.com/user/MS4wLjABAAAAabc"
        real = self.shop.jobs
        with patch.object(self.shop, "jobs", lambda sent: [{**job, "result": None} for job in real(sent)]):  # nothing ever comes through
            for command, count in (((link, "--max-credits", "800"), 1), (("--account", account, "--max-credits", "100"), 3)):
                self.fill(*command, code=1)
                self.shop.busy = 99999
                self.fill(*command, "--rebuy", "--minutes", "0.0001", code=2)
                self.shop.busy = 0
                out = self.fill(*command, "--rebuy", code=1)  # "the same command again", as the message says
                self.assertEqual((out["charged_credits"], out["of_which_ordered_earlier"], len(self.shop.batches)), (100, 100, count + 1))
        self.shop.results = {account: {"profile": {"platform": "douyin", "name": "某人"}, "recent_posts": [{"url": link}]}}
        for _ in range(3):  # once more after the user has heard of it, and then it is there
            self.fill("--account", account, "--rebuy", "--max-credits", "100")
        self.assertEqual(len(self.shop.batches), 5)

    def test_two_names_of_one_video_are_no_reason_to_refuse_it(self):
        old, new = "https://www.bilibili.com/video/av170001", "https://www.bilibili.com/video/BV17x411w7KC"
        self.shop.canonical = {old + "/": new, old + "/?p=2": new}
        self.shop.results = {old + "/": {"url": new}}
        row = self.fill(old, "--max-credits", "800")["items"][0]
        self.assertEqual(row["status"], "filled")
        self.assertEqual(self.fill(new, "--max-credits", "800")["nothing_missing"], 1)  # known under both
        self.assertEqual(self.run_cli("quote", old + "?p=2")["not_possible"][0]["reason"], "unsupported")
        self.assertEqual(len(self.shop.batches), 1)

    def test_a_bought_text_comes_back_and_free_files_still_arrive(self):
        self.shop.results = {SPH: {"text": "买来的完整说明。\n\n第二段。", "title": None}}
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        place = self.library / row["path"]
        self.shop.other.update({API: lambda: preview(), "finder.video.qq.com": lambda: picture()})
        self.save(SPH, "--retry", code=None)
        body, meta = self.item(row)
        self.assertTrue(meta["cover"] and (place / meta["cover"]).is_file())
        self.assertIn("第二段。", body)
        self.assertIn(SAID, body)
        self.assertEqual(meta["missing"], ["video:unavailable"])
        for command in (("save", SPH), ("fill", SPH, "--max-credits", "1290")):  # both ways bring a deleted text back
            (place / "content.md").unlink()
            self.fill(ANSWER, "--max-credits", "60")  # not asked for, not touched
            self.assertFalse((place / "content.md").exists())
            self.assertEqual(self.run_cli("quote", SPH, "--text-only")["nothing_missing"], 1)
            self.run_cli(*command, code=None)
            self.assertIn("第二段。", (place / "content.md").read_text(encoding="utf-8"))
            self.assertIn(SAID, (place / "content.md").read_text(encoding="utf-8"))
        with patch.object(paid, "keep", side_effect=OSError(13, "Permission denied")):
            (place / "content.md").unlink()
            self.assertEqual(self.fill(SPH, "--max-credits", "1290", code=1)["items"][0]["reason"], "write_failed")
        self.assertEqual(self.fill(SPH, "--max-credits", "1290")["items"][0]["restored"], True)
        for path in (self.library / "orders").iterdir():  # the user tidies up. What is there stays
            path.unlink()
        self.save(SPH, "--retry", code=None)
        self.assertIn("第二段。", (place / "content.md").read_text(encoding="utf-8"))
        self.assertEqual(self.charged(), 650)

    def test_every_name_of_a_work_is_known_after_the_first_purchase(self):
        long = "https://mp.weixin.qq.com/s?__biz=MzA3MDM3NjE5NQ==&mid=2650000001&idx=1&sn=0123456789abcdef0123456789abcdef"
        old, new = "https://www.bilibili.com/video/av170001", "https://www.bilibili.com/video/BV17x411w7KC"
        for number, (first, second) in enumerate(((long, SHORT_CANONICAL), (new, old))):
            self.shop.results = {second: {"url": first}, second + "/": {"url": first}}
            self.fill(first, "--text-only", "--max-credits", "800")
            for count in (1, 0):  # the second name is paid for once, because nobody could know, and never again
                out = self.fill(second, "--with-transcript", "--max-credits", "2000")
                self.assertEqual(bool(out["charged_credits"]), bool(count))
            self.assertEqual(len(self.shop.batches), 2 * number + 2)
        self.assertEqual(self.run_cli("status")["works"], 2)

    def test_a_link_the_service_reads_differently_is_refused_while_that_is_free(self):
        for link, other in ((SPH, "https://weixin.qq.com/sph/OtherCard"), ("https://www.kuaishou.com/short-video/3x9n9td8cgjbr2e", "https://www.kuaishou.com/short-video/3xother00000000")):
            self.shop.canonical = {link: other}
            self.assertIn("另一条", self.run_cli("quote", link)["not_possible"][0]["message"])

    def test_a_fuller_card_is_not_pushed_out_later_either(self):
        text = "这是作者写的完整说明。\n\n还有第二段，讲水温。"
        self.shop.other[API] = lambda: preview(coverUrl=None, description=text)
        self.save(SPH)
        self.shop.results = {SPH: {"text": "这是作者写的完整说明。", "title": None}}
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.save(SPH, "--retry", code=None)
        self.assertIn("还有第二段，讲水温。", self.item(row)[0])
        self.assertIn(SAID, self.item(row)[0])

    def test_a_text_that_icloud_keeps_elsewhere_is_not_missing(self):
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        path = self.library / row["path"] / "content.md"
        path.rename(path.with_name(".content.md.icloud"))
        self.fill(SPH, "--max-credits", "1290")
        self.save(SPH, "--retry", code=None)
        self.assertFalse(path.exists())
        self.library = self.root / "second"  # a card that was moved away before its text was bought
        path = self.library / self.save(SPH)["items"][0]["path"] / "content.md"
        path.rename(path.with_name(".content.md.icloud"))
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.assertIn("完整的说明文字", (path.parent / row["bought_text"]).read_text(encoding="utf-8"))

    def test_a_bought_text_that_is_cut_short_is_still_better_than_a_preview(self):
        self.shop.results = {SPH: {"text": "买来的说明，后面还有。\n\n第二段。", "title": None, "text_truncated": True}}
        row = self.fill(SPH, "--max-credits", "1290")["items"][0]
        self.assertIn("text:only_the_beginning", row["missing"])
        self.save(SPH, "--retry", code=None)
        self.assertIn("第二段。", self.item(row)[0])

    def test_a_transcript_that_only_content_md_still_holds_gets_its_file_back(self):
        row = self.save(SPH)["items"][0]
        library = Library(self.library)
        library.scan()
        save.add_words(library, row["path"], "很长的旧文字稿。" * 40, {"source": "whisper", "videos": 1, "partial": "timeout"})
        (self.library / row["path"] / "transcript.txt").unlink()
        filled = self.fill(SPH, "--max-credits", "1290")["items"][0]
        texts = self.texts(filled)
        self.assertIn("很长的旧文字稿。" * 40, texts[filled["earlier_transcript"]])
        self.assertIn(SAID, texts["transcript-2.txt"])

    def test_the_order_decides_what_was_paid_not_its_rows(self):
        links = [VIDEO.format(number) for number in range(1, 4)]
        real, plain = self.shop.answer, self.shop.jobs
        self.shop.jobs = lambda sent: [{**job, "result": None} if job["target"] == links[1] else job for job in plain(sent)]

        def answer(path, *rest):  # one job is left out, and no row names a price
            found = real(path, *rest)
            if path.startswith("/v1/batches/bat_"):
                reply = json.loads(found.read())
                reply["batch"]["total"] = 2
                reply["items"] = [{name: value for name, value in job.items() if name != "charged_credits"} for job in reply["items"][:2]]
                found = data(reply)
            return found
        self.shop.answer = answer
        out = self.fill(*links, "--max-credits", "9999")
        self.assertEqual((out["charged_credits"], out["counts"]), (300, {"filled": 1, "failed": 1}))
        self.assertNotIn("没有扣积分", str(out))
        again = self.fill(*links, "--max-credits", "9999")
        self.assertEqual((again["nothing_missing"], [row["reason"] for row in again["not_possible"]]), (1, ["paid_already"] * 2))
        self.assertEqual(len(self.shop.batches), 1)

    def test_an_order_without_a_readable_charge_is_no_order_to_pass_over(self):
        with patch.object(paid, "close"):  # stopped after the report, before the books were closed
            self.fill(SPH, "--max-credits", "1290")
        path = next(path for path in (self.library / "orders").glob("*.json") if ".results." not in path.name)
        for charge in ("null", '"590"'):
            good = path.read_text(encoding="utf-8")
            path.write_text(good.replace('"charged": 590', f'"charged": {charge}'), encoding="utf-8")
            self.assertEqual(self.fill(ANSWER, "--max-credits", "60", code=2)["error"], "order_unknown")
            self.assertIn(path.name, self.run_cli("status")["open_orders"])
            path.write_text(good, encoding="utf-8")
        self.assertEqual(len(self.shop.batches), 1)


class Account(Paid):
    TARGET = "https://www.douyin.com/user/MS4wLjABAAAAabc"

    def setUp(self):
        super().setUp()
        posts = [{"url": VIDEO.format(number), "title": f"第 {number} 课\nhttps://ad.example.com #咖啡"} for number in range(1, 4)]
        self.shop.results = {self.TARGET: {"profile": {"platform": "douyin", "name": "咖啡 实验室/<x>"}, "recent_posts": [
            *posts, posts[0], {"url": "https://channels.weixin.qq.com/web/pages/feed?eid=1", "title": "别处"}, {"url": "not a link"}]}}

    def test_list_is_bought_once_and_feeds_the_free_way(self):
        out = self.fill("--account", self.TARGET, "--posts", "10", "--max-credits", "100")
        found = out["lists"][0]
        self.assertEqual((out["charged_credits"], found["credits"]), (100, 100))
        text = Path(found["list"]).read_text(encoding="utf-8")
        self.assertEqual((found["posts"], found["free_to_save"], found["platform"]), (4, 3, "douyin"))
        self.assertTrue(text.startswith("# collection: 咖啡 实验室"))
        self.assertNotIn("ad.example.com #", text.replace("ad.example.com #咖啡", ""))
        self.assertIn("save --from", str(out["next"]))
        plan = self.save("--from", found["list"], "--preview")
        self.assertEqual((plan["counts"]["links"], plan["counts"]["to_do"]), (4, 3))
        again = self.fill("--account", self.TARGET, "--posts", "10", "--max-credits", "100")
        self.assertTrue(again["lists"][0]["bought_before"])
        self.assertEqual(again["charged_credits"], 0)
        self.assertEqual(len(self.shop.sent()), 1)
        self.fill("--account", self.TARGET, "--posts", "20", "--max-credits", "100")
        self.assertEqual(len(self.shop.sent()), 2)

    def test_a_list_whose_links_do_not_open_for_free_says_so_before_the_user_pays(self):
        account = "https://www.xiaohongshu.com/user/profile/5a73c5fa4eacab4c4ccc9778"
        self.shop.results[account] = {"profile": {"platform": "xiaohongshu", "name": "咖啡"}, "recent_posts": [
            {"url": f"https://www.xiaohongshu.com/explore/66f0c0de000000001a0123a{number}", "title": "一"} for number in range(3)]}
        asked = self.run_cli("quote", "--account", account)
        self.assertFalse(asked["to_buy"][0]["links_free_to_save"])
        self.assertIn("免费打不开", str(asked["next"]))
        out = self.fill("--account", account, "--max-credits", "100")
        self.assertEqual((out["lists"][0]["posts"], out["lists"][0]["free_to_save"]), (3, 0))
        self.assertNotIn("save --from", str(out["next"]))
        self.assertIn("quote --from", str(out["next"]))
        asked = self.run_cli("quote", "--account", self.TARGET)
        self.assertTrue(asked["to_buy"][0]["links_free_to_save"])
        self.assertNotIn("免费打不开", str(asked["next"]))

    def test_an_empty_or_lost_list_is_told_with_its_price_and_not_bought_again(self):
        self.shop.results = {self.TARGET: {"profile": {"platform": "douyin", "name": "某人"}, "recent_posts": []}}
        for reason in ("no_posts", "result_gone"):
            out = self.fill("--account", self.TARGET, "--max-credits", "100", code=1)
            self.assertEqual((out["charged_credits"], out["lists"][0]["reason"]), (100, reason))
            self.assertNotIn("没有扣", str(out))
            self.assertEqual(self.fill("--account", self.TARGET, "--max-credits", "100", code=1)["charged_credits"], 0)
            self.library, self.shop.results = self.root / "second", {}
        self.assertEqual(len(self.shop.sent()), 2)
        self.shop.results = {self.TARGET: {"profile": {"platform": "douyin", "name": "某人"}, "recent_posts": [{"url": VIDEO.format(1)}]}}
        self.assertEqual(self.fill("--account", self.TARGET, "--rebuy", "--max-credits", "100")["lists"][0]["posts"], 1)

    def test_a_list_is_found_again_after_the_library_moved(self):
        self.fill("--account", self.TARGET, "--max-credits", "100")
        self.library = self.library.rename(self.root / "moved")
        out = self.fill("--account", self.TARGET, "--max-credits", "100")
        self.assertEqual((out["charged_credits"], Path(out["lists"][0]["list"]).parent), (0, self.root / "moved" / "lists"))
        self.assertTrue(Path(out["lists"][0]["list"]).is_file())
        Path(out["lists"][0]["list"]).unlink()  # binned within the day: written again from the answer in orders/
        out = self.fill("--account", self.TARGET, "--max-credits", "100")
        self.assertEqual((out["charged_credits"], out["lists"][0]["posts"], len(self.shop.batches)), (0, 4, 1))
        self.assertIn(VIDEO.format(1), Path(out["lists"][0]["list"]).read_text(encoding="utf-8"))

    def test_a_list_leaves_neither_tokens_nor_signed_addresses_behind(self):
        self.shop.results[self.TARGET]["profile"]["avatar"] = "https://p3.example.com/a.jpg?x-signature=SIGNED_1"
        self.shop.results[self.TARGET]["recent_posts"][0].update(cover_url="https://p3.example.com/c.jpg?x-signature=SIGNED_2", url=VIDEO.format(1) + "?chksm=KEEP_1")
        self.shop.results["www.douyin.com/user/MS4wLjABAAAAabc?token=PRIVATE_1"] = self.shop.results[self.TARGET]
        out = self.fill("--account", "www.douyin.com/user/MS4wLjABAAAAabc?token=PRIVATE_1", "--max-credits", "100")
        for path in (self.library / "orders").iterdir():
            self.assertNotRegex(path.read_text(encoding="utf-8"), "SIGNED_|PRIVATE_1")
        self.assertIn("KEEP_1", Path(out["lists"][0]["list"]).read_text(encoding="utf-8"))

    def test_wechat_account_is_found_through_one_of_its_articles(self):
        html = article_html().replace("</body>", "<script>var user_name = \"gh_82c41ca1b2c3\";</script></body>")
        self.shop.other[SHORT_CANONICAL] = lambda: page(html)
        self.run_cli("quote", "--account", SHORT_CANONICAL, "--posts", "30")
        sent = self.shop.sent("/v1/quote")[0][2]
        self.assertEqual((sent["targets"], sent["history_only"], sent["limit"]), (["wechat_mp:gh_82c41ca1b2c3"], True, 30))

    def test_nameless_wechat_list_takes_the_name_from_the_article(self):
        html = article_html().replace("</body>", "<script>var user_name = \"gh_82c41ca1b2c3\";</script></body>")
        self.shop.other[SHORT_CANONICAL] = lambda: page(html)
        self.shop.results["wechat_mp:gh_82c41ca1b2c3"] = {"profile": {"platform": "wechat_mp", "id": "gh_82c41ca1b2c3"}, "recent_posts": [
            {"url": "http://mp.weixin.qq.com/s?__biz=MzI1MjIzNzc3OA==&mid=2247493565&idx=1&sn=adc257dd32a2956644d88c7cffe162b4&chksm=e821f148d3424200", "title": "一"}]}
        found = self.fill("--account", SHORT_CANONICAL, "--max-credits", "100")["lists"][0]
        from content_archive import article
        self.assertEqual(found["account"], article.extract_page(html).account_name)
        self.assertNotEqual(found["account"], "账号")
        self.assertIn("chksm=", Path(found["list"]).read_text(encoding="utf-8"))
        self.assertEqual((found["platform"], found["free_to_save"]), ("wechat", 1))

    def test_account_that_gives_nothing(self):
        self.shop.failing = {self.TARGET: "not_found"}
        for _ in range(2):  # what cost nothing may be tried again
            out = self.fill("--account", self.TARGET, "--max-credits", "100", code=1)
            self.assertEqual((out["lists"][0]["reason"], out["charged_credits"]), ("not_found", 0))
        self.assertEqual(len(self.shop.sent()), 2)
        self.assertEqual(self.run_cli("quote", "--account", "https://www.douyin.com/user/bad", code=2)["error"], "wrong_link_type")


class Hints(Paid):
    def test_offer_only_where_the_free_way_ended(self):
        self.shop.other["zhihu.com"] = lambda: Answer(b"", status=403)
        out = self.save(ANSWER, code=None)
        self.assertRegex(str(out["next"]), "免费读不到正文.*不要主动推荐付费")  # what is missing is said, what to buy only when asked
        self.assertNotRegex(str(out["next"]), "积分|试用|socialbatchapi")
        self.shop.other[SHORT_CANONICAL] = lambda: page(article_html())
        self.assertNotIn("quote", str(self.save(SHORT_CANONICAL, "--media", "none").get("next")))
        self.assertFalse([row for row in self.shop.seen if paid.HOST in row[0]])

    def test_a_platform_that_wants_a_pause_is_no_reason_to_pay(self):
        self.shop.other[SHORT_CANONICAL] = lambda: Answer(b"", status=429)
        out = self.save(SHORT_CANONICAL, "--media", "none", code=None)
        self.assertEqual(out["counts"], {"links": 1, "remaining": 1})
        self.assertEqual(out["again"], "later")
        self.assertNotIn("quote", str(out["next"]))
