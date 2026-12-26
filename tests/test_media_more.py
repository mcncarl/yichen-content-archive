"""More public URL shapes, Bilibili columns and embedded captions, using invented examples."""
import json
import unittest
from urllib.parse import quote

from content_archive.files import SaveError
from content_archive.net import Session
from content_archive.readers import bilibili, external_video, identify, tiktok

from .wire import ArchiveCase, Wire, data, online, page, picture


class EmbedTests(unittest.TestCase):
    def test_player_permalink(self):
        for url, target in (
            ("https://www.youtube.com/v/abcdefghijk?autoplay=1", "https://www.youtube.com/watch?v=abcdefghijk"),
            ("https://player.bilibili.com/player.html?bvid=BV1234567890&page=2", "https://www.bilibili.com/video/BV1234567890/?p=2"),
            ("https://player.bilibili.com/player.html?aid=12345", "https://www.bilibili.com/video/av12345/"),
            ("https://www.tiktok.com/player/v1/1234567890?playlist=99999999", "https://www.tiktok.com/@/video/1234567890"),
            ("https://www.tiktok.com/embed/v2/1234567890", "https://www.tiktok.com/@/video/1234567890"),
        ):
            with self.subTest(url=url):
                self.assertEqual(identify(url), identify(target))

    def test_facebook_wrapper_only_one_first_party_link(self):
        base = "https://www.facebook.com/plugins/"
        for kind, url in (("video", "https://www.facebook.com/test/videos/2345678/"),
                          ("post", "https://www.facebook.com/test/posts/2345678")):
            embed = base + kind + ".php?href=" + quote(url + "?secret=unused", safe="")
            self.assertEqual(identify(embed), identify(url))
        for link in ("https://example.org/test/videos/2345678/", embed, "https://www.facebook.com/owner"):
            with self.assertRaises(SaveError):
                identify(base + "video.php?href=" + quote(link, safe=""))

    def test_reject_player_without_work_or_ambiguous_episode(self):
        for url in ("https://player.bilibili.com/player.html?aid=12345&cid=574",
                    "https://player.bilibili.com/player.html?bvid=BV1234567890&page=wrong",
                    "https://www.tiktok.com/player/v1?playlist=555555555"):
            with self.assertRaises(SaveError):
                identify(url)

    def test_tiktok_keeps_mirrors_and_reports_missing_frame(self):
        work = identify("https://www.tiktok.com/player/v1/1234567890")
        photo = "https://p16.tiktokcdn-us.com/slide"
        alt = "https://p16.tiktokcdn.com/slide"
        slides = [{"imageURL": {"urlList": ["https://unrelated.example/poster", photo, alt]}}, {}]
        item = {"id": work.id, "imagePost": {"images": slides}, "author": {"uniqueId": "example"}}
        payload = {"__DEFAULT_SCOPE__": {"webapp.video-detail": {"itemInfo": {"itemStruct": item}}}}
        session = Session(tiktok.HOSTS)
        session.open = Wire({work.url: page('<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">' + json.dumps(payload) + "</script>")})
        post = tiktok.read(work, session)
        self.assertEqual((post.images, post.mirrors, post.notes), ([photo], {photo: [alt]}, ["images:partial"]))
        self.assertEqual(post.url, "https://www.tiktok.com/@example/photo/1234567890")


class PublicCaptions(unittest.TestCase):
    def test_json3_preserves_word_boundaries_after_vtt_failure(self):
        origin = "https://www.youtube.com/api/timedtext"
        session = Session(("youtube.com",))
        session.open = Wire({"fmt=vtt": page(""), "fmt=json3": data({"events": [
            {}, {"segs": [{"utf8": "hello "}, {"utf8": "there"}]}, {"segs": [{"utf8": "\n"}]},
            {"segs": [{"utf8": "第二句"}]}]})})
        tracks = [{"ext": fmt, "url": origin + "?fmt=" + fmt} for fmt in ("json3", "vtt")]
        got = external_video._captions({"subtitles": {"en": tracks}}, session, session.hosts)
        self.assertEqual(got, "hello there\n第二句")
        self.assertEqual(session.open.urls, [origin + "?fmt=vtt", origin + "?fmt=json3"])

    def test_bilibili_cc_bound_to_episode(self):
        work = identify("https://www.bilibili.com/video/BV1234567890/?p=2")
        tracks = [{"subtitle_url": "https://i0.hdslb.com/bfs/first.json"},
                  {"cid": 20, "subtitle_url": "//i0.hdslb.com/bfs/second.json"}]
        view = {"bvid": work.id[:-3], "cid": 10, "pages": [{"page": 1, "cid": 10}, {"page": 2, "cid": 20}],
                "subtitle": {"list": tracks}}
        session = Session(bilibili.HOSTS)
        session.open = Wire({
            "web-interface/view": data({"code": 0, "data": view}),
            "playurl": data({"code": 0, "data": {"durl": [{"url": "https://cdn.bilivideo.com/file.mp4"}]}}),
            "second.json": data({"body": [{"content": "你好"}, {"content": "世界"}]})})
        self.assertEqual(bilibili.read(work, session).captions, "你好\n世界")
        self.assertEqual(session.open.urls[-1], "https://i0.hdslb.com/bfs/second.json")

    def test_expired_optional_captions_never_start(self):
        session = Session(bilibili.HOSTS)
        session.open = Wire({})
        session.memory["deadline"] = 0
        view = {"cid": 1, "subtitle": {"list": [{"subtitle_url": "//i0.hdslb.com/file.json"}]}}
        self.assertIsNone(bilibili._captions(view, 1, session))
        self.assertFalse(session.open.urls)

    def test_bilibili_cc_no_third_party_requests(self):
        session = Session(bilibili.HOSTS)
        session.open = Wire({})
        view = {"cid": 1, "subtitle": {"list": [{"subtitle_url": "https://i0.hdslb.com.example/file.json"}]}}
        self.assertIsNone(bilibili._captions(view, 1, session))
        self.assertFalse(session.open.urls)


