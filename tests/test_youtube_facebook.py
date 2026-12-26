"""All extractor, media tool and network calls are replaced by deterministic local examples."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_archive.files import SaveError
from content_archive.net import Session
from content_archive.readers import external_video, facebook, identify, youtube

from .wire import MP4, Wire, clip, data, moved, page

YT = "https://www.youtube.com/watch?v=ab_CD-12345"
FB = "https://www.facebook.com/reel/123456/"
POST = "https://www.facebook.com/example/posts/123456"
STREAM = "https://a.googlevideo.com/track?sig=secret"
TRACK = {"protocol": "https", "url": STREAM, "ext": "mp4"}
SAMPLE = {"id": "ab_CD-12345", "extractor": "youtube", "title": "Title", "duration": 8, "formats": [TRACK]}


class ReaderTests(unittest.TestCase):
    def test_single_work_only(self):
        for link in ("https://youtu.be/ab_CD-12345?t=1", "https://m.youtube.com/shorts/ab_CD-12345/",
                     YT + "&list=any", "https://www.youtube-nocookie.com/embed/ab_CD-12345"):
            self.assertEqual(identify(link).url, YT)
        for link in ("https://youtube.com/playlist?list=123", "https://youtube.com/@u", "https://youtu.be/bad",
                     "https://facebook.com/owner/", "https://facebook.com/watch/", "https://facebook.com/groups/12345"):
            with self.subTest(link=link), self.assertRaises(SaveError):
                identify(link)
        self.assertEqual(identify(FB + "?tracking=abc").url, FB)
        self.assertEqual(identify("https://m.facebook.com/story.php?id=example&story_fbid=123456").url, POST)
        self.assertEqual(identify("https://www.facebook.com/watch/?v=123456&ref=share").id, "123456")
        self.assertEqual(identify("https://facebook.com/example/videos/title/123456/").id, "123456")

    def test_youtube_source_captions_and_restricted_tool(self):
        source = "https://www.youtube.com/api/timedtext?lang=en&sig=secret"
        result = dict(SAMPLE, subtitles={"de": [{"url": source + "&tlang=de", "ext": "vtt"}]},
                      automatic_captions={"en-orig": [{"url": source, "ext": "vtt"}]})
        session = Session(youtube.HOSTS)
        session.open = Wire({source: page("WEBVTT\n\n00:01.000 --> 00:02.000\none\n\n00:02.000 --> 00:03.000\none\ntwo\n")})
        with patch.object(external_video.shutil, "which", return_value="yt-dlp"), \
                patch.object(external_video, "run_tool", return_value=(0, json.dumps(result), "")) as tool:
            post = youtube.read(identify(YT + "&list=all"), session)
        args, _, env = tool.call_args.args
        self.assertEqual(args[-1], YT)
        self.assertTrue({"--no-plugin-dirs", "--no-remote-components", "--ignore-config", "--no-playlist"} <= set(args))
        self.assertNotIn("YOUTUBE_COOKIES", env)
        self.assertEqual(session.open.urls, [source])
        self.assertEqual(post.captions, "one\ntwo")
        self.assertEqual(post.videos, [YT])
        self.assertNotIn("secret", repr(post))

    def test_expired_session_starts_neither_extractor_nor_facebook_request(self):
        for reader, url in [(youtube, YT), (facebook, FB), (facebook, POST)]:
            session = Session(reader.HOSTS)
            session.memory["deadline"] = 0
            session.open = Wire({})
            with self.subTest(url=url), patch.object(external_video, "_run") as tool, self.assertRaises(SaveError) as caught:
                reader.read(identify(url), session)
            self.assertEqual(caught.exception.code, "out_of_time")
            tool.assert_not_called()
            self.assertFalse(session.open.urls)

    def test_caption_attempts_share_the_extractors_deadline(self):
        session = Session(youtube.HOSTS)
        session.memory["deadline"] = 100
        source = "https://www.youtube.com/api/timedtext?lang="
        meta = dict(SAMPLE, subtitles={k: [{"ext": "vtt", "url": source + k}] for k in ("en", "es")})
        wire = Wire({source: page("", status=404)})
        clock = [93]

        def tool(program, args, seconds):
            self.assertEqual(seconds, 7)
            self.assertEqual(args[args.index("--socket-timeout") + 1], "7")
            clock[0] = 98
            return meta

        def request(url, headers, data, timeout):
            self.assertEqual(timeout, 2)
            clock[0] = 100
            return wire(url, headers, data, timeout)

        session.open = request
        with patch.object(external_video.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(external_video, "_run", side_effect=tool):
            post = youtube.read(identify(YT), session)
        self.assertEqual(wire.urls, [source + "en"])
        self.assertIsNone(post.captions)
        self.assertEqual(post.title, "Title")

    def test_optional_captions_never_start_when_extractor_consumed_budget(self):
        session = Session(youtube.HOSTS)
        session.memory["deadline"] = 100
        session.open = Wire({})
        meta = dict(SAMPLE, subtitles={"en": [{"ext": "vtt", "url": "https://www.youtube.com/api/timedtext"}]})
        with patch.object(external_video.time, "monotonic", side_effect=[95, 100]), \
                patch.object(external_video, "_run", return_value=meta):
            post = youtube.read(identify(YT), session)
        self.assertEqual(session.open.urls, [])
        self.assertIsNone(post.captions)

    def test_wrong_target_or_restricted_video_is_never_saved(self):
        for change in ({"id": "another"}, {"extractor": "facebook"}, {"entries": []},
                       {"availability": "private"}, {"is_live": True}):
            with self.subTest(change=change), patch.object(external_video, "_run", return_value=dict(SAMPLE, **change)):
                session = Session(youtube.HOSTS)
                session.open = Wire({"/oembed": data(None)})
                with self.assertRaises(SaveError):
                    youtube.read(identify(YT), session)
                self.assertFalse(session.memory)

    def test_preview_without_dependency(self):
        session = Session(youtube.HOSTS)
        session.open = Wire({"oembed": data({"type": "video", "title": "Preview"})})
        with patch.object(external_video.shutil, "which", return_value=None):
            post = youtube.read(identify(YT), session)
        self.assertIn("text:preview_only", post.notes)
        self.assertIn("video:missing_dependency", post.notes)
        self.assertFalse(post.videos)

    def test_missing_tools_are_named_with_a_way_to_get_them(self):
        from types import SimpleNamespace

        from content_archive.cli import _advice
        for gaps in (["video:missing_dependency"], ["videos:1:missing_dependency"]):
            rows = [{"status": "incomplete", "platform": "youtube", "missing": gaps}]
            run = SimpleNamespace(rows=rows, stopped=None, down=None, fillable=lambda: 0, unsettled=dict, library=None, wish=SimpleNamespace(channels_resolver=None, engine=None))
            self.assertIn("yt-dlp", str(_advice(run)))
        rows[0]["missing"] = ["images:1:timeout"]
        self.assertNotIn("yt-dlp", str(_advice(run)))

    def test_no_unsafe_formats_or_subtitles(self):
        bad = "https://a.googlevideo.com.attacker.example/file"
        meta = dict(SAMPLE, formats=[dict(TRACK, url=bad), dict(TRACK, has_drm=True), dict(TRACK, protocol="m3u8")],
                    subtitles={"en": [{"url": "file:///etc/passwd", "ext": "vtt"}]})
        session = Session(youtube.HOSTS)
        session.open = Wire({})
        with patch.object(external_video, "_run", return_value=meta):
            post = youtube.read(identify(YT), session)
        self.assertEqual(post.notes, ["video:unavailable"])
        self.assertFalse(post.videos or session.memory or session.open.urls)

    def test_facebook_post_and_image(self):
        session = Session(facebook.HOSTS)
        session.open = Wire({"plugins/post": page("""
            <a href="https://www.facebook.com/example?ref=widget" title="Writer"></a><a href="/example/posts/123456">date</a>
            <abbr data-utime="1456259628"></abbr><div data-testid="post_message">First<br>Second</div>
            <img width="45" src="https://s.fbcdn.net/profile.jpg"><img width="500" src="https://s.fbcdn.net/pic.jpg">
            <img width="550" src="https://bad.example/other.jpg">""")})
        post = facebook.read(identify(POST), session)
        self.assertEqual((post.body, post.author, post.images), ("First\nSecond", "Writer", ["https://s.fbcdn.net/pic.jpg"]))
        self.assertTrue(post.published_at.startswith("2016-"))

    def test_facebook_wrong_target(self):
        session = Session(facebook.HOSTS)
        session.open = Wire({"plugins/post": page('<a href="/example/posts/654321"></a><div data-testid="post_message">Wrong</div>')})
        with self.assertRaises(SaveError) as caught:
            facebook.read(identify(POST), session)
        self.assertEqual(caught.exception.code, "target_mismatch")

    def test_facebook_preview_requires_canonical_id(self):
        session = Session(facebook.HOSTS)
        session.open = Wire({"plugins/post": page(""), "/example/posts/": page(
            f'<meta property="og:url" content="{POST}"><meta property="og:description" content="Excerpt">')})
        post = facebook.read(identify(POST), session)
        self.assertEqual((post.body, post.notes), ("Excerpt", ["text:preview_only"]))

    def test_facebook_video_uses_verified_id_and_srt(self):
        result = dict(SAMPLE, id="123456", extractor="facebook", thumbnail="https://s.fbcdn.net/poster.jpg",
                      formats=[dict(TRACK, url="https://s.fbcdn.net/vid.mp4")],
                      automatic_captions={"en_US": [{"url": "https://s.fbcdn.net/a.srt", "ext": "srt"}]})
        session = Session(facebook.HOSTS)
        session.open = Wire({"a.srt": page("1\n00:00:01,000 --> 00:00:03,000\nExample")})
        with patch.object(external_video, "_run", return_value=result):
            post = facebook.read(identify(FB), session)
        self.assertEqual((post.captions, post.videos), ("Example", [FB]))


class DownloadTests(unittest.TestCase):
    def setUp(self):
        tools = patch.object(external_video.shutil, "which", side_effect=lambda name: name)
        tools.start()
        self.addCleanup(tools.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / "out.mp4"
        self.session = Session(youtube.HOSTS)

    def save(self, *tracks, deadline=float("inf")):
        self.session.memory["tracks:" + YT] = (youtube.MEDIA, [list(tracks)], 8)
        return youtube.save_video(self.session, YT, self.target, 1, deadline)

    def test_absent_muxer_or_probe_stops_before_download(self):
        self.session.open = Wire({})
        with patch.object(external_video.shutil, "which", return_value=None), self.assertRaises(SaveError) as caught:
            self.save(TRACK)
        self.assertEqual(caught.exception.code, "missing_dependency")
        self.assertEqual(self.session.open.urls, [])

    def test_bad_download_leaves_no_files(self):
        for reason, answer in (("host_not_allowed", moved("https://bad.example/media")),
                               ("video_too_large", clip(Content_Length="2097152")), ("incomplete_download", clip(short=1)),
                               ("unexpected_type", page("<html>login</html>"))):
            self.session.open = Wire({"track": answer})
            with self.subTest(reason=reason), self.assertRaises(SaveError) as caught:
                self.save(TRACK)
            self.assertEqual(caught.exception.code, reason)
            self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_deadline_and_total_size_before_download(self):
        self.session.open = Wire({})
        with self.assertRaises(SaveError) as caught:
            self.save(TRACK, deadline=0)
        self.assertEqual(caught.exception.code, "out_of_time")
        with self.assertRaises(SaveError) as caught:
            self.save(dict(TRACK, filesize=800000), dict(TRACK, filesize=300000))
        self.assertEqual(caught.exception.code, "video_too_large")
        self.assertEqual(self.session.open.urls, [])

    def test_split_merge_verifies_two_tracks_and_preserves_existing_file(self):
        self.session.open = Wire({"track": clip()})
        streams = [{"codec_type": "video", "width": 320, "height": 240, "duration": "8"}]

        def run(program, args, timeout):
            self.assertNotIn("secret", str(args))
            if program == "ffmpeg":
                self.assertIn("1:a:0", args)
                Path(args[-1]).write_bytes(MP4)
            else:
                return {"streams": streams}

        with patch.object(external_video, "_run", side_effect=run):
            with self.assertRaises(SaveError):
                self.save(TRACK, TRACK)
            self.assertFalse(self.target.exists())
            streams.append({"codec_type": "audio", "duration": "8"})
            self.assertEqual(self.save(TRACK, TRACK).read_bytes(), MP4)
            self.target.write_bytes(b"already saved")
            with self.assertRaises(SaveError):
                self.save(TRACK, TRACK)
            self.assertEqual(self.target.read_bytes(), b"already saved")
