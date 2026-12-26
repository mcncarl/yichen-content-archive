"""The article must survive a missing player, a refused video and an interrupted transcription."""

from unittest.mock import patch

from content_archive import article, save
from content_archive.files import SaveError
from content_archive.net import Session
from content_archive.posts import Post
from content_archive.readers import wechat, wechat_video, external_video
from .test_article import SHORT_CANONICAL as URL, article_html
from .test_wechat_native import state, entry, VID, OTHER, URL as MP4
from .wire import ArchiveCase, online, page

QQ1 = "a1234567890"
QQ2 = "b1234567890"


def player(code):
    return '<iframe data-src="https://v.qq.com/iframe/preview.html?vid=' + code + '"></iframe>'


def native(vid):
    return '<iframe data-mpvid="' + vid + '"></iframe>'


class Embedded(ArchiveCase):
    def setUp(self):
        super().setUp()
        for obj, name, value in [(save.companions, 'find_asr', 'test-asr'), (save.media, 'mute', False)]:
            ctx = patch.object(obj, name, return_value=value)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_preview_and_text_only_do_not_resolve(self):
        wire = online(self, {URL: page(article_html(body=player(QQ1)))})
        with patch.object(external_video, "public_info", side_effect=AssertionError):
            report = self.save(URL, "--preview")
            self.assertIn("v.qq.com", report["platforms"]["wechat"]["asks"])
            self.assertEqual(wire.urls, [])
            row = self.save(URL, "--media", "none")["items"][0]
        self.assertEqual(wire.urls, [URL])
        text, facts = self.item(row)
        self.assertIn(wechat_video.QQ + QQ1 + ".html", text)
        self.assertEqual(facts["videos"][0]["missing"], "not_requested")

    def test_articles_keep_order_no_silent_duplication_and_no_signature(self):
        tmp = "https://mpvideo.qpic.cn/private.mp4?auth_key=SECRET"
        body = ("<p>第一段</p>" + player(QQ1) + native(VID) + player(QQ1) +
                f'<p><a href="{tmp}">{tmp}</a></p><p>https://a.tc.qq.com/0.ts?token=SECRET</p>' +
                "<h2>文字稿</h2><p>来源：记者记录</p><p>后半正文</p>")
        wire = online(self, {URL: page(article_html(body=body) + state(entry(MP4 + "&sign=SECRET")))})
        seen = []

        def download(session, url, path, *args):
            seen.append(url)
            if url.startswith(wechat_video.WX):
                self.assertIn("sign=SECRET", session.memory["tracks:" + url][1][0][0]["url"])
            path.write_bytes(b"ok")
            return path

        with patch.object(wechat, "save_video", side_effect=download), patch.object(
                save.companions, "transcribe", return_value=("本地文字", {"source": "whisper"})) as speech:
            row = self.save(URL, "--transcribe", "whisper")["items"][0]
            self.assertEqual(speech.call_count, 2)
            self.assertEqual(self.save(URL)["counts"]["existing"], 1)
        self.assertEqual(wire.urls, [URL])
        self.assertEqual(seen, [wechat_video.QQ + QQ1 + ".html", wechat_video.WX + VID])
        text, facts = self.item(row)
        self.assertIn("后半正文", text)
        self.assertEqual(text.count("](video-1.mp4)"), 2)
        self.assertEqual(text.count("](video-2.mp4)"), 1)
        self.assertEqual(facts["missing"], [])
        self.assertIn("视频 2\n\n本地文字", text)
        for p in self.library.rglob("*"):
            if p.suffix in (".md", ".json", ".txt"):
                self.assertNotIn("SECRET", p.read_text(encoding="utf-8"))

    def test_conflicting_or_private_id_does_not_trigger_a_request(self):
        for attrs in ({"data-vid": QQ2}, {"data-isprivate": "1"}, {"src": "https://v.qq.com/?vid=" + QQ1 + "&vid=" + QQ2}):
            info = article.video_info("iframe", {"src": "https://v.qq.com/?vid=" + QQ1, **attrs})
            self.assertIsNone(wechat_video.link(info))
        live = article.video_info("mp-common-videosnap", {"data-type": "live", "data-url": "https://weixin.qq.com/sph/ex"})
        self.assertNotIn("share_url", live)

    def test_refusal_does_not_repeat_the_request_to_get_words_or_lose_body(self):
        online(self, {URL: page(article_html(body="<p>保留这段正文</p>" + player(QQ1)))})
        with patch.object(external_video, "public_info", side_effect=SaveError("login_required", "refused")) as request:
            row = self.save(URL, "--transcribe", "whisper", code=None)["items"][0]
        self.assertEqual(request.call_count, 1)
        self.assertEqual(row["status"], "incomplete")
        self.assertIn("保留这段正文", self.item(row)[0])
        self.assertIn("videos:1:login_required", row["missing"])

    def test_changed_video_does_not_take_over_the_old_recording_or_upload_it(self):
        session = Session(wechat.HOSTS)
        first = wechat_video.WX + VID
        second = wechat_video.WX + OTHER
        old = {"platform": "wechat", "videos": [{"source": first, "index": 1, "path": "video.mp4"}]}
        (self.root / "video.mp4").write_bytes(b"earlier")
        records = save._records(old, self.root, "videos", [second], True)
        self.assertNotIn("path", records[0])
        self.assertTrue(records[1]["gone"])
        self.assertEqual(save.current_videos({**old, "videos": records}), records[:1])
        wechat_video.remember(session, state(entry()), [{"vid": VID, "kind": "wechat_video"}])
        self.assertEqual(session.memory["tracks:" + first][1][0][0]["url"], MP4)
        wechat_video.remember(session, "no tracks", [{"vid": VID, "kind": "wechat_video"}])
        self.assertIsNone(session.memory["tracks:" + first])
        session.close()

    def test_previously_paid_partial_result_survives_changed_playlist_as_warning(self):
        lib = save.Library(self.library, create=True)
        lib.prepare()
        session = Session(wechat.HOSTS)
        one, two = (wechat_video.WX + name for name in (VID, OTHER))
        post = Post("demo", URL, kind="article", videos=[one, two], body="原文")
        wish = save.Wish(media="none")
        folder, _ = save.store(lib, session, "wechat", post, ["wechat:demo"], None, wish, 0)
        lib.items[folder]["transcript"] = {"source": "doubao", "partial": "paid_run_interrupted", "videos": 2}
        post.videos.reverse()
        with patch.object(save, "speak", side_effect=AssertionError):
            save.store(lib, session, "wechat", post, [], folder, wish._replace(engine="doubao"), 0)
        self.assertTrue(save.review_payment(lib.items[folder]))
        self.assertFalse(lib.items[folder].get("transcript"))
        session.close()

    def test_resolver_rejects_wrong_video_drm_and_non_platform_media(self):
        url = wechat_video.QQ + QQ1 + ".html"
        session = Session(wechat.HOSTS)
        data = dict(id=QQ1, extractor="vqq:video", extractor_key="VQQVideo")
        track = dict(url="https://ugccsy.qq.com/file.mp4", protocol="https", ext="mp4")
        for facts in (dict(data, id=QQ2), dict(data, has_drm=True),
                      dict(data, formats=[dict(track, has_drm=True)]),
                      dict(data, formats=[dict(track, url="https://ugccsy.qq.com.example.com/file.mp4")])):
            with patch.object(external_video, "_run", return_value=facts), self.assertRaises(SaveError):
                wechat_video._resolve(QQ1, url, session)
        session.close()

    def test_native_checks_the_selected_renditions_own_length_and_duration(self):
        session = Session(wechat.HOSTS)
        self.addCleanup(session.close)
        choices = [
            dict(url=MP4, width=720, height=1080, duration_ms='22188', filesize='2100000'),
            dict(url=MP4 + '&mode=small', width=360, height=540, duration_ms=22150, filesize=700000),
        ]
        wechat_video.remember(session, state(entry(mp_video_trans_info=choices)),
                              [{"vid": VID, "kind": "wechat_video"}])
        hosts, tracks, duration = session.memory["tracks:" + wechat_video.WX + VID]
        self.assertEqual([t[0]["filesize"] for t in tracks], [2100000, 700000])
        with patch.object(external_video, "_combine") as combine:
            for item in tracks:
                wechat_video._combine(session, hosts, item, self.root, 2, 100, duration)
        self.assertEqual([call.args[-1] for call in combine.call_args_list], [22.188, 22.15])

    def test_wechat_sends_only_origin_and_verifies_full_range(self):
        from .wire import MP4 as binary, clip
        size = len(binary)
        wire = online(self, {MP4: [
            clip(status=206, Content_Range=f"bytes 0-{size - 1}/{size}"),
            clip(status=206, Content_Range=f"bytes 0-{size - 1}/{size + 1}"),
            clip(status=403),
        ]})
        session = Session(wechat.HOSTS)
        self.addCleanup(session.close)

        def stream(name):
            return external_video._stream(session, wechat_video.NATIVE, dict(url=MP4, filesize=size),
                                          self.root / name, 0, 1, float("inf"), referer=wechat.REFERER)

        self.assertEqual(stream("ok"), size)
        self.assertEqual(wire.seen[0][1]["Referer"], "https://mp.weixin.qq.com/")
        self.assertEqual(wire.seen[0][1]["Range"], "bytes=0-")
        for name, reason in (("partial", "incomplete_download"), ("no", "login_required")):
            with self.assertRaises(SaveError) as caught:
                stream(name)
            self.assertEqual(caught.exception.code, reason)
        self.assertEqual(len(wire.seen), 3)

    def test_native_video_language_is_independent_of_article_language(self):
        online(self, {URL: page(article_html(body=native(VID)) + state(entry()))})

        def download(session, url, path, *args):
            path.write_bytes(b"video")
            return path

        with patch.object(wechat, "save_video", side_effect=download), patch.object(
                save.companions, "transcribe", return_value=("English narration", {"source": "whisper"})) as speech:
            row = self.save(URL, "--transcribe", "whisper")["items"][0]
        self.assertEqual(speech.call_args.args[4], "")
        self.assertIn("English narration", self.item(row)[0])

    def test_completed_transcription_does_not_inherit_previous_rechecks(self):
        online(self, {URL: page(article_html(body=native(VID)) + state(entry()))})

        def download(session, url, path, *args):
            path.write_bytes(b"video")
            return path

        answers = [("重复", {"source": "whisper", "partial": "whisper_repetition",
                           "whisper_rechecked": [["00:00:01", "00:00:20"]]}),
                   ("Actual speech", {"source": "whisper"})]
        with patch.object(wechat, "save_video", side_effect=download), patch.object(
                save.companions, "transcribe", side_effect=answers):
            self.save(URL, "--transcribe", "whisper")
            row = self.save(URL, "--transcribe", "whisper", "--retry")["items"][0]
        text, facts = self.item(row)
        self.assertIn("Actual speech", text)
        self.assertNotIn("重复", text)
        self.assertNotIn("whisper_rechecked", facts["transcript"])
        self.assertFalse(facts["missing"])