class PublicColumn(unittest.TestCase):
    def read(self, **changes):
        work = identify("https://www.bilibili.com/read/mobile?id=123")
        self.assertEqual(work, identify("https://www.bilibili.com/read/cv123/"))
        entry = {"id": 123, "author": {"name": "某人"}, "type": 0, "content": "<p>正文</p>", **changes}
        session = Session(bilibili.HOSTS)
        session.open = Wire({"article/view?id=123": data({"code": 0, "data": entry})})
        return bilibili.read(work, session)

    def test_column_html(self):
        post = self.read(content='<h2>小节</h2><p>介绍</p><img data-src="//i0.hdslb.com/p.jpg">'
                                 '<script>ignored</script><img src="https://unknown.example/image">'
                                 '<a href="https://example.org/page?key=secret">外链</a>')
        self.assertEqual((post.author, post.kind, post.images), ("某人", "article", ["https://i0.hdslb.com/p.jpg"]))
        self.assertIn("## 小节", post.body)
        self.assertIn("[外链](https://example.org/page)", post.body)
        self.assertIn("images:partial", post.notes)
        self.assertNotIn("ignored", post.body)
        self.assertNotIn("secret", post.body)

    def test_column_editor_format(self):
        ops = [{"insert": "标题"}, {"insert": "\n", "attributes": {"header": 1}},
               {"insert": "加粗", "attributes": {"bold": True}}, {"insert": "\n"},
               {"insert": {"native-image": {"url": "//i0.hdslb.com/p.jpg"}}},
               {"insert": {"video-card": {"id": "av1111"}}}, {"insert": {"unknown": {}}}]
        post = self.read(type=3, content=json.dumps({"ops": ops}))
        self.assertIn("# 标题", post.body)
        self.assertIn("**加粗**", post.body)
        self.assertIn("![](https://i0.hdslb.com/p.jpg)", post.body)
        self.assertEqual(post.notes, ["video:unavailable", "text:unverified"])

    def test_column_contiguous_list_numbers(self):
        ops = [{"insert": "甲"}, {"insert": "\n", "attributes": {"list": "ordered"}},
               {"insert": "乙"}, {"insert": "\n", "attributes": {"list": "ordered"}}]
        post = self.read(type=3, content=json.dumps({"ops": ops}))
        self.assertIn("1. 甲\n2. 乙", post.body)

    def test_no_private_wrong_id_or_unreadable_column(self):
        for changes in ({"private_pub": 1}, {"state": 2}, {"id": 124}, {"content": "", "summary": "摘要"},
                        {"type": 3, "content": "bad"}, {"content": '{"ops": null}'}):
            with self.subTest(changes=changes), self.assertRaises(SaveError):
                self.read(**changes)


class ColumnLibrary(ArchiveCase):
    def test_inline_asset_uses_local_file_and_mobile_link_deduplicates(self):
        src = "https://i0.hdslb.com/bfs/asset.png"
        body = '<p>开始</p><img data-src="' + src + '?signature=private"><p>结束</p>'
        entry = {"id": 99, "title": "专栏", "type": 0, "content": body}
        wire = online(self, {"article/view?id=99": data({"code": 0, "data": entry}), src: picture()})
        self.assertEqual(self.save("https://www.bilibili.com/read/cv99")["counts"]["saved"], 1)
        folder = next(self.library.glob("items/bilibili/*/content.md")).parent
        md = (folder / "content.md").read_text(encoding="utf-8")
        self.assertLess(md.index("开始"), md.index("images/001.png"))
        self.assertLess(md.index("images/001.png"), md.index("结束"))
        self.assertTrue((folder / "images/001.png").is_file())
        self.assertNotIn("private", md + (folder / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(self.save("https://www.bilibili.com/read/mobile?id=99")["counts"]["existing"], 1)
        self.assertEqual(len(wire.urls), 2)
