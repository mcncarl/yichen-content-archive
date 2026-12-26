"""Only explicit, unambiguous, unblocked card links should survive archival."""

import unittest

from content_archive.readers import identify
from content_archive.readers.wechat_card import share_url

from .test_article import FILLER, SHORT_CANONICAL, article_html
from .test_zhihu_channels import API, preview
from .wire import ArchiveCase, online, page

SHARE = "https://weixin.qq.com/sph/Card_39-x"
PREVIEW = "https://channels.weixin.qq.com/finder-preview/pages/sph?id=Card_39-x"
COVER = "https://findermp.video.qq.com/temp?ticket=SECRET"


class CardLinks(unittest.TestCase):
    def test_typed_links_are_canonical_and_route_to_the_same_work(self):
        for key in ("data-share-url", "data-shareurl", "data-url", "data-href", "href", "data-src"):
            for raw in (SHARE + "/?from=SECRET#view", PREVIEW + "&session=SECRET"):
                with self.subTest(key=key, raw=raw):
                    result = share_url({key: raw, "data-isdisabled": "0", "data-nonceid": "SECRET"})
                    self.assertEqual(result, SHARE)
                    self.assertEqual(identify(result).key, "wechat_channels:Card_39-x")

    def test_agreeing_sources_are_one_link_and_a_conflict_is_not_resolved_by_order(self):
        self.assertEqual(share_url({"data-share-link": PREVIEW, "data-url": COVER, "href": SHARE}), SHARE)
        self.assertIsNone(share_url({"data-share-url": PREVIEW, "data-url": SHARE + "2"}))
        self.assertIsNone(share_url({"data-url": PREVIEW + "&id=Other"}))

    def test_export_id_and_description_never_become_short_codes(self):
        for value in ("A" * 103, "Card_39-x", "export/Card_39-x", SHARE):
            self.assertIsNone(share_url({"data-id": value, "data-feedid": value, "data-nonceid": value,
                                         "data-url": COVER, "data-mediatype": "4", "data-isdisabled": "0",
                                         "data-desc": SHARE, "data-headimgurl": SHARE}))
        for value in ("Card_39-x", "/sph/Card_39-x", "https://example.org/?url=" + SHARE):
            self.assertIsNone(share_url({"data-url": value}))

    def test_article_keeps_each_share_with_its_own_card(self):
        from content_archive.net import Session
        from content_archive.readers import wechat

        export_id = "A" * 103
        body = (f'<p>{FILLER}</p><mp-common-videosnap data-desc="相同标题" data-id="{export_id}" '
                f'data-url="{COVER}"></mp-common-videosnap>'
                f'<mp-common-videosnap data-desc="相同标题" data-share-url="{PREVIEW}&amp;from=SECRET">'
                '</mp-common-videosnap>')
        wire = online(self, {SHORT_CANONICAL: page(article_html(body=body))})
        post = wechat.read(identify(SHORT_CANONICAL), Session(wechat.HOSTS))
        self.assertEqual(wire.urls, [SHORT_CANONICAL])
        self.assertEqual(post.body.count(SHARE), 1)
        self.assertGreater(post.body.index(SHARE), post.body.index(SHORT_CANONICAL))
        self.assertNotIn("SECRET", post.body)
        self.assertIn("video:unavailable", post.notes)
        self.assertFalse(post.videos)

    def test_explicit_restrictions_veto_even_an_otherwise_valid_share(self):
        for flag in ({"data-isdisabled": "1"}, {"data-isprivate": "true"}, {"data-visibility": "friends"},
                     {"data-disabled": ""}, {"data-private": "1"}, {"data-self-only": "true"}):
            self.assertIsNone(share_url({"data-share-url": SHARE, **flag}))

    def test_invalid_hosts_paths_and_codes(self):
        for raw in ("http://weixin.qq.com/sph/Card", "https://weixin.qq.com.evil.example/sph/Card",
                    "https://user@weixin.qq.com/sph/Card", "https://weixin.qq.com@evil.example/sph/Card",
                    "https://weixin.qq.com:443/sph/Card", "https://wei\nxin.qq.com/sph/Card",
                    "https://weixin.qq.com\\@evil.example/sph/Card", "https://[bad/sph/Card",
                    SHARE + "/extra", SHARE + "%2Fextra", SHARE + "A" * 129, PREVIEW + "%2Fextra"):
            with self.subTest(raw=raw):
                self.assertIsNone(share_url({"data-share-url": raw}))

    def test_descriptions_longer_than_a_title_stay_with_the_correct_card(self):
        from content_archive import article
        from content_archive.readers import wechat

        first = "考古发现" * 31 + "第一段"
        second = "考古发现" * 31 + "第二段"
        body = (f'<p>{FILLER}</p><mp-common-videosnap data-type="video" data-desc="{first}">'
                f'</mp-common-videosnap><mp-common-videosnap data-type="video" data-desc="{second}" '
                f'data-share-url="{SHARE}"></mp-common-videosnap>')
        page = article.extract_page(article_html(body=body))
        wechat._link_embeds(page, SHORT_CANONICAL)
        self.assertEqual([v["title"] for v in page.videos], [first, second])
        self.assertIn(first, page.markdown)
        self.assertLess(page.markdown.index(second), page.markdown.index(SHARE))
        self.assertEqual(page.markdown.count(SHARE), 1)
        item = article.video_info("mp-common-videosnap", {"data-desc": second + " " + COVER})
        self.assertNotIn("SECRET", item["title"])


