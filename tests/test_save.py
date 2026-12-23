"""Whole runs: first save, repeated runs, gaps, refusals, interruptions. Contents are invented, nothing goes online."""
import json
import unittest
from unittest.mock import patch

from content_archive import save
from content_archive.library import Library

from .test_article import SHORT_ID, article_html
from .wire import (DOUYIN, DOUYIN_MEDIA, MP4, PNG, X, ArchiveCase, clip, data, douyin, moved, online, page, picture, router, x_answer, x_status)

GONE = router({"item_list": [], "filter_list": [{"aweme_id": "7000000000000000001"}]})
NOTE = "64b8f0a1000000001203e0ab"


def works(count):
    return [f"https://www.douyin.com/video/70000000000000000{n:02d}" for n in range(1, count + 1)]


def any_douyin(count):
    return {**{f"share/video/70000000000000000{n:02d}/": douyin(f"70000000000000000{n:02d}") for n in range(1, count + 1)}, **DOUYIN_MEDIA}


class FirstRunTests(ArchiveCase):
    def test_text_pictures_and_video_land_in_one_folder_per_work(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA, "fxtwitter": x_answer(x_status()), "pbs.twimg.com": picture()})
        out = self.save(DOUYIN, X)
        self.assertEqual(out["counts"], {"links": 2, "saved": 2})
        text, facts = self.item(out["items"][0])
        self.assertEqual(self.files(out["items"][0]), ["content.md", "cover.png", "metadata.json", "video.mp4"])
        self.assertEqual((self.library / out["items"][0]["path"] / "video.mp4").read_bytes(), MP4)
        self.assertIn('title: "一条测试视频"', text)
        self.assertIn("[![封面](cover.png)](video.mp4)", text)
        self.assertEqual((facts["keys"], facts["missing"]), (["douyin:7000000000000000001"], []))
        text, _ = self.item(out["items"][1])
        self.assertIn("![](images/001.png)", text)
        index = (self.library / "index.md").read_text(encoding="utf-8")
        self.assertIn("## 抖音（1）", index)
        self.assertIn(f"[一条测试视频]({out['items'][0]['path']}/content.md) | 视频 |", index)
        self.assertEqual([row["platform"] for row in json.loads((self.library / "index.json").read_text(encoding="utf-8"))["items"]], ["x", "douyin"])

    def test_no_signature_or_sharer_reaches_the_disk_or_the_report(self):
        online(self, {"v.douyin.com": moved("https://www.iesdouyin.com/share/video/7000000000000000001/?sec_uid=SECRET"), "iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        out = self.save("https://v.douyin.com/iABC/?token=SECRET", "https://www.douyin.com/user/SECRET?token=SECRET")
        self.assertEqual(out["counts"], {"links": 2, "saved": 1, "unsupported": 1})
        self.assertNotIn("token", json.dumps(out) + self.progress.getvalue())
        for path in self.library.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".json"}:
                self.assertNotRegex(path.read_text(encoding="utf-8"), "token|sign=|sec_uid", path.name)

    def test_light_saves_say_what_they_left_out(self):
        wire = online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        row = self.save(DOUYIN, "--media", "none")["items"][0]
        text, facts = self.item(row)
        self.assertEqual((len(wire.seen), row["status"], self.files(row)), (1, "saved", ["content.md", "metadata.json"]))
        self.assertIn("（视频没有存在本地，见来源链接。）", text)
        self.assertEqual(facts["videos"][0]["missing"], "not_requested")
        # Asking for more later fetches exactly that.
        self.assertEqual(self.save(DOUYIN, "--media", "images")["counts"], {"links": 1, "existing": 1})
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "saved": 1})
        self.assertIn("(video.mp4)", self.item(row)[0])

    def test_an_article_keeps_its_picture_places_and_says_what_it_cannot_store(self):
        body = ('<p>这是一段足够长的正文内容，用来通过最短正文门槛的检查，避免被当作摘要。</p><p><img data-src="https://mmbiz.qpic.cn/a/640?wx_fmt=png&amp;tp=x"></p>'
                '<p>图后面的字</p><iframe class="video_iframe" data-mpvid="wxv_123"></iframe>')
        online(self, {"mp.weixin.qq.com": page(article_html(body=body)), "mmbiz.qpic.cn": picture()})
        row = self.save(f"https://mp.weixin.qq.com/s/{SHORT_ID}")["items"][0]
        text, facts = self.item(row)
        self.assertEqual((row["status"], row["limits"], facts["author"]), ("saved", ["video:embedded"], "测试公众号"))
        self.assertLess(text.index("](images/001.png)"), text.index("图后面的字"))
        self.assertIn('not_saved: ["video:embedded"]', text)


