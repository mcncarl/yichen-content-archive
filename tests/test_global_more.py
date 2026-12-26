"""Public post variants. Unrelated resources and signed query strings must stay out of the library."""

import json

from content_archive import net
from content_archive.files import SaveError
from content_archive.readers import identify, instagram, threads, x

from .wire import ArchiveCase, data, online, page, picture


REDDIT = "https://pt.reddit.com/r/example/comments/abc123/"
IG = "https://www.instagram.com/p/example123/"
THREADS = "https://www.threads.net/t/example123"
PHOTO = "https://scontent.cdninstagram.com/post.jpg"
ALT = PHOTO + "?sig=PRIVATE"
INLINE = "https://preview.redd.it/pic345.jpg?s=PRIVATE"


def meta_page(**fields):
    payload = dict(code="example123", caption={"text": "正文"}, **fields)
    return page(f'<script type="application/json" data-sjs>{json.dumps(payload)}</script>')


def submission(text, **images):
    item = dict(title="标题", selftext=text, is_self=True, subreddit="example", id="abc123", media_metadata=images)
    return data({"data": [item]})


class ExtendedGlobalTests(ArchiveCase):
    def test_reddit_inline_image_in_place_and_deduplicated(self):
        text = f"第一段\n\n{INLINE}\n\n第二段\n\n![重看]({INLINE})"
        entry = {"e": "Image", "s": {"u": INLINE}, "status": "valid"}
        wire = online(self, {"api.pullpush.io": submission(text, pic345=entry), INLINE: picture()})
        body, facts = self.item(self.save(REDDIT)["items"][0])
        self.assertEqual(facts["id"], "abc123")
        self.assertEqual(len(facts["images"]), 1)
        self.assertEqual(wire.urls.count(INLINE), 1)
        self.assertIn("第一段\n\n![](images/001.png)\n\n第二段\n\n![重看](images/001.png)", body)
        self.assertNotIn("PRIVATE", body + json.dumps(facts))

    def test_reddit_unattached_or_removed_image_is_not_downloaded(self):
        text = f"链接 [{INLINE}]({INLINE})\n\n{INLINE}\n\nhttps://i.redd.it/other.png?s=PRIVATE"
        wire = online(self, {"api.pullpush.io": submission(text, pic345={"e": "Image", "status": "invalid", "s": {"u": INLINE}})})
        body, facts = self.item(self.save(REDDIT)["items"][0])
        self.assertEqual(facts["images"], [])
        self.assertEqual(facts["missing"], ["images:partial"])
        self.assertEqual(len(wire.urls), 1)
        self.assertNotIn("PRIVATE", body + json.dumps(facts))

    def test_kinds_of_link_stay_distinct(self):
        feed = "https://www.linkedin.com/feed/update/urn:li:activity:7000000000000000000"
        self.assertEqual(identify(feed.replace("/feed/", "/embed/feed/") + "?track=PRIVATE"), identify(feed))
        self.assertEqual(identify(REDDIT), identify(REDDIT.replace("pt.", "www.")))
        for link in (REDDIT + "title/a_comment", REDDIT.replace("pt.", "cdn."), feed + "/other"):
            with self.assertRaises(SaveError):
                identify(link)

    def test_instagram_gallery_backup_does_not_take_square_crops(self):
        bad = "https://other.example/photo.png"
        sources = [{"url": bad}, {"url": PHOTO, "width": 1200, "height": 800},
                   {"url": PHOTO + "?crop=1", "width": 720, "height": 720},
                   {"url": ALT, "width": 960, "height": 640}]
        gallery = [{"image_versions2": {"candidates": sources}}]
        wire = online(self, {"instagram.com/p/": meta_page(carousel_media=gallery),
                             ALT: picture(), PHOTO: page("missing", status=404)})
        body, facts = self.item(self.save(IG)["items"][0])
        self.assertEqual(wire.urls[1:], [PHOTO, ALT])
        self.assertIn("images/001.png", body)
        self.assertEqual(facts["missing"], [])
        self.assertNotIn("PRIVATE", body + json.dumps(facts))

    def test_instagram_same_asset_display_fallback_and_missing_clip(self):
        still = {"image_versions2": {"candidates": [{"url": PHOTO}]}, "display_uri": ALT}
        video = {"media_type": 2, "display_uri": PHOTO + "?cover"}
        online(self, {"instagram.com": meta_page(carousel_media=[still, video])})
        post = instagram.read(identify(IG), net.Session(instagram.HOSTS))
        self.assertEqual((post.images, post.mirrors), ([PHOTO], {PHOTO: [ALT]}))
        self.assertEqual((post.cover, post.videos, post.notes), (PHOTO + "?cover", [], ["video:unavailable"]))

    def test_threads_metrics_keep_zeros_and_omit_unknown_values(self):
        online(self, {"threads.com": meta_page(play_count=0, view_count=12, text_post_app_info={
            "direct_reply_count": 3, "quote_count": 0, "repost_count": 9})})
        post = threads.read(identify(THREADS), net.Session(threads.HOSTS))
        self.assertEqual(post.metrics, {"comments": 3, "quotes": 0, "shares": 9, "views": 0})

    def test_x_quotes_are_not_counted_as_reposts(self):
        post = x.render({"id": "42", "text": "内容", "quotes": 3, "reposts": 2}, [])
        self.assertEqual(post.metrics, {"shares": 2, "quotes": 3})