class BodyShare(ArchiveCase):
    """A publisher can list the Channels URL outside the embedded tag."""
    caption = "同一段影像在不同地点的现场记录，第一集。"

    def article(self, line="视频号：" + SHARE, extra="", cards=1, caption=None, author="发布者"):
        tag = (f'<mp-common-videosnap data-type="video" data-nickname="{author}" '
               f'data-desc="{caption or self.caption}" data-id="UNSAVED" data-url="{COVER}" '
               f'{extra}></mp-common-videosnap>')
        return page(article_html(body=f'<p>{FILLER}</p>{tag * cards}<p>{line}</p>'))

    def test_article_verifies_one_explicit_link_without_claiming_a_video(self):
        import json
        wire = online(self, {SHORT_CANONICAL: self.article(), API: preview(description=self.caption)})
        row = self.save(SHORT_CANONICAL)["items"][0]
        body, meta = self.item(row)
        self.assertEqual(wire.urls, [SHORT_CANONICAL, "https://" + API])
        self.assertEqual(json.loads(wire.seen[1][2]), {"baseReq": {"generalToken": ""}, "shortUri": "Card_39-x"})
        self.assertIn("[原文所列视频号（账号和说明相符）](" + SHARE + ")", body)
        self.assertIn("视频号：https://weixin.qq.com/sph/Card", body)
        self.assertIn("video:unavailable", row["missing"])
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(meta["videos"], [])
        self.assertNotRegex(body + str(meta), "UNSAVED|SECRET|dynamicExportId")
        self.assertEqual(self.save(SHORT_CANONICAL)["counts"], {"links": 1, "existing": 1})
        self.assertEqual(len(wire.seen), 2)

    def test_only_full_save_discloses_the_first_party_metadata_check(self):
        wire = online(self, {})
        for option in ("all", "images", "none"):
            group = self.save(SHORT_CANONICAL, "--preview", "--media", option)["platforms"]["wechat"]
            self.assertEqual("channels.weixin.qq.com" in group["asks"], option == "all")
            self.assertNotIn("v.mtotech.com", group["asks"])
        self.assertFalse(wire.urls)

    def test_labelled_anchor_uses_only_the_canonical_share(self):
        line = '<a href="' + SHARE + '?from=SECRET">微信视频号</a>'
        wire = online(self, {SHORT_CANONICAL: self.article(line=line), API: preview(description=self.caption)})
        body, _ = self.item(self.save(SHORT_CANONICAL)["items"][0])
        self.assertIn("账号和说明相符", body)
        self.assertEqual(len(wire.urls), 2)
        self.assertNotIn("SECRET", body + str(wire.seen))

    def test_same_caption_wrong_author(self):
        source = self.article(author="另一位发布者")
        online(self, {SHORT_CANONICAL: source, API: preview(description=self.caption)})
        body, _ = self.item(self.save(SHORT_CANONICAL)["items"][0])
        self.assertNotIn("账号和说明相符", body)

    def test_gallery_cannot_pass_as_a_video_with_the_same_caption(self):
        online(self, {SHORT_CANONICAL: self.article(), API: preview(description=self.caption, picInfo=[{}])})
        body, _ = self.item(self.save(SHORT_CANONICAL)["items"][0])
        self.assertNotIn("账号和说明相符", body)

    def test_text_only_keeps_visible_label_without_a_lookup(self):
        wire = online(self, {SHORT_CANONICAL: self.article()})
        body, _ = self.item(self.save(SHORT_CANONICAL, "--media", "none")["items"][0])
        self.assertNotIn("账号和说明相符", body)
        self.assertEqual(wire.urls, [SHORT_CANONICAL])

    def test_refusal_preserves_article_and_rests_only_channels(self):
        wire = online(self, {SHORT_CANONICAL: self.article(), API: preview(status=429)})
        row = self.save(SHORT_CANONICAL)["items"][0]
        body, _ = self.item(row)
        self.assertIn(self.caption, body)
        self.assertNotIn("账号和说明相符", body)
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(self.save(SHARE, code=None)["items"][0]["reason"], "resting")
        self.assertEqual(wire.urls, [SHORT_CANONICAL, "https://" + API])

    def test_wrong_description_cannot_qualify_the_same_author(self):
        wire = online(self, {SHORT_CANONICAL: self.article(), API: preview(description=self.caption.replace("一", "二"))})
        body, _ = self.item(self.save(SHORT_CANONICAL)["items"][0])
        self.assertEqual(len(wire.urls), 2)
        self.assertNotIn("账号和说明相符", body)
        self.assertIn("回到原文", body)

    def test_ambiguous_restricted_unlabelled_and_non_video_candidates_do_not_call_preview(self):
        from content_archive.net import Session
        from content_archive.readers import wechat
        from unittest.mock import Mock
        cases = [
            dict(line=SHARE), dict(line="视频号：https://example.org/?url=" + SHARE),
            dict(line="视频号：" + SHARE + "/more"), dict(line="视频号：" + SHARE + "</p><p>视频号：" + SHARE + "2"),
            dict(line="视频号：" + SHARE + "?token=SECRET"), dict(cards=2), dict(caption="点击观看"),
            dict(extra='data-isprivate="1"'), dict(extra='data-isselfsee="1"'),
            dict(extra='data-isdisabled="1"'), dict(extra='data-forbid-download="1"'),
            dict(extra='data-errortips="不可查看"'), dict(extra='data-type="live"'),
            dict(extra=f'data-share-url="{SHARE}" data-sharelink="{SHARE}2"'),
            dict(extra=f'data-share-url="{SHARE}3"'), dict(extra='data-mediatype="2"'),
        ]
        online(self, {SHORT_CANONICAL: [self.article(**kw) for kw in cases]})
        for case in cases:
            with self.subTest(case=case):
                session = Session(wechat.HOSTS)
                probe = session.memory["channels_preview"] = Mock(return_value=None)
                post = wechat.read(identify(SHORT_CANONICAL), session)
                probe.assert_not_called()
                self.assertNotIn("账号和说明相符", post.body)
                session.close()

    def test_supplied_share_requires_an_article_and_one_canonical_link(self):
        wire = online(self, {})
        for args in [(SHARE,), (SHORT_CANONICAL, SHORT_CANONICAL), (SHORT_CANONICAL, "--media", "none"),
                     (SHORT_CANONICAL, "--channels-share", SHARE)]:
            result = self.save(*args, "--channels-share", SHARE, code=2)
            self.assertEqual(result["error"], "invalid_option")
        for raw in ("https://weixin.qq.com.evil.test/sph/abc", "http://weixin.qq.com/sph/abc",
                    "https://weixin.qq.com/sph/abc/extra", "https://other.example/?q=" + SHARE):
            self.assertEqual(self.save(SHORT_CANONICAL, "--channels-share", raw, code=2)["error"], "invalid_option")
        self.assertFalse(wire.urls)

    def test_separate_public_link_is_marked_as_supplied_and_never_sent_to_resolver(self):
        wire = online(self, {SHORT_CANONICAL: self.article(line="原文只有卡片"), API: preview(description=self.caption)})
        row = self.save(SHORT_CANONICAL, "--channels-share", SHARE + "?from=SECRET")["items"][0]
        body, meta = self.item(row)
        self.assertIn("[另附视频号（账号和说明相符）](" + SHARE + ")", body)
        self.assertNotIn("原文所列", body)
        self.assertEqual({**meta["channels_reference"], "card": ""}, {"url": SHARE, "source": "provided", "card": ""})
        self.assertEqual(row["channels_check"], "matched")
        self.assertIn("video:unavailable", row["missing"])
        self.assertEqual(wire.urls, [SHORT_CANONICAL, "https://" + API])
        self.assertNotIn("SECRET", str(wire.seen) + str(meta) + body)

    def test_supplied_mismatch_leaves_no_candidate_in_the_library(self):
        online(self, {SHORT_CANONICAL: self.article(line="原文只有卡片"), API: preview(description=self.caption + "新版")})
        row = self.save(SHORT_CANONICAL, "--channels-share", SHARE)["items"][0]
        body, meta = self.item(row)
        self.assertEqual(row["channels_check"], "unmatched")
        self.assertNotIn(SHARE, body + str(meta))
        self.assertNotIn("channels_reference", meta)

    def test_conflicting_supplied_candidate_is_never_used(self):
        wire = online(self, {SHORT_CANONICAL: self.article()})
        row = self.save(SHORT_CANONICAL, "--channels-share", SHARE + "2")["items"][0]
        body, meta = self.item(row)
        self.assertNotIn(SHARE + "2", body + str(meta))
        self.assertEqual(wire.urls, [SHORT_CANONICAL])
        self.assertEqual(row["channels_check"], "unmatched")

    def test_saved_article_can_be_rechecked_with_a_separate_link(self):
        wire = online(self, {SHORT_CANONICAL: self.article(line="原文只有卡片"), API: preview(description=self.caption)})
        first = self.save(SHORT_CANONICAL)["items"][0]
        existing = self.save(SHORT_CANONICAL, "--channels-share", SHARE)["items"][0]
        self.assertEqual(existing["channels_check"], "not_checked")
        second = self.save(SHORT_CANONICAL, "--retry", "--channels-share", SHARE)["items"][0]
        self.assertEqual(first["path"], second["path"])
        self.assertEqual(second["channels_check"], "matched")
        self.assertEqual(wire.urls, [SHORT_CANONICAL, SHORT_CANONICAL, "https://" + API])
