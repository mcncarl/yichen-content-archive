"""Public headline articles, Kuaishou alternate renditions and note-level Live Photos."""

import unittest

from content_archive.files import SaveError
from content_archive.net import Session, recorded
from content_archive.readers import identify, kuaishou, weibo, xiaohongshu

from .wire import data, online


class WeiboHeadlineTests(unittest.TestCase):
    number = "2309401234567890123456"
    desktop = "https://weibo.com/ttarticle/p/show?id=" + number
    mobile = "https://card.weibo.com/article/m/show/id/" + number

    def read_article(self, **fields):
        body = {"object_id": "1022:" + self.number, "title": "一篇文章", "content": "<p>公开内容</p>",
                "userinfo": {"screen_name": "作者"}, "create_at_unix": 1766000000, **fields}
        wire = online(self, {"/article/m/aj/detail?id=" + self.number: data({"code": 100000, "data": body})})
        post = weibo.read(identify(self.desktop), Session(weibo.HOSTS))
        self.assertEqual(len(wire.urls), 1)
        return post

    def test_pc_and_mobile_are_one_named_article(self):
        work = identify(self.desktop + "&share=temporary")
        self.assertEqual(work, identify(self.mobile))
        self.assertEqual(work.id, "article-" + self.number)
        self.assertEqual(recorded(work.url), self.mobile)
        for bad in (self.desktop + "0", self.mobile + "/extra", self.desktop.replace("230940", "888888")):
            with self.subTest(bad=bad), self.assertRaises(SaveError):
                identify(bad)

    def test_visible_body_order_and_distinct_cover(self):
        post = self.read_article(content='<h2>开头</h2><img src="//wx4.sinaimg.cn/photo.jpg">'
                                 '<script>unrelated</script><p><a href="https://example.org/read?token=SECRET">末段</a></p>',
                                 cover_img={"image": {"url": "https://wx3.sinaimg.cn/cover.jpg"}})
        self.assertEqual((post.kind, post.title, post.author, post.cover),
                         ("article", "一篇文章", "作者", "https://wx3.sinaimg.cn/cover.jpg"))
        self.assertEqual(post.images, ["https://wx4.sinaimg.cn/photo.jpg"])
        self.assertLess(post.body.index("开头"), post.body.index("photo.jpg"))
        self.assertLess(post.body.index("photo.jpg"), post.body.index("末段"))
        self.assertNotIn("unrelated", post.body)
        self.assertNotIn("SECRET", post.body)
        self.assertFalse(post.notes)

    def test_restricted_wrong_or_empty_article(self):
        for fields in ({"is_pay": 1}, {"follow_to_read": "1"}, {"is_svip_pay": True},
                       {"object_id": "1022:wrong"}, {"content": "<script>empty</script>"}):
            with self.subTest(fields=fields), self.assertRaises(SaveError):
                self.read_article(**fields)

    def test_unsupported_embed_or_foreign_image_is_not_a_complete_copy(self):
        post = self.read_article(content='<p>公开</p><img src="https://foreign.invalid/pixel.png"><video></video>')
        self.assertEqual(post.images, [])
        self.assertEqual(post.notes, ["images:partial", "video:unavailable"])


class KuaishouQualityTests(unittest.TestCase):
    standard = "https://example.kwimgs.com/720.mp4"
    hd = "https://example.kwaicdn.com/1080.mp4"

    def read_quality(self, quality, **changes):
        version = {"width": 1080, "height": 1920, "hidden": False, "mute": False, "url": self.hd,
                   "backupUrl": ["https://backup.kwimgs.com/1080.mp4"], **changes}
        photo = {"width": 720, "height": 1280, "mainMvUrls": [{"url": self.standard}],
                 "manifest": {"adaptationSet": [{"representation": [version]}]}}
        online(self, {"/photo/simple/info": data({"result": 1, "photo": photo})})
        session = Session(kuaishou.HOSTS)
        session.memory["high_quality"] = quality
        return kuaishou.read(identify("https://www.kuaishou.com/short-video/3x123456abc"), session)

    def test_hd_is_optional_and_keeps_normal_fallback(self):
        self.assertEqual(self.read_quality(False).videos, [self.standard])
        post = self.read_quality(True)
        self.assertEqual(post.videos, [self.hd])
        self.assertEqual(post.mirrors[self.hd], ["https://backup.kwimgs.com/1080.mp4"])
        self.assertEqual(post.smaller[self.hd], [self.standard])

    def test_filter_nonpublic_muted_small_or_foreign_versions(self):
        for case in ({"hidden": True}, {"mute": True}, {"width": 480}, {"height": "height"},
                     {"url": "https://foreign.invalid/f.mp4", "backupUrl": []},
                     {"url": "https://cdn.kwimgs.com/encoded.m3u8", "backupUrl": []}):
            with self.subTest(case=case):
                self.assertEqual(self.read_quality(True, **case).videos, [self.standard])


