# Yichen Content Archive

[简体中文](README.md) · [Changelog](CHANGELOG.md)

**Turn your Douyin favourites, Xiaohongshu collections and X bookmarks into a library of your own.** Text, pictures, videos and transcripts live on your computer and stay there when the original disappears. Your AI agent can then search and summarise them.

No API key, no payment, and your accounts are never used to fetch content. It is an Agent Skill for Claude Code, Codex and similar tools.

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
| Douyin | ✓ | ✓ whole picture posts | ✓ | |
| Xiaohongshu | ✓ | ✓ all | ✓ | ✓ |
| X | ✓ posts, threads, Articles | ✓ | ✓ | |
| WeChat articles | ✓ with layout | ✓ in place | | |
| Weibo | ✓ with the quoted original | ✓ | ✓ | |
| Bilibili | ✓ title and description | ✓ cover | ✓ 720p | |
| Kuaishou | ✓ | ✓ | ✓ | |
| TikTok | ✓ | ✓ | ✓ | ✓ |
| Instagram | ✓ | ✓ whole carousels | ✓ | |
| Threads | ✓ with threads | ✓ | ✓ | |

Checked against real public posts on 23 December 2026. Pages change. If one stops working, please [open an issue](https://github.com/mcncarl/yichen-content-archive/issues).

YouTube, Zhihu, WeChat Channels, Reddit, Facebook and LinkedIn are left out on purpose. Without signing in they give only part of a post.

## What you get

One folder per post, ready for Obsidian, with `content.md`, the pictures, the video and a transcript. `index.md` lists everything. Nothing is stored twice, an interrupted run goes on where it ended, and gaps are filled on the next run. Once you write a note into `content.md`, the program leaves that file alone. When an author rewrites a post, the version you saved stays beside the new one.

## Exporting favourites

Open your favourites page in a browser where you are signed in and run one small script. It scrolls the page, collects the links and saves them as a text file. An agent with a browser tool can do it for you, or paste it into the console yourself. X bookmarks can also come from [Field Theory](https://github.com/afar1/fieldtheory-cli). [Steps (Chinese)](skills/yichen-content-archive/references/favorites.md)

## Transcripts

Captions of Xiaohongshu and TikTok are stored directly. Other videos go through the separate free Skill [yichen-asr](https://github.com/mcncarl/yichen-skills) with Whisper on your own computer. It runs only when you ask.

## Privacy

- Your lists and files stay on your computer. There is no server and no tracking.
- Requests go only to the platform of the link. X is the one exception. It is read through the public [FxTwitter](https://github.com/FxEmbed/FxEmbed) service, which learns which posts were read.
- No cookies are read and no logins are stored. Sharer details are removed from links.
- Verification pages are never bypassed. The platform rests and the next run continues.

The content belongs to its authors. Keep it for personal study and ask before you publish it again.

## Command line

```bash
cd skills/yichen-content-archive/scripts
python3 archive.py save "LINK" --media images
python3 archive.py save --from bookmarks.txt --preview
python3 archive.py search pricing --platform x
```

`--help` describes every option in English. Reports and stored files use Chinese labels, and your agent translates them for you.

## Contributing

Tests run offline and need no account: `python3 -m unittest discover -s tests -t .`

Each platform is one small file in `readers/`. Please add a test with invented content for every fix.
