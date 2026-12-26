"""Recovery of a Whisper tail stuck on the same word across hundreds of separate cues."""

import time
from pathlib import Path
from unittest.mock import patch

from content_archive import whisper_review as review
from content_archive.files import SaveError

from .test_companions import SpeechCase
from .wire import ArchiveCase, DOUYIN, DOUYIN_MEDIA, douyin, online


class WhisperRepetition(ArchiveCase):
    def setUp(self):
        super().setUp()
        self.srt = self.root / "whisper_transcript_by_time.srt"
        self.source = self.root / "file.mp4"
        self.ranges = []
        self.length = 139.5
        for mock in (patch.object(review, "run_tool", self.extract),
                     patch.object(review.shutil, "which", lambda name: name)):
            mock.start()
            self.addCleanup(mock.stop)

    def extract(self, args, timeout):
        if args[0] == "ffprobe":
            return 0, str(self.length), ""
        self.assertEqual(args[0], "ffmpeg")
        start, length = (float(args[args.index(opt) + 1]) for opt in ("-ss", "-t"))
        self.ranges.append((start, length))
        with Path(args[-1]).open("wb") as stream:
            stream.truncate(round(32000 * length) + 44)
        return 0, "", ""

    def fixture(self):
        rows = ["讲解开始"] + ["Defy"] * 9 + ["插入的短句"] + ["!DEFY"] * 64 + ["defy"] * 66
        blocks, lines = [], []
        for n, phrase in enumerate(rows):
            start, end = review._clock(n), review._clock(n + 1)
            if n == 5:
                blocks.append(f"{len(blocks)+1}\n{start} --> {start}")
                lines.append(f"{len(blocks)} {start} --> {start}")
            blocks.append(f"{len(blocks)+1}\n{start} --> {end}\n{phrase}")
            lines.append((f"{n+1} {start} --> {end} " if n == 6 else "") + phrase)
        self.srt.write_text("\n\n".join(blocks), encoding="utf-8")
        return "\n".join(lines)

    def check(self, raw, recognize, left=180):
        return review.review(raw, self.source, self.root, time.monotonic() + left, recognize)

    def test_empty_cues_normalized_bounded_windows_and_overshooting_tail(self):
        raw = self.fixture()
        original = self.srt.read_bytes()
        results = iter(("第一段内容", "第二段内容", "本节结束"))
        text, record = self.check(raw, lambda *_: (next(results), {}))
        self.assertEqual(self.ranges, [(1, 60), (61, 60), (121, 18.5)])
        self.assertEqual(text, "讲解开始\n第一段内容\n第二段内容\n本节结束")
        self.assertNotIn("partial", record)
        self.assertEqual(record["whisper_rechecked"][-1], ["00:02:01,000", "00:02:19,500"])
        self.assertEqual(self.srt.read_bytes(), original)

    def test_repeated_or_failed_retry_is_flagged_without_losing_recovered_neighbours(self):
        for middle in (("再次卡住\n" * 12, {}), ("半段", {"partial": "incomplete_chunks"}),
                       ("同一句（重复 284 次）", {}), SaveError("no_speech", "未识别出声音")):
            results = iter([("第一段", {}), middle, ("第三段", {})])

            def retry(*_):
                result = next(results)
                if isinstance(result, Exception):
                    raise result
                return result

            text, record = self.check(self.fixture(), retry)
            self.assertTrue(text.startswith("讲解开始\n第一段"))
            self.assertTrue(text.endswith("第三段"))
            self.assertIn("00:01:01,000 至 00:02:01,000 重复异常，待复核", text)
            self.assertEqual(record["partial"], "whisper_repetition")
            self.assertEqual(len(record["whisper_rechecked"]), 2)

    def test_unaligned_or_missing_srt_keeps_input_without_guessing_a_boundary(self):
        raw = "开头\n" + "单词\n" * 14 + "结尾"
        for _ in range(2):
            text, record = self.check(raw, lambda *_: self.fail("should not listen"))
            self.assertIn(raw, text)
            self.assertIn("待复核", text)
            self.assertEqual(record, {"partial": "whisper_repetition"})
            self.fixture()
        self.assertEqual(self.ranges, [])

    def test_out_of_time_explicitly_marks_the_unprocessed_interval(self):
        text, record = self.check(self.fixture(), lambda *_: self.fail(), left=0)
        self.assertIn("待复核", text)
        self.assertEqual(record, {"partial": "whisper_repetition"})
        self.assertEqual(self.ranges, [])

    def test_deliberate_short_repetition_and_other_languages(self):
        text = "今天的例子\n" + "加油！\n" * 3 + "结束"
        self.assertEqual(self.check(text, lambda *_: self.fail()), (text, {}))
        self.assertTrue(review.repeating("演示\n" + "同一句。\n" * 40))
        self.assertTrue(review.repeating("OK\n" * 25))
        self.assertTrue(review.repeating("相信" * 50))


class RepetitionArchive(SpeechCase):
    def test_unaligned_repetition_marks_actual_archive_incomplete_before_compaction(self):
        online(self, {"iesdouyin.com": douyin(), **DOUYIN_MEDIA})
        raw = "前段正常讲解\n" + "Defy\n" * 284
        self.install(text=raw)
        item = self.run_cli_any("save", DOUYIN, "--transcribe", "whisper")["items"][0]
        text, facts = self.item(item)
        self.assertEqual(item["status"], "incomplete")
        self.assertIn("transcript:partial", item["missing"])
        self.assertEqual(facts["transcript"]["partial"], "whisper_repetition")
        self.assertIn("待复核", text)
        self.assertIn("前段正常讲解", text)
        self.assertEqual(len(self.calls()), 1)
