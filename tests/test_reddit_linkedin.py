"""Public pages, historical submissions and separate audio tracks. All fixtures are invented."""

import html
import json
import time
from pathlib import Path
from unittest.mock import patch

from content_archive import net
from content_archive.files import SaveError
from content_archive.readers import identify, linkedin, reddit

from .wire import Answer, ArchiveCase, MP4, box, clip, data, moved, online, page, picture

POST = "https://www.linkedin.com/posts/test_experiment-activity-7000000000000000001-xABC"
PULSE = "https://www.linkedin.com/pulse/a-long-article-example-1234"
PHOTO = "https://media.licdn.com/dms/image/article-inline/1?token=PRIVATE"
FILM = "https://dms.licdn.com/playlist/vid/mp4-720p/1?sign=PRIVATE"
REDDIT = "https://www.reddit.com/r/example/comments/abc123/a_title/"
CLIP = "https://v.redd.it/clip17/DASH_720.mp4"
DASH = "https://v.redd.it/clip17/DASHPlaylist.mpd"
SILENT = box(b"ftyp", b"mp42") + box(b"moov", box(b"hdlr", b"vide")) + box(b"mdat", b"1" * 400)
AUDIO = box(b"ftyp", b"mp42") + box(b"moov", box(b"hdlr", b"soun")) + box(b"mdat", b"3" * 400)
MPD = ('<MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period><AdaptationSet mimeType="audio/mp4">'
       '<Representation bandwidth="32000"><BaseURL>DASH_AUDIO_32.mp4</BaseURL></Representation>'
       '<Representation bandwidth="128000"><BaseURL>DASH_AUDIO_128.mp4</BaseURL></Representation>'
       '</AdaptationSet></Period></MPD>')


def markup(canonical, body, **info):
    return page(f'<link rel="canonical" href="{canonical}"><script type="application/ld+json">{json.dumps(info)}</script>' + body)


def submission(**extra):
    record = {"id": "abc123", "subreddit": "Example", "title": "测试", "author": "fake", "subreddit_type": "public"}
    return data({"data": [{**record, **extra}]})


def hosted(**extra):
    details = {"fallback_url": CLIP, "dash_url": DASH, "duration": 20, "has_audio": True, **extra}
    return submission(is_video=True, media={"reddit_video": details})


