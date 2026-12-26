"""Public single works only. Fixtures mimic the response shapes without real people or tokens."""

import json

from content_archive.files import SaveError
from content_archive.net import Session
from content_archive.readers import READERS, identify

from .wire import ArchiveCase, data, moved, online, page, picture

DAILY = "https://daily.zhihu.com/story/123"
ANSWER = "https://www.zhihu.com/question/456/answer/123"
COLUMN = "https://zhuanlan.zhihu.com/p/123"
SPH = "https://weixin.qq.com/sph/Card_39-x"
PREVIEW = "https://channels.weixin.qq.com/finder-preview/pages/sph?id=Card_39-x"
API = "channels.weixin.qq.com/finder-preview/api/feed/get_feed_info"


def entity(kind, row):
    state = {"initialState": {"entities": {kind: {"999": {"content": "推荐内容"}, "123": row}}}}
    return page('<script type="text/json" id="js-initialData">' + json.dumps(state) + '</script>')


def preview(status=201, **changes):
    feed = {"description": "一段介绍", "favCountFmt": "1.6万", "likeCount": 0, "likeCountFmt": "99",
            "commentCountFmt": "7", "createtime": 1750000000,
            "coverUrl": "https://finder.video.qq.com/photo?token=SECRET", **changes}
    return data({"errCode": 0, "data": {"errMsg": {"type": 0}, "feedInfo": feed, "authorInfo": {"nickname": "发布者"}}}, status=status)


