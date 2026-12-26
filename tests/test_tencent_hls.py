"""Synthetic finite playlists. No media fetches, signed addresses or FFmpeg network inputs."""

import time
from unittest.mock import patch

from content_archive.files import SaveError
from content_archive.net import Session
from content_archive.readers import external_video, tencent_hls

from .wire import Answer, ArchiveCase, moved, online, page

HOSTS = ("tc.qq.com",)
SOURCE = "https://media.tc.qq.com/list/index.m3u8?temporary=SECRET"
PLAYLIST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-MEDIA-SEQUENCE:1
#EXT-X-TARGETDURATION:12
#EXT-X-PLAYLIST-TYPE:VOD
#EXTINF:12.345,
one.ts?ticket=SECRET
#EXTINF:3,
two.ts
#EXT-X-ENDLIST
"""
TS = b"\x47\x40\x00\x10" + b"0" * 184


class TencentHLS(ArchiveCase):
    def combine(self, folder, url=SOURCE, deadline=None):
        return tencent_hls.combine(Session(HOSTS), HOSTS, url, folder, 1, deadline or time.monotonic() + 25)

    def test_only_validated_local_stream_goes_to_ffmpeg(self):
        class SmallReads(Answer):
            def read(self, size=-1):
                return super().read(min(size, 100))  # split in the middle of a packet

        first, second = TS * 2, TS + TS
        wire = online(self, {SOURCE: page(PLAYLIST), "one.ts": SmallReads(first), "two.ts": Answer(second)})
        expected = self.root / "result.mp4"
        with patch.object(external_video, "_run") as run, patch.object(external_video, "verify_result", return_value=expected) as verify:
            result = self.combine(self.root)
        self.assertEqual(wire.urls, [SOURCE, "https://media.tc.qq.com/list/one.ts?ticket=SECRET", "https://media.tc.qq.com/list/two.ts"])
        self.assertEqual(result, expected)
        self.assertEqual((self.root / "stream.ts").read_bytes(), first + second)
        run.assert_called_once()
        program, args, seconds = run.call_args.args
        self.assertEqual(program, "ffmpeg")
        self.assertTrue(0 < seconds <= 25)
        self.assertEqual(args[args.index("-protocol_whitelist") + 1], "file")
        self.assertEqual(args[args.index("-f") + 1], "mpegts")
        self.assertEqual(args[args.index("-i") + 1], str(self.root / "stream.ts"))
        self.assertNotIn("SECRET", str(args))
        self.assertNotIn("https", str(args))
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[:2], (expected, 1))
        self.assertAlmostEqual(verify.call_args.args[-1], 15.345)

    def test_validate_entire_playlist_before_fetching_any_segment(self):
        bad = [PLAYLIST.replace("#EXT-X-ENDLIST", ""), PLAYLIST.replace("VOD", "EVENT"),
               PLAYLIST.replace("12.345", "NaN"), PLAYLIST.replace("#EXTINF:3,", ""),
               PLAYLIST.replace("two.ts", ""), PLAYLIST.replace("two.ts", "extra.mp4")]
        bad.extend(PLAYLIST.replace("#EXTINF:3,", "#EXT-X-" + tag + "\n#EXTINF:3,") for tag in (
            'KEY:METHOD=AES-128,URI="key"', "KEY:METHOD=NONE", "MAP:URI=extra", "BYTERANGE:33",
            "DISCONTINUITY", "STREAM-INF:BANDWIDTH=1234", "SESSION-KEY:METHOD=NONE", "PART:DURATION=2"))
        bad.extend(PLAYLIST.replace("two.ts", link) for link in (
            "http://media.tc.qq.com/two.ts", "https://other.tc.qq.com/two.ts", "https://127.0.0.1/two.ts",
            "https://evil.example/two.ts", "file:///two.ts", "//media.tc.qq.com/two.ts", "https://[bad/two.ts",
            "https://user@media.tc.qq.com/two.ts", "https://media.tc.qq.com:8888/two.ts"))
        for case in bad:
            with self.subTest(case=case):
                wire = online(self, {SOURCE: page(case)})
                with self.assertRaises(SaveError) as exc:
                    self.combine(self.root)
                self.assertEqual(wire.urls, [SOURCE])
                self.assertNotIn("SECRET", str(exc.exception))

    def test_redirects_blocked_even_on_the_same_host(self):
        for i, response in enumerate((moved(SOURCE), page(PLAYLIST))):
            wire = online(self, {SOURCE: response, "one.ts": moved(SOURCE)})
            with self.assertRaises(SaveError):
                self.combine(self.root)
            self.assertEqual(len(wire.urls), i + 1)

    def test_budgets_and_packet_integrity(self):
        for i, second in enumerate((Answer(b"html"), Answer(b"x" * 188), Answer(TS + b"x"), Answer(TS, short=1),
                                    Answer(b"G\x40\x01\xc0" + TS[4:]), Answer(TS * 5570, Content_Length=None),
                                    Answer(TS, Content_Length="invalid"), Answer(TS * 20, broken=OSError()))):
            folder = self.root / str(i)
            folder.mkdir()
            wire = online(self, {SOURCE: page(PLAYLIST), "one.ts": Answer(TS * 10), "two.ts": second})
            with self.assertRaises(SaveError) as exc:
                self.combine(folder)
            self.assertEqual(len(wire.urls), 3)
            if i == 5:  # Both parts fit separately but not together.
                self.assertEqual(exc.exception.code, "video_too_large")
            self.assertFalse((folder / "result.mp4").exists())
            self.assertNotIn("SECRET", str(exc.exception))

    def test_huge_or_expired_requests_and_bad_origins(self):
        wire = online(self, {SOURCE: page(PLAYLIST + "a" * 530000)})
        for u in ("http://media.tc.qq.com/index.m3u8", "https://evil.example/index.m3u8", "https://localhost/list"):
            with self.assertRaises(SaveError):
                self.combine(self.root, url=u)
        with self.assertRaises(SaveError) as exc:
            self.combine(self.root, deadline=time.monotonic() - 1)
        self.assertEqual(exc.exception.code, "out_of_time")
        self.assertEqual(wire.urls, [])
        with self.assertRaises(SaveError):
            self.combine(self.root)
        self.assertEqual(wire.urls, [SOURCE])

    def test_declared_length_must_agree_with_the_playlist_before_download(self):
        wire = online(self, {SOURCE: page(PLAYLIST)})
        with self.assertRaises(SaveError) as exc:
            tencent_hls.combine(Session(HOSTS), HOSTS, SOURCE, self.root, 1, time.monotonic() + 25, 80)
        self.assertEqual(exc.exception.code, "incomplete_download")
        self.assertEqual(wire.urls, [SOURCE])

    def test_verify_result_checks_audio_and_video_against_the_manifest(self):
        online(self, {SOURCE: page(PLAYLIST), "one.ts": Answer(TS), "two.ts": Answer(TS)})
        streams = [{"codec_type": "audio", "duration": "15.35"},
                   {"codec_type": "video", "width": 128, "height": 128, "duration": "15.35"}]

        def run(name, args, seconds):
            if name == "ffmpeg":
                (self.root / "result.mp4").write_bytes(b"stand-in")
            else:
                self.assertEqual(name, "ffprobe")
                return {"streams": streams}

        with patch.object(external_video, "_run", side_effect=run):
            result = tencent_hls.combine(Session(HOSTS), HOSTS, SOURCE, self.root, 1, time.monotonic() + 25, 15)
            self.assertEqual(result, self.root / "result.mp4")
            streams.pop()
            with self.assertRaises(SaveError):
                external_video.verify_result(result, 1, time.monotonic() + 25, 15.345)

    def test_bounded_segment_count_and_duration(self):
        for n, length in [(2401, 1), (181, 120)]:
            text = "#EXTM3U\n" + f"#EXTINF:{length},\none.ts\n" * n + "#EXT-X-ENDLIST"
            wire = online(self, {SOURCE: page(text)})
            with self.assertRaises(SaveError):
                self.combine(self.root)
            self.assertEqual(wire.urls, [SOURCE])