class RepeatedRunTests(ArchiveCase):
    def test_a_stored_work_is_never_requested_again(self):
        wire = online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        self.save(DOUYIN)
        before = len(wire.seen)
        out = self.save(DOUYIN, DOUYIN + "?again=1", DOUYIN.replace("video", "note"))
        self.assertEqual((out["counts"], len(wire.seen)), ({"links": 3, "existing": 1, "repeated": 2}, before))
        self.assertNotIn("items", out)

    def test_a_long_list_continues_where_the_last_run_ended(self):
        wire = online(self, any_douyin(5))
        first = self.save(*works(5), "--limit", "2")
        self.assertEqual(first["counts"], {"links": 5, "saved": 2, "remaining": 3})
        self.assertEqual(first["again"], "now")
        self.assertIn("还有 3 条没轮到", first["next"][0])
        self.assertEqual(self.save(*works(5), "--limit", "2")["counts"], {"links": 5, "existing": 2, "saved": 2, "remaining": 1})
        last = self.save(*works(5), "--limit", "2")
        self.assertEqual((last["counts"], "again" in last), ({"links": 5, "existing": 4, "saved": 1}, False))
        self.assertEqual(sum("/share/video/" in url for url in wire.urls), 5)
        self.assertEqual(len(list((self.library / "runs").iterdir())), 3)

    def test_the_time_limit_starts_nothing_new(self):
        online(self, any_douyin(2))
        with patch.object(save.time, "monotonic", side_effect=iter(range(0, 10 ** 6, 70))):  # 70 seconds pass with every look at the clock
            out = self.save(*works(2), "--minutes", "3")
        self.assertEqual(out["counts"], {"links": 2, "saved": 1, "remaining": 1})

    def test_only_the_missing_picture_is_fetched_again(self):
        answers = {"iesdouyin.com": douyin(images=[{"url_list": [f"https://p3.douyinpic.com/{n}.png"]} for n in (1, 2)]), "/1.png": picture(), "/2.png": ConnectionResetError()}
        wire = online(self, answers)
        row = self.save(DOUYIN)["items"][0]
        self.assertEqual((row["status"], row["missing"]), ("incomplete", ["images:1:network_error"]))
        self.assertIn("](https://p3.douyinpic.com/2.png)", self.item(row)[0])  # the reader still finds the picture
        wire.answers["/2.png"] = [picture()]
        wire.seen.clear()
        self.assertEqual(self.save(DOUYIN)["items"][0]["status"], "saved")
        self.assertEqual([url[-6:] for url in wire.urls], ["00001/", "/2.png"])
        text, facts = self.item(row)
        self.assertIn("](images/002.png)", text)
        self.assertEqual((facts["missing"], "tries" in facts, "not_saved" in text), ([], False, False))

    def test_a_gap_that_never_closes_is_given_up_until_asked(self):
        wire = online(self, {"iesdouyin.com": douyin(images=[{"url_list": ["https://p3.douyinpic.com/1.png"]}]), "/1.png": page("", status=503)})
        runs = []
        for _ in range(5):
            wire.seen.clear()
            self.save(DOUYIN)
            runs.append(bool(wire.seen))
        self.assertEqual(runs, [True, True, True, False, False])
        self.save(DOUYIN, "--retry")
        self.assertTrue(wire.seen)

    def test_a_too_large_video_waits_for_a_higher_limit(self):
        huge = lambda: clip(Content_Length=str(700 * 1024 ** 2))
        wire = online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA, "douyinvod.com": huge})
        out = self.save(DOUYIN)
        self.assertEqual(out["items"][0]["missing"], ["videos:1:video_too_large"])
        self.assertIn("--max-video", " ".join(out["next"]))
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "existing": 1})
        wire.answers["douyinvod.com"] = [clip()]
        self.assertEqual(self.save(DOUYIN, "--max-video", "900")["counts"], {"links": 1, "saved": 1})

    def test_the_users_own_words_are_never_overwritten(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        row = self.save(DOUYIN, "--media", "none")["items"][0]
        path = self.library / row["path"] / "content.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n我的笔记\n", encoding="utf-8")
        mine = path.read_bytes()
        for _ in range(2):
            row = self.save(DOUYIN)["items"][0] if _ == 0 else row
            self.assertEqual(path.read_bytes(), mine)
        self.assertTrue(row["content_kept"])
        self.assertIn("video.mp4", self.files(row))
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "existing": 1})

    def test_a_text_the_user_deleted_comes_back(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        row = self.save(DOUYIN)["items"][0]
        (self.library / row["path"] / "content.md").unlink()
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "saved": 1})
        self.assertIn("一条测试视频", self.item(row)[0])
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "existing": 1})