class LinkedInTests(ArchiveCase):
    def test_activity_alternate_and_pulse_urls(self):
        key = identify(POST).key
        self.assertEqual(identify("https://fr.linkedin.com/feed/update/urn%3Ali%3Aactivity%3A7000000000000000001/").key, key)
        self.assertEqual(identify(PULSE + "/?trackingId=SECRET").url, PULSE)
        with self.assertRaises(SaveError):
            identify("https://www.linkedin.com/in/abc")

    def test_pulse_cover_is_not_an_article(self):
        online(self, {"linkedin.com": markup(PULSE, f'<meta property="og:image" content="{PHOTO}">')})
        row = self.save(PULSE, code=1)["items"][0]
        self.assertEqual(row["reason"], "not_available")

    def test_pulse_image_only_blocks_still_use_article_body(self):
        online(self, {"linkedin.com": markup(PULSE, f'<article><img src="{PHOTO}"></article>',
                                               **{"@type": "Article", "articleBody": "完整的文章正文"}), PHOTO: picture()})
        words, facts = self.item(self.save(PULSE)["items"][0])
        self.assertIn("完整的文章正文", words)
        self.assertIn("images/001.png", words)
        self.assertFalse(facts["missing"])

    def test_article_order_image_localization_and_private_query(self):
        text = ('<article><div data-test-id="publishing-text-block"><h2>第一段</h2></div>'
                f'<img data-delayed-url="{PHOTO}"><figcaption data-test-id="publishing-image-block-caption">图注</figcaption>'
                '<div data-test-id="publishing-text-block">第二段 &amp; &lt;b&gt;你好&lt;/b&gt;</div></article>')
        wire = online(self, {"linkedin.com": markup(PULSE, text, **{"@type": "Article", "url": PULSE,
                             "headline": "文章标题", "author": {"name": "作者"}, "datePublished": "2025-01-01T08:00:00+08:00"}),
                             PHOTO: picture()})
        row = self.save(PULSE)["items"][0]
        words, facts = self.item(row)
        self.assertEqual((facts["kind"], facts["title"], facts["author"], facts["published_at"]),
                         ("article", "文章标题", "作者", "2025-01-01T00:00:00Z"))
        self.assertIn("第一段\n\n![](images/001.png)\n\n图注\n\n第二段 & &lt;b>你好&lt;/b>", words)
        self.assertNotIn("PRIVATE", words + json.dumps(facts))
        self.assertEqual(wire.urls, [PULSE, PHOTO])

    def test_only_the_main_post_and_its_video(self):
        sources = html.escape(json.dumps([{"type": "video/mp4", "src": FILM}, {"type": "video/mp4", "src": "https://other.org/file"}]))
        text = (f'<article><video data-sources="{sources}"></video><p data-test-id="main-feed-activity-card__commentary">正文<br>下一行</p></article>'
                f'<article><img src="{PHOTO}"><p data-test-id="main-feed-activity-card__commentary">推荐帖</p></article>')
        online(self, {"linkedin.com": markup(POST, text, **{"@type": "VideoObject", "@id": POST, "duration": "PT1M12S",
                             "creator": {"name": "作者"}, "text": "标题", "commentCount": 0})})
        post = linkedin.read(identify(POST), net.Session(linkedin.HOSTS))
        self.assertEqual((post.videos, post.images, post.body, post.duration, post.author, post.metrics),
                         ([FILM], [], "正文\n下一行", 72, "作者", {"comments": 0}))

    def test_schema_image_and_preview_are_distinguished(self):
        schema = {"@type": "SocialMediaPosting", "@id": POST, "articleBody": "只有结构化正文", "image": {"url": PHOTO}}
        online(self, {"linkedin.com": [markup(POST, "", **schema),
                                      markup(POST, '<meta property="og:description" content="只显示摘要…">')]})
        session = net.Session(linkedin.HOSTS)
        post = linkedin.read(identify(POST), session)
        self.assertEqual((post.body, post.images, post.notes), ("只有结构化正文", [PHOTO], []))
        preview = linkedin.read(identify(POST), session)
        self.assertEqual((preview.body, preview.notes), ("只显示摘要…", ["text:preview_only"]))

    def test_public_embed_must_identify_the_same_activity(self):
        feed = "https://www.linkedin.com/feed/update/urn:li:activity:7000000000000000001"
        embed = feed.replace("/feed/", "/embed/feed/")
        schema = {"@type": "VideoObject", "@id": POST, "embedUrl": embed + "?id=PRIVATE", "text": "预览", "transcript": "平台字幕"}
        sources = html.escape(json.dumps([{"type": "video/mp4", "src": FILM}]))
        player = ('<article><p class="attributed-text-segment-list__content">嵌入页正文</p>'
                  f'<video data-sources="{sources}"></video></article>')
        wire = online(self, {embed: [markup(feed, player), markup(feed.replace("0001", "0002"), player)],
                             POST: markup(POST, "", **schema)})
        session = net.Session(linkedin.HOSTS)
        full = linkedin.read(identify(POST), session)
        self.assertEqual((full.videos, full.body, full.notes, full.captions), ([FILM], "嵌入页正文", [], "平台字幕"))
        preview = linkedin.read(identify(POST), session)
        self.assertEqual((preview.videos, preview.body, preview.notes), ([], "预览", ["text:preview_only", "video:unavailable"]))
        self.assertEqual(wire.urls, [POST, embed, POST, embed])

    def test_mismatch_and_signin_do_not_save_other_content(self):
        wrong = POST.replace("0001", "0002")
        answers = [markup(wrong, '<meta property="og:description" content="其他作品">'),
                   markup(POST, "", **{"@type": "SocialMediaPosting", "@id": wrong, "articleBody": "别人的文章"}),
                   moved("https://www.linkedin.com/authwall"), page("登录")]
        online(self, {"linkedin.com": answers})
        for expected in ("not_available", "not_available", "login_required"):
            with self.assertRaises(SaveError) as raised:
                linkedin.read(identify(POST), net.Session(linkedin.HOSTS))
            self.assertEqual(raised.exception.code, expected)