class NewReaders(ArchiveCase):
    def read(self, url, responses):
        work = identify(url)
        reader = READERS[work.platform]
        online(self, responses)
        return reader.read(work, Session(reader.HOSTS))

    def rejects(self, url, responses, code):
        with self.assertRaises(SaveError) as exc:
            self.read(url, responses)
        self.assertEqual(exc.exception.code, code)
        self.assertNotIn("SECRET", str(exc.exception))

    def test_links_are_scoped_and_unambiguous(self):
        self.assertEqual(identify(DAILY + "?share=SECRET").key, "zhihu:daily-123")
        self.assertEqual(identify(COLUMN).key, "zhihu:article-123")
        self.assertEqual(identify(ANSWER).key, identify("https://m.zhihu.com/answer/123").key)
        self.assertEqual(identify(ANSWER + "?utm=SECRET").url, ANSWER)
        self.assertEqual(identify(PREVIEW + "&token=SECRET"), identify(SPH))
        self.assertEqual(identify(SPH).platform, "wechat_channels")
        self.assertEqual(identify("https://mp.weixin.qq.com/s/abcdefghijklmnopqrstuv").platform, "wechat")
        for url in ("https://www.zhihu.com/people/me", DAILY + "/extra", SPH + "/more", PREVIEW + "&id=x",
                    "https://channels.weixin.qq.com/web/pages/feed?id=secret", "https://other.weixin.qq.com/sph/abc"):
            with self.subTest(url=url), self.assertRaises(SaveError):
                identify(url)

    def test_daily_contents_only_and_localized_inline_pictures(self):
        html = ('<img src="https://pic.zhimg.com/avatar"><span class="author">作者甲，</span>'
                '<div class="content"><p>第一段</p><div><img src="//pic.zhimg.com/a?token=SECRET"></div>'
                '<script>不应保存</script><p><a href="https://example.org/?sig=SECRET">参考</a></p></div>'
                '<div class="view-more">更多推荐</div><span class="author">作者乙</span>'
                '<div class="content">第二段</div>')
        online(self, {"news/123": data({"id": 123, "body": html, "title": "日报测试"}),
                      "story-extra/123": data({"popularity": 7, "comments": 0}), "pic.zhimg.com/a?": picture()})
        row = self.save(DAILY)["items"][0]
        text, facts = self.item(row)
        self.assertEqual(facts["author"], "作者甲、作者乙")
        self.assertEqual(facts["metrics"], {"likes": 7, "comments": 0})
        self.assertLess(text.index("第一段"), text.index("images/001.png"))
        self.assertLess(text.index("images/001.png"), text.index("第二段"))
        for unwanted in ("更多推荐", "不应保存", "SECRET", "avatar"):
            self.assertNotIn(unwanted, text + json.dumps(facts))

    def test_daily_no_metrics_is_not_zero_and_missing_images_stay_missing(self):
        html = '<div class="content">可见正文<img src="https://pic.zhimg.com/img.jpg?token=SECRET"></div>'
        online(self, {"news/123": data({"id": 123, "body": html}), "story-extra/123": page("", status=404),
                      "pic.zhimg.com": page("", status=403)})
        row = self.run_cli_any("save", DAILY)["items"][0]
        text, facts = self.item(row)
        self.assertEqual((row["status"], facts.get("metrics", {})), ("incomplete", {}))
        self.assertTrue(facts["images"][0]["missing"])
        self.assertNotIn("SECRET", text + json.dumps(facts))

    def test_requested_answer_not_recommendation(self):
        content = ('<p>回答正文</p><noscript><img src="https://pic.zhimg.com/duplicate"></noscript>'
                   '<img data-original="//pic.zhimg.com/full" src="https://pic.zhimg.com/small">')
        row = {"id": 123, "question": {"id": 456, "title": "题目"}, "content": content, "author": {"name": "答主"},
               "voteupCount": 0, "commentCount": 2}
        post = self.read(ANSWER, {ANSWER: entity("answers", row)})
        self.assertEqual((post.title, post.author, post.metrics), ("题目", "答主", {"likes": 0, "comments": 2}))
        self.assertIn("回答正文", post.body)
        self.assertNotIn("推荐内容", post.body)
        self.assertEqual(post.images, ["https://pic.zhimg.com/full"])
        self.assertEqual(post.mirrors[post.images[0]], ["https://pic.zhimg.com/small"])

    def test_separate_column_and_question_bodies(self):
        for link, kind, field in [(COLUMN, "articles", "content"), ("https://www.zhihu.com/question/123", "questions", "detail")]:
            post = self.read(link, {link: entity(kind, {"id": "123", field: "<p>单条正文</p>"})})
            self.assertEqual(post.body, "单条正文")

    def test_no_success_without_the_requested_content(self):
        self.rejects(DAILY, {"news/": data({"id": 456, "body": "另一条"})}, "target_mismatch")
        self.rejects(DAILY, {"news/": data({"id": 123, "body": "<div>推荐</div>"})}, "not_available")
        self.rejects(ANSWER, {ANSWER: entity("answers", {"id": 444})}, "target_mismatch")
        self.rejects(ANSWER, {ANSWER: entity("answers", {"id": 123, "question": {"id": 111}})}, "target_mismatch")
        self.rejects(ANSWER, {ANSWER: entity("answers", {"excerpt": "只有摘要"})}, "not_available")
        self.rejects(COLUMN, {COLUMN: entity("articles", {"content": "节选", "isTruncated": True})}, "not_available")
        self.rejects(COLUMN, {COLUMN: page("安全验证")}, "blocked_or_verification")
        self.rejects(COLUMN, {COLUMN: page("SECRET", status=403)}, "login_required")  # waiting does not open it
        self.rejects(DAILY, {"news/": page("SECRET", status=403)}, "blocked_or_verification")

    def test_pages_for_members_only_do_not_put_the_daily_to_rest(self):
        wire = online(self, {ANSWER: page("", status=403), COLUMN: page("", status=403), "news/": data({"id": 123, "title": "日报", "body": '<div class="content"><p>正文内容</p></div>'}),
                             "story-extra": data({})})
        out = self.save(ANSWER, COLUMN, DAILY)
        self.assertEqual(out["counts"], {"links": 3, "failed": 2, "saved": 1})
        self.assertNotIn("不会去打扰", str(out["next"]))
        self.assertIn("quote", str(out["next"]))
        self.assertNotIn("多半是删了", str(out["next"]))
        self.assertTrue([url for url in wire.urls if "daily.zhihu.com" in url])

    def test_unsupported_attachments_are_missing_not_a_complete_save(self):
        body = '<p>仍有文字</p><img src="https://evil.example/1"><video></video><audio></audio>'
        wire = online(self, {COLUMN: entity("articles", {"content": body})})
        row = self.run_cli_any("save", COLUMN)["items"][0]
        self.assertEqual(wire.urls, [COLUMN])
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(set(row["missing"]), {"images:partial", "video:unavailable", "audio:unavailable"})

    def test_malformed_and_truncated_markup_does_not_create_a_record(self):
        self.rejects(DAILY, {"news/": data({"id": 123, "body": '<div class="content">未完整'})}, "not_available")
        self.rejects(ANSWER, {ANSWER: page('<script id="js-initialData">[</script>')}, "not_available")
        self.rejects(ANSWER, {ANSWER: entity("answers", {"content": {"title": "异常"}})}, "not_available")
        self.rejects(SPH, {API: data({"errCode": 0, "data": [1]})}, "not_available")
        self.rejects(SPH, {API: page("<html>非 JSON</html>", status=201)}, "not_available")

    def test_card_saves_real_cover_and_counts_but_is_incomplete(self):
        wire = online(self, {API: preview(), "finder.video.qq.com": picture()})
        row = self.run_cli_any("save", PREVIEW + "&from=SECRET")["items"][0]
        text, facts = self.item(row)
        self.assertEqual((row["status"], facts["kind"], facts["source"]), ("incomplete", "preview", SPH))
        self.assertIn("text:preview_only", facts["missing"])
        self.assertIn("video:unavailable", facts["limits"])
        self.assertEqual((facts["author"], facts["videos"]), ("发布者", []))
        self.assertEqual(facts["metrics"], {"likes": 0, "bookmarks": "1.6万", "comments": 7})
        self.assertIn("cover.png", self.files(row))
        self.assertIn("![封面](cover.png)", text)
        self.assertNotIn("SECRET", text + json.dumps(facts))
        self.assertEqual(json.loads(wire.seen[0][2]), {"baseReq": {"generalToken": ""}, "shortUri": "Card_39-x"})
        self.assertEqual(len(wire.urls), 2)

    def test_no_external_cover_or_video_from_cards(self):
        post = self.read(SPH, {API: preview(200, coverUrl="https://evil.example/cover", videoUrl="https://evil.example/file")})
        self.assertEqual((post.cover, post.videos), (None, []))

    def test_card_refusals_and_mismatches(self):
        self.rejects(SPH, {API: preview(shortUri="someoneElse")}, "target_mismatch")
        self.rejects(SPH, {API: preview(description="")}, "not_available")
        self.rejects(SPH, {API: data({"errCode": 1001, "errMsg": "SECRET"})}, "not_available")
        self.rejects(SPH, {API: data({"errCode": 0, "data": {"errMsg": {"type": 1}, "feedInfo": {"description": "旧内容"}}})}, "not_available")
        self.rejects(SPH, {API: moved("https://weixin.qq.com/login")}, "http_error")