class IdentityTests(ArchiveCase):
    def test_two_names_of_one_work_make_one_folder(self):
        wire = online(self, {"v.douyin.com": moved("https://www.iesdouyin.com/share/video/7000000000000000001/"), "iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        self.save(DOUYIN)
        wire.seen.clear()
        short = "https://v.douyin.com/iABC/"
        self.assertEqual((self.save(short)["counts"], len(wire.seen)), ({"links": 1, "existing": 1}, 1))
        self.assertEqual((self.save(short)["counts"], len(wire.seen)), ({"links": 1, "existing": 1}, 1))  # the short link is known now
        self.assertEqual(len(list((self.library / "items/douyin").iterdir())), 1)

    def test_any_post_of_a_stored_thread_is_already_there(self):
        rows = [x_status("1000000001", media=None), x_status("1000000002", media=None)]
        wire = online(self, {"fxtwitter": x_answer(*rows, wanted="1000000001")})
        self.save("https://x.com/someone/status/1000000001")
        self.assertEqual(self.save("https://x.com/someone/status/1000000002")["counts"], {"links": 1, "existing": 1})
        self.assertEqual(len(wire.seen), 1)

    def test_a_short_and_a_long_article_link_are_one_article(self):
        online(self, {"mp.weixin.qq.com": page(article_html()), "mmbiz.qpic.cn": picture()})
        self.save(f"https://mp.weixin.qq.com/s/{SHORT_ID}")
        out = self.save("https://mp.weixin.qq.com/s?__biz=MzA3MDM3NjE5NQ==&mid=2650000001&idx=1&sn=0123456789abcdef0123456789abcdef")
        self.assertEqual(out["counts"], {"links": 1, "existing": 1})

    def test_collections_come_from_the_list_and_add_up(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        links = self.root / "links.txt"
        links.write_text(f"# collection: 抖音收藏\n{DOUYIN}\n", encoding="utf-8")
        self.assertEqual(self.save("--from", str(links))["collection"], "抖音收藏")
        self.save(DOUYIN, "--collection", "灵感")
        self.assertEqual(Library(self.library).rows()[0]["collections"], ["抖音收藏", "灵感"])


class RefusalTests(ArchiveCase):
    def test_a_deleted_work_is_remembered_and_asked_for_only_on_request(self):
        wire = online(self, {"iesdouyin.com": GONE})
        self.assertEqual(self.save(DOUYIN, code=1)["items"][0]["reason"], "not_found")
        self.assertIn("## 打不开的链接", (self.library / "index.md").read_text(encoding="utf-8"))
        self.assertEqual((self.save(DOUYIN, code=1)["counts"], len(wire.seen)), ({"links": 1, "unavailable": 1}, 1))
        wire.answers.update({"iesdouyin.com": [douyin()], **{key: [value] for key, value in DOUYIN_MEDIA.items()}})
        self.assertEqual(self.save(DOUYIN, "--retry")["counts"], {"links": 1, "saved": 1})
        self.assertNotIn("打不开", (self.library / "index.md").read_text(encoding="utf-8"))

    def test_a_note_with_a_fresh_token_gets_a_new_chance(self):
        wire = online(self, {"/discovery/item/": page("<script>window.__INITIAL_STATE__={}</script>")})
        link = f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token="
        self.save(link + "OLD", code=1)
        self.save(link + "OLD", code=1)
        self.assertEqual(len(wire.seen), 1)
        self.save(link + "NEW", code=1)
        self.assertEqual(len(wire.seen), 2)
        out = self.save(f"https://www.xiaohongshu.com/explore/{NOTE}", code=1)
        self.assertEqual((out["items"][0]["reason"], len(wire.seen)), ("share_link_needed", 2))

    def test_a_link_that_keeps_failing_is_dropped_after_three_runs(self):
        wire = online(self, {"iesdouyin.com": page("<html>changed</html>")})
        for _ in range(5):
            self.save(DOUYIN, code=1)
        self.assertEqual(len(wire.seen), 3)

    def test_a_lost_connection_is_repeated_and_never_held_against_the_link(self):
        wire = online(self, {"iesdouyin.com": [ConnectionResetError(), douyin()], **DOUYIN_MEDIA})
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "saved": 1})
        wire.answers["share/video/7000000000000000002/"] = wire.answers.pop("iesdouyin.com") and [ConnectionResetError()]
        for _ in range(4):
            self.assertEqual(self.save(works(2)[1], code=1)["items"][0]["status"], "failed")
        self.assertEqual(json.loads((self.library / "unavailable.json").read_text(encoding="utf-8")), {})

    def test_a_platform_that_refuses_rests_while_the_others_go_on(self):
        wall = page('<script src="https://x/waf-jschallenge/a.js"></script>')
        wire = online(self, {"iesdouyin.com": wall, "fxtwitter": x_answer(x_status(media=None))})
        out = self.save(*works(5), X)
        self.assertEqual(out["counts"], {"links": 6, "remaining": 5, "saved": 1})
        self.assertEqual((sum("iesdouyin" in url for url in wire.urls), out["again"]), (2, "later"))
        self.assertRegex(" ".join(out["next"]), r"抖音这会儿不放行或连不上，还有 5 条。\d\d:\d\d 以后")
        # Running the same command at once leaves the platform in peace. Later, or on request, it is asked again.
        wire.seen.clear()
        self.assertEqual((self.save(*works(5), X)["again"], wire.seen), ("later", []))
        del wire.answers["iesdouyin.com"]
        wire.answers.update({key: [value] for key, value in any_douyin(5).items()})
        with patch.object(save, "now", side_effect=lambda later=None: "2099-01-01T00:00:00Z"):
            self.assertEqual(self.save(*works(5), "--limit", "1")["counts"]["saved"], 1)
        self.assertEqual(self.save(*works(5))["counts"], {"links": 5, "existing": 1, "saved": 4})

    def test_one_wall_at_the_end_of_the_list_still_asks_for_a_later_run(self):
        wire = online(self, {**any_douyin(1), "share/video/7000000000000000002/": page('<script src="https://x/waf-jschallenge/a.js"></script>')})
        out = self.save(*works(2))
        self.assertEqual((out["counts"], out["again"]), ({"links": 2, "saved": 1, "remaining": 1}, "later"))
        wire.seen.clear()
        self.assertEqual((self.save(*works(2))["again"], wire.seen), ("later", []))

    def test_a_link_that_meets_a_wall_while_others_pass_is_given_up_in_the_end(self):
        odd = f"https://mp.weixin.qq.com/s/{SHORT_ID[::-1]}"
        verify = page("<title>环境异常</title><p>完成验证后即可继续访问</p>")
        fine = [f"https://mp.weixin.qq.com/s/{SHORT_ID}{n}" for n in range(9)]
        wire = online(self, {SHORT_ID[::-1]: verify, "mp.weixin.qq.com": lambda: page(article_html(with_meta=False, body="<p>" + "字" * 40 + "</p>"))})
        for number in range(5):
            out = self.save(odd, fine[number], "--media", "none")
            self.assertNotIn("again", out)
        self.assertEqual(sum(SHORT_ID[::-1] in url for url in wire.urls), 3)

    def test_a_changed_page_asks_for_an_update_and_not_for_patience(self):
        wire = online(self, {"iesdouyin.com": page("<html>changed</html>")})
        out = self.save(*works(9), code=0)
        self.assertEqual((out["counts"], len(wire.seen), "again" in out), ({"links": 9, "failed": 3, "remaining": 6}, 3, False))
        self.assertIn("改版", " ".join(out["next"]))

    def test_an_unreachable_platform_does_not_hold_up_the_list(self):
        posts = [f"https://x.com/a/status/10000000{n:02d}" for n in range(9)]
        wire = online(self, {"fxtwitter": ConnectionRefusedError(), **any_douyin(2)})
        out = self.save(*posts, *works(2), "--limit", "6")
        self.assertEqual((out["counts"], out["again"]), ({"links": 11, "failed": 3, "remaining": 6, "saved": 2}, "later"))
        self.assertEqual(sum("fxtwitter" in url for url in wire.urls), 6)  # three posts, each with one more try

    def test_what_is_stored_stays_when_the_original_disappears(self):
        wire = online(self, {"iesdouyin.com": [douyin(), GONE], **DOUYIN_MEDIA, "douyinvod.com": page("", status=503)})
        row = self.save(DOUYIN)["items"][0]
        self.assertEqual(row["missing"], ["videos:1:http_error"])
        self.save(DOUYIN, code=1)
        before = len(wire.seen)
        self.assertEqual((self.save(DOUYIN)["counts"], len(wire.seen)), ({"links": 1, "existing": 1}, before))
        self.assertIn("一条测试视频", self.item(row)[0])
        self.assertNotIn("打不开", (self.library / "index.md").read_text(encoding="utf-8"))

    def test_an_odd_answer_costs_one_work(self):
        online(self, {**any_douyin(2), "fxtwitter": x_answer(x_status(media=None))})
        with patch.object(save.READERS["douyin"], "read", side_effect=KeyError("SECRET")):
            out = self.save(DOUYIN, X)
        self.assertEqual([row["status"] for row in out["items"]], ["failed", "saved"])
        self.assertNotIn("SECRET", json.dumps(out))

    def test_a_nearly_full_disk_stops_the_run_before_it_starts_a_work(self):
        wire = online(self, any_douyin(2))
        with patch.object(save.shutil, "disk_usage") as usage:
            usage.return_value.free = 10 ** 6
            out = self.save(*works(2))
        self.assertEqual((out["counts"], wire.seen), ({"links": 2, "remaining": 2}, []))
        self.assertIn("磁盘", out["next"][0])


class InterruptionTests(ArchiveCase):
    def test_the_text_survives_and_the_next_run_completes_it(self):
        wire = online(self, {**any_douyin(2), "douyinvod.com": KeyboardInterrupt()})
        out = self.save(*works(2), code=130)
        self.assertEqual(out["error"], "interrupted")
        row = Library(self.library).rows()[0]
        self.assertIn("一条测试视频", (self.library / row["path"] / "content.md").read_text(encoding="utf-8"))
        self.assertEqual((row["missing"], row["videos"]), (["videos:1:interrupted"], 0))
        record = json.loads(next((self.library / "runs").iterdir()).read_text(encoding="utf-8"))
        self.assertEqual([item["status"] for item in record["items"]], ["interrupted"])
        self.assertIn("一条测试视频", (self.library / "index.md").read_text(encoding="utf-8"))
        wire.answers["douyinvod.com"] = [clip]
        self.assertEqual(self.save(*works(2))["counts"], {"links": 2, "saved": 2})
        self.assertEqual(len(list((self.library / "items/douyin").iterdir())), 2)

    def test_a_second_writer_is_turned_away(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        self.save(DOUYIN)
        with Library(self.library).locked():
            self.assertEqual(self.save(DOUYIN, code=2)["error"], "busy")
        self.assertEqual(self.save(DOUYIN)["counts"], {"links": 1, "existing": 1})


if __name__ == "__main__":
    unittest.main()