class RedditTests(ArchiveCase):
    def test_single_id_only_and_no_comment_links(self):
        for link in ("https://redd.it/abc123", "https://www.reddit.com/gallery/abc123", REDDIT, REDDIT.replace("www.", "old.")):
            self.assertEqual(identify(link).key, "reddit:abc123")
        for link in (REDDIT + "comment789/", "https://www.reddit.com/r/example", CLIP, REDDIT + "?comment=other"):
            with self.assertRaises(SaveError):
                identify(link)
        wire = online(self, {"api.pullpush.io": submission(is_self=True, selftext="内容 &amp; &lt;script&gt;", score=12, num_comments=0)})
        post = reddit.read(identify(REDDIT + "?s=PRIVATE"), net.Session(reddit.HOSTS))
        self.assertEqual((post.body, post.notes, post.metrics), ("内容 & &lt;script>", ["source:pullpush_snapshot"], {"score": 12, "comments": 0}))
        self.assertEqual(wire.urls, [reddit.INDEX + "abc123"])

    def test_skip_deleted_hidden_restricted_or_wrong_submissions(self):
        cases = [{"id": "other"}, {"subreddit": "other"}, {"subreddit_type": "private"}, {"selftext": "[removed]"},
                 {"removed_by_category": "moderator"}, {"author": "[deleted]"}, {"hidden": True}, {"over_18": True}]
        online(self, {"api.pullpush.io": [submission(**row) for row in cases]})
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(SaveError):
                reddit.read(identify(REDDIT), net.Session(reddit.HOSTS))

    def test_gallery_respects_order_and_excludes_untrusted_images(self):
        gallery = {"items": [{"media_id": key, "caption": key} for key in ("b", "a", "c")]}
        sources = {"a": {"s": {"u": "https://i.redd.it/a.png"}}, "b": {"s": {"u": "https://preview.redd.it/b.jpg?s=PRIVATE"}},
                   "c": {"s": {"u": "https://other.org/no.png"}}}
        wire = online(self, {"api.pullpush.io": submission(gallery_data=gallery, media_metadata=sources),
                             "i.redd.it": picture(), "preview.redd.it": picture()})
        text, facts = self.item(self.save(REDDIT)["items"][0])
        self.assertIn("![](images/001.png)\n\nb\n\n![](images/002.png)\n\na", text)
        self.assertEqual(facts["limits"], ["source:pullpush_snapshot", "images:partial"])
        self.assertNotIn("PRIVATE", text + json.dumps(facts))
        self.assertEqual(len(wire.urls), 3)

    def test_audio_and_video_merge_is_local_and_highest_quality(self):
        wire = online(self, {"api.pullpush.io": hosted(), DASH: page(MPD), CLIP: clip(SILENT),
                             "DASH_AUDIO_128.mp4": Answer(AUDIO, kind="audio/mp4")})

        def ffmpeg(argv, timeout):
            self.assertNotIn("https://", " ".join(argv))
            self.assertEqual(argv.count("-protocol_whitelist"), 2)
            self.assertEqual([Path(argv[i+1]).read_bytes() for i, arg in enumerate(argv) if arg == "-i"], [SILENT, AUDIO])
            Path(argv[-1]).write_bytes(MP4)
            return 0, "", ""

        with patch("shutil.which", return_value="/usr/bin/ffmpeg"), patch("content_archive.tools.run_tool", side_effect=ffmpeg):
            row = self.save(REDDIT)["items"][0]
        self.assertEqual((self.library / row["path"] / "video.mp4").read_bytes(), MP4)
        self.assertEqual(wire.urls[-1], "https://v.redd.it/clip17/DASH_AUDIO_128.mp4")
        self.assertEqual(row["limits"], ["source:pullpush_snapshot"])

    def test_silent_video_no_audio_request_and_no_clobber(self):
        wire = online(self, {"api.pullpush.io": hosted(has_audio=False), CLIP: clip(SILENT)})
        session, path = net.Session(reddit.HOSTS), self.root / "clip.mp4"
        post = reddit.read(identify(REDDIT), session)
        self.assertEqual(reddit.save_video(session, post.videos[0], path, 1, float("inf")), path)
        with self.assertRaises(SaveError):
            reddit.save_video(session, CLIP, path, 1, float("inf"))
        self.assertEqual(path.read_bytes(), SILENT)
        self.assertEqual(wire.urls, [reddit.INDEX + "abc123", CLIP])

    def test_missing_audio_unsafe_manifest_and_external_sources_never_publish_a_silent_copy(self):
        wire = online(self, {"api.pullpush.io": hosted(), DASH: [page("<MPD/>"), page(MPD.replace("DASH_AUDIO", "https://other.org/DASH_AUDIO")),
                                                                page('<!DOCTYPE root><MPD/>')]})
        session, path = net.Session(reddit.HOSTS), self.root / "clip.mp4"
        reddit.read(identify(REDDIT), session)
        for _ in range(3):
            with self.assertRaises(SaveError):
                reddit.save_video(session, CLIP, path, 1, float("inf"))
        self.assertFalse(path.exists())
        self.assertEqual(wire.urls, [reddit.INDEX + "abc123", DASH, DASH, DASH])

    def test_unsupported_audio_manifest_does_not_silently_drop_audio(self):
        online(self, {"api.pullpush.io": hosted(has_audio=None), DASH: page(MPD.replace("DASH_AUDIO", "https://other.org/DASH_AUDIO"))})
        row = self.save(REDDIT)["items"][0]
        self.assertEqual(row["missing"], ["videos:1:incomplete_download"])
        self.assertFalse((self.library / row["path"] / "video.mp4").exists())

    def test_unknown_audio_is_repaired_only_after_a_successful_merge(self):
        online(self, {"api.pullpush.io": [hosted(has_audio=None, dash_url=None), hosted()],
                      CLIP: clip(SILENT), DASH: page(MPD), "DASH_AUDIO_128.mp4": Answer(AUDIO, kind="audio/mp4")})
        row = self.save(REDDIT)["items"][0]
        self.assertIn("audio:unknown", row["missing"])
        def ffmpeg(argv, timeout):
            Path(argv[-1]).write_bytes(MP4)
            return 0, "", ""
        with patch("shutil.which", return_value="/usr/bin/ffmpeg"), patch("content_archive.tools.run_tool", side_effect=ffmpeg):
            row = self.save(REDDIT, "--retry")["items"][0]
        _, facts = self.item(row)
        self.assertFalse(facts["missing"])
        clip_row = facts["videos"][0]
        self.assertEqual((self.library / row["path"] / clip_row["path"]).read_bytes(), MP4)
        self.assertEqual((self.library / row["path"] / clip_row["previous_path"]).read_bytes(), SILENT)

    def test_bad_media_limit_and_deadline(self):
        wire = online(self, {CLIP: [clip(SILENT, short=1), clip(b"bad type"), clip(SILENT, Content_Length="2000000")]})
        session, path = net.Session(reddit.HOSTS), self.root / "clip.mp4"
        for reason in ("out_of_time", "incomplete_download", "unexpected_type", "video_too_large"):
            with self.assertRaises(SaveError) as raised:
                reddit.save_video(session, CLIP, path, 1, time.monotonic() - 1 if reason == "out_of_time" else float("inf"))
            self.assertEqual(raised.exception.code, reason)
            self.assertFalse(path.exists())
        self.assertEqual(len(wire.urls), 3)

    def test_existing_record_keeps_preview_and_gallery_warnings(self):
        wire = online(self, {"linkedin.com": markup(POST, '<meta property="og:description" content="预览">'),
                             "api.pullpush.io": submission(is_gallery=True)})
        first = self.save(POST, REDDIT)
        self.assertEqual(first["counts"], {"links": 2, "incomplete": 2})
        second = self.save(POST, REDDIT)
        record = json.loads((self.library / second["record"]).read_text(encoding="utf-8"))
        self.assertEqual(second["existing_but_incomplete"], 2)
        self.assertEqual([r["missing"] for r in record["items"]], [["text:preview_only"], ["images:partial"]])
        self.assertEqual(record["items"][1]["limits"], ["source:pullpush_snapshot", "images:partial"])
        self.assertEqual(len(wire.urls), 2)
