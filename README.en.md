# Yichen Content Archive

[简体中文](README.md) · [Changelog](CHANGELOG.md)

**Turn your Douyin favourites, Xiaohongshu collections and X bookmarks into a library of your own.** Text, pictures, videos and transcripts live on your computer and stay there when the original disappears. Your AI agent can then search and summarise them.

Use this Skill in Claude Code, Codex or similar tools. Saving favourites and links, searching and summarising are free and need no API key.

What the free way cannot reach, such as the words of a WeChat Channels video or all posts of an account, can be bought. You see a free quote first and nothing is charged without your approval. See [paid gaps](#paid-gaps).

**Free for personal, non-commercial use.** Get prior written permission before using this Skill for company operations, internal business workflows run by staff or agents, client work or other commercial purposes, even without resale. Use the contact details in the [license](LICENSE) and describe who will use it and for what purpose.

This Skill includes archiving and bookmark export. Yichen Research's MIT license covers its own code. Reused code and external tools retain their respective terms. See [sources and notices](THIRD_PARTY_NOTICES.md).

## Install

```bash
npx skills add mcncarl/yichen-content-archive
```

You need Python 3.9 or newer, and [Node.js](https://nodejs.org) for the command above. Without Node.js, copy the folder `skills/yichen-content-archive` into the skills directory of your agent. Open a new chat after installing.

## Just ask

> Save this post with its video: (link)

> Export my X bookmarks, store them locally and transcribe the videos.

> Find everything I saved about pricing. List each point with its source link.

## Platforms

| Platform | Text | Pictures | Video | Own captions |
| --- | --- | --- | --- | --- |
| Douyin | ✓ | ✓ galleries | ✓ | |
| Xiaohongshu | ✓ | ✓ all | ✓ | ✓ |
| X | ✓ posts, threads, Articles | ✓ | ✓ optional higher quality | |
| WeChat articles | ✓ with layout | ✓ in place | accessible Tencent embeds, accessible native video | |
| Weibo | ✓ quoted original and public headline articles | ✓ | ✓ | |
| Bilibili | ✓ videos and public columns | ✓ cover and inline | ✓ optional higher quality | public CC when available |
| Kuaishou | ✓ | ✓ | ✓ | |
| TikTok | ✓ | ✓ | ✓ | ✓ |
| Instagram | ✓ | ✓ whole carousels | ✓ | |
| Threads | ✓ with threads | ✓ | ✓ | |
| YouTube | title and description | cover | individual videos, Shorts | when available |
| Facebook | public post, description | photos, cover | public videos | when available |
| LinkedIn | public posts and Pulse articles | photos | accessible native videos | |
| Reddit | historical PullPush snapshot | photos, gallery | native video with audio when available | |
| Zhihu | Daily. Answers and columns mostly require a login, their text can be bought | photos | | |
| WeChat Channels | caption, author, counts. Transcripts can be bought | cover | not offered | |

The 16 readers accept links to individual works. A card or excerpt is marked incomplete. Long Douyin articles cannot be read. Only Douyin, Xiaohongshu and X have favourites export. Pages change. If one stops working, please [open an issue](https://github.com/mcncarl/yichen-content-archive/issues).

Install `yt-dlp` for YouTube, Facebook and Tencent Video embeds in WeChat articles and `ffmpeg` with `ffprobe` for media processing. Run `status` to check availability. Use `--high-quality` to request higher resolution for new X, Bilibili or Kuaishou videos, subject to platform and size limits.

WeChat articles keep their layout. Embedded Tencent videos and native WeChat videos are downloaded when they are accessible. A Channels card keeps its account, caption and a way back to the article. For an article stored earlier, add `--retry` to look for its videos.

## What you get

One folder per post, ready for Obsidian, with `content.md`, the pictures, the video and a transcript. `index.md` lists everything. Nothing is stored twice, an interrupted run goes on where it ended, and gaps are filled on the next run. Once you write a note into `content.md`, the program leaves that file alone. When an author rewrites a post, the version you saved stays beside the new one.

## Exporting favourites

Open your favourites page in a browser where you are signed in and run one small script. It scrolls the page, collects the links and saves them as a text file. An agent with a browser tool can do it for you, or paste it into the console yourself. X bookmarks can also come from [Field Theory](https://github.com/afar1/fieldtheory-cli). [Steps (Chinese)](skills/yichen-content-archive/references/favorites.md)

## Transcripts

Existing captions take priority. Install a compatible [yichen-asr](https://github.com/mcncarl/yichen-skills/tree/main/yichen-asr) to transcribe missing captions. Choose local `--transcribe whisper` or, with approval, `--transcribe doubao` (Volcengine) or `--transcribe stepfun`. Cloud providers receive audio and may charge your account. No automatic switching. Check the provider before repeating an uncertain submission. For commercial use, confirm that your authorization covers yichen-asr.

## Paid gaps

[SocialBatchAPI](https://socialbatchapi.com/?utm_source=content_archive&utm_medium=readme) is a paid service I run. The Skill works without it and does not recommend it on its own. When you ask how to get something it cannot reach, it quotes first.

| You want | You get | About |
| --- | --- | --- |
| What is said in a WeChat Channels video | transcript, caption, counts | $0.06 up to one minute, then $0.005 a minute |
| A Zhihu answer or column you cannot open | full text without pictures and formatting | $0.006 |
| Recent posts of an account | a list of links. Links of Douyin, WeChat articles and most other platforms can then be saved for free. Xiaohongshu, Zhihu and Channels lists cannot, and the quote says so | Douyin $0.01 for 20, WeChat articles $0.026 for 30 |
| Words of many videos without captions | transcripts | Douyin $0.01 up to one minute |

Prices of December 2026. The [price list](https://socialbatchapi.com/pricing?utm_source=content_archive&utm_medium=readme) and your quote decide. `quote` sends public links to SocialBatchAPI, needs no key and is free. `fill` places an order with the limit you approved, which the service enforces. Items that fail cost nothing. After a dropped connection the same command looks up the first order and never pays twice. Your key stays in the environment variable `SOCIALBATCH_API_KEY`. You get text and numbers, never video files.

The archive stores no comments and does not search platforms for new posts. For those, [connect SocialBatchAPI to the AI assistant you use](https://socialbatchapi.com/integrations?utm_source=content_archive&utm_medium=readme). It quotes first there as well.

## Privacy

- Your lists and files stay on your computer. The Skill sends no usage data. Public links go to SocialBatchAPI only when you ask for a quote or an order.
- Requests reach the platform and its media networks. [FxTwitter](https://github.com/FxEmbed/FxEmbed) receives X post IDs. [PullPush](https://pullpush.io/) receives Reddit post IDs and may return older snapshots. Optional cloud transcription sends audio to the selected provider.
- No browser cookies are exported and no login is stored. Links are read without an account.
- Links to SocialBatchAPI carry a source tag that names this Skill and nothing about you.
- Verification pages are never bypassed. The platform rests and the next run continues.

Permission to use the software does not grant rights to the articles, images or media you save. Check your rights before republishing them or using them commercially.

## Command line

```bash
cd skills/yichen-content-archive/scripts
python3 archive.py save "LINK" --media images
python3 archive.py save --retry --transcribe whisper "SAVED_WECHAT_ARTICLE_LINK"
python3 archive.py save --from bookmarks.txt --preview
python3 archive.py search pricing --platform x
python3 archive.py quote "CHANNELS_LINK"
python3 archive.py fill "CHANNELS_LINK" --max-credits 1290
```

`--help` describes every option in English. Reports and stored files use Chinese labels, and your agent translates them for you.

## Contributing

Tests run offline and need no account: `python3 -m unittest discover -s tests -t .`

Each platform is one small file in `readers/`. Please add a test with invented content for every fix.
