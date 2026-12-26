"""Native WeChat videos need a public article ID and matching, usable representations."""

import json
import unittest

from content_archive.article import extract_page
from content_archive.readers.wechat_native import sources

from .test_article import VIDEO_BODY, article_html


VID = "wxv_3141592653589793238"
OTHER = "wxv_3141592653589793239"
CDN = "https://mpvideo.qpic.cn/0/public"
URL = CDN + ".f10002.mp4?vid=" + VID + "&format_id=10002"


def state(*rows):
    return '<script>window.cgiDataNew = {"video_page_infos":' + json.dumps(rows) + '};</script>'


def entry(url=URL, vid=VID, **extra):
    return {"video_id": vid, "mp_video_trans_info": [{"url": url}], **extra}


class WechatNativeTests(unittest.TestCase):
    def test_article_template_with_wrapped_literals(self):
        source = (article_html(body=VIDEO_BODY) + r"""
            <script>
             var videoPageInfos = [{
                video_id: JsDecode('wxv_3141592653589793238'),
                mp_video_overseas_limit: '0' * 1,
                mp_video_trans_info: [
                    {width:'320' * 1, height:'240' * 1, url: 'https://mpvideo.qpic.cn/0/public.f10004.mp4'},
                    {width:1280, height:720, url: JsDecode('https:\/\/mpvideo.qpic.cn\/0\/public.f10002.mp4?vid=wxv_3141592653589793238\\x26format_id=10002')},
                ],
             }];
             window.__videoPageInfos = videoPageInfos;
            </script>""")
        page = extract_page(source)
        ids = (item["vid"] for item in page.videos if item["kind"] == "wechat_video")
        self.assertEqual(sources(source, ids), {VID: [URL, CDN + ".f10004.mp4"]})
        self.assertNotIn("mpvideo.qpic.cn", page.markdown)
        self.assertNotIn("mpvideo.qpic.cn", repr(page.videos))

    def test_multiple_records_are_matched_by_exact_id(self):
        next_link = URL.replace(VID, OTHER)
        blob = state(entry(next_link, OTHER), entry(URL.replace("&", "&amp;")), entry())
        self.assertEqual(sources(blob, [VID]), {VID: [URL]})
        self.assertEqual(sources(blob, (VID, OTHER)), {VID: [URL], OTHER: [next_link]})
        self.assertFalse(sources(blob, [VID[:-1], None, VID.replace("wxv_", ""), "wxv_" + "０" * 10]))
        self.assertFalse(sources(blob, []))

    def test_single_record_with_escaped_query(self):
        data = json.dumps(entry()).replace("&", r"\x26")
        self.assertEqual(sources("<script>var x = {video_page_info:" + data + "};</script>", [VID]), {VID: [URL]})

    def test_stray_player_addresses_and_script_text_are_not_sources(self):
        for invalid in [
            "<p>video_page_info:" + json.dumps(entry()) + "</p>",
            "<script>// var videoPageInfos = [" + json.dumps(entry()) + "];</script>",
            "<script>var note = 'video_page_info:" + json.dumps(entry()) + "';</script>",
            "<script>var videoPageInfos = [untrusted()];</script>",
            "<script>var videoPageInfos = [" + json.dumps(entry()) + "].slice(0, 0);</script>",
            "<script>var videoPageInfos = [" + json.dumps(entry()) + "];",
            "<script>var unrelated = [" + json.dumps(entry()) + "];</script>",
            state({"video_id": VID}, {"mp_video_trans_info": [{"url": URL}]}),
            state({"video_id": VID, "mp_video_trans_info": []}),
            state({"video_id": VID, "mp_video_trans_info": {"url": URL}}),
            state({"video_id": VID, "mp_video_trans_info": [None, 0, {"url": 1}]}),
            state(entry(vid=OTHER)), state(entry(vid=[])),
        ]:
            with self.subTest(sample=invalid[:40]):
                self.assertEqual(sources(invalid, [VID]), {})

    def test_explicit_restriction_wins_across_page_copies(self):
        for flag in [1, True, "1", "unknown"]:
            blocked = state(entry(mp_video_overseas_limit=flag))
            self.assertFalse(sources(state(entry()) + blocked, [VID]))
            self.assertFalse(sources(blocked + state(entry()), [VID]))
        self.assertFalse(sources(state(entry(mp_video_trans_info=[{"url": URL, "is_drm": True}])), [VID]))
        self.assertFalse(sources(state(entry(is_pay=True)), [VID]))
        self.assertFalse(sources(state(entry(), entry(mp_video_trans_info=[])), [VID]))

    def test_reject_wrong_host_non_mp4_and_conflicting_identifiers(self):
        for url in [
            URL.replace("https:", "http:"), URL[6:], URL.replace("mpvideo.", "extra.mpvideo."),
            URL.replace(".cn/", ".cn.evil.test/"), URL.replace(".cn/", ".cn:443/"),
            URL.replace(".cn/", ".cn@evil.test/"), URL.replace(".cn/", ".cn\\/"),
            URL.replace("public", "public\n"), URL.replace(".mp4", ".jpg"),
            URL.replace(VID, OTHER), URL + "&vid=" + OTHER, URL + "#x", URL + "&mpvid=",
        ]:
            with self.subTest(url=url):
                self.assertFalse(sources(state(entry(url)), [VID]))

    def test_published_http_template_is_fetched_only_as_https(self):
        # The public article's video_page_infos stores HTTP. Its player uses the page's protocol.
        raw = 'http://mpvideo.qpic.cn/0/demo.f10002.mp4?dis_k=demo&amp;dis_t=1&amp;play_scene=2'
        page = state(entry(raw, is_mp_video=1, is_mp_video_delete=0, is_mp_video_forbid=0))
        self.assertEqual(sources(page, [VID]), {VID: ['https://mpvideo.qpic.cn/0/demo.f10002.mp4?dis_k=demo&dis_t=1&play_scene=2']})
        for unsafe in (raw.replace('.cn/', '.cn.invalid/'), raw.replace('.cn/', '.cn:80/'),
                       raw + '&amp;vid=' + OTHER, raw.replace('http:', 'ftp:')):
            self.assertFalse(sources(state(entry(unsafe, is_mp_video=1)), [VID]))
        self.assertFalse(sources(state(entry(raw)), [VID]))

    def test_native_withdrawal_and_processing_flags_override_good_copies(self):
        for flag in ('is_mp_video_delete', 'is_mp_video_forbid', 'is_mp_video_checking',
                     'is_mp_video_check_fail', 'is_mp_video_waiting', 'is_mp_video_transing',
                     'is_appmsg_unauthorized', 'is_mp_video_urgent_state', 'mp_video_forbid_reason'):
            with self.subTest(flag=flag):
                self.assertFalse(sources(state(entry(), entry(**{flag: 1})), [VID]))
        self.assertFalse(sources(state(entry(is_mp_video=0)), [VID]))