class LivePhotoTests(unittest.TestCase):
    work = identify("https://www.xiaohongshu.com/explore/64b8f0a1000000001203e0ab")
    still = "https://sns.xhscdn.com/1.jpg"
    second = "https://sns.xhscdn.com/2.jpg"
    clip = "https://sns.xhscdn.com/live.mp4"
    stream = {"h264": [{"masterUrl": clip, "backupUrls": [clip, "https://backup.xhscdn.com/live.mp4"]}]}

    def test_motion_and_stills_coexist_without_changing_caption(self):
        post = xiaohongshu._post(self.work, {"desc": "原文", "imageList": [
            {"url": self.still}, {"url": self.second, "livePhoto": True, "stream": self.stream}]}, None)
        self.assertEqual(post.body, "原文")
        self.assertEqual(post.images, [self.still, self.second])
        self.assertEqual(post.videos, [self.clip])
        self.assertEqual(post.mirrors[self.clip], ["https://backup.xhscdn.com/live.mp4"])
        local = post.localize({self.still: "one.jpg", self.second: "two.jpg"})
        self.assertIn("第 2 张", local)
        self.assertLess(local.index("one.jpg"), local.index("two.jpg"))
        self.assertFalse(post.notes)

    def test_missing_motion_flagged_and_video_cover_never_mistaken_for_second_clip(self):
        photo = {"url": self.still, "livePhoto": True}
        post = xiaohongshu._post(self.work, {"imageList": [photo]}, None)
        self.assertEqual(post.notes, ["video:unavailable"])
        self.assertEqual(post.images, [self.still])
        cover = {**photo, "stream": {"h264": [{"masterUrl": "https://sns.xhscdn.com/extra.mp4"}]}}
        post = xiaohongshu._post(self.work, {"imageList": [cover], "video": {"media": {"stream": self.stream}}}, None)
        self.assertEqual((post.videos, post.images, post.cover), ([self.clip], [], self.still))


class ArticleEmbedTests(unittest.TestCase):
    def test_channels_and_audio_have_original_article_links_and_visible_gaps(self):
        from content_archive.readers import wechat
        from .test_article import SHORT_ID, article_html
        from .wire import page

        url = "https://mp.weixin.qq.com/s/" + SHORT_ID
        work = identify(url + "?pass_ticket=secret")
        body = ('<p>第一段</p><mp-common-videosnap data-nickname="示例[一]" data-desc="现场" '
                'data-url="https://findermp.video.qq.com/temp?ticket=secret"></mp-common-videosnap>'
                '<p><img data-src="https://mmbiz.qpic.cn/1/640"></p><mpvoice name="解说"></mpvoice><p>末段</p>')
        wire = online(self, {url: page(article_html(body=body))})
        post = wechat.read(work, Session(wechat.HOSTS))
        self.assertEqual(wire.urls, [url])
        self.assertIn("video:unavailable", post.notes)
        self.assertIn("audio:unavailable", post.notes)
        self.assertFalse(post.videos)
        local = post.localize({post.images[0]: "images/001.png"})
        self.assertIn(r"视频号「示例\[一\]」", local)
        self.assertIn("[回到原文查看视频](" + url + ")", local)
        self.assertIn("[回到原文查看音频](" + url + ")", local)
        self.assertLess(local.index("回到原文查看视频"), local.index("images/001.png"))
        self.assertLess(local.index("images/001.png"), local.index("回到原文查看音频"))
        self.assertNotIn("secret", local)
