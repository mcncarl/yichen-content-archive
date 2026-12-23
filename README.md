# 内容归档 · Yichen Content Archive

[English](README.en.md) · [更新记录](CHANGELOG.md)

**把抖音收藏、小红书收藏、X 书签存成自己的资料库。** 文字、图片、视频、文字稿都在你自己的电脑上，原帖删了也还在。之后让 AI 帮你找，帮你总结。

在 Claude Code、Codex 等工具里说一句话就能用。保存公开链接不需要 API Key，也不会用你的账号抓取内容。

**个人非商业使用免费。** 公司内部运营、员工或内部 Agent 用于业务、客户交付及其他商用，均须事先取得书面授权，即使不对外销售也一样。请按 [许可协议](LICENSE) 中的联系方式申请，并说明使用主体和用途。

本 Skill 包含内容归档和收藏导出。Yichen Research 的 MIT 许可仅适用于其授权的代码。沿用的代码和外部工具各自遵循原许可，详见[来源与许可声明](THIRD_PARTY_NOTICES.md)。

```mermaid
flowchart LR
  A["抖音收藏"] --> L["链接清单"]
  B["小红书收藏"] --> L
  C["X 书签"] --> L
  D["随手给的链接"] --> S
  L --> S["存到本地<br/>文字、图片、视频"]
  S --> T["视频转成文字稿"]
  T --> Q["让 AI 搜索和总结"]
```

## 安装

```bash
npx skills add mcncarl/yichen-content-archive
```

电脑上要有 Python 3.9 或更新的版本，上面这条命令还要用到 [Node.js](https://nodejs.org)。不想装 Node.js，就把 `skills/yichen-content-archive` 整个文件夹复制到你的 Agent 的 skills 目录里，效果一样。装好后新开一个对话。

## 直接说就行

> 把这条存下来，视频也要：（贴上链接）

> 帮我导出抖音收藏，全部存到本地，视频转成文字稿。

> 在我存过的内容里找讲定价的，列出每条的观点和来源链接。

## 能存哪些平台

| 平台 | 文字 | 图片 | 视频 | 自带字幕 |
| --- | --- | --- | --- | --- |
| 抖音 | ✓ | ✓ 图文全部图片 | ✓ | |
| 小红书 | ✓ | ✓ 全部图片 | ✓ | ✓ |
| X | ✓ 帖子、串文、长文 | ✓ | ✓ 最高 720P | |
| 公众号 | ✓ 保留排版 | ✓ 在原来的位置 | | |
| 微博 | ✓ 含转发的原文 | ✓ | ✓ | |
| B 站 | ✓ 标题和简介 | ✓ 封面 | ✓ 最高 720P | |
| 快手 | ✓ | ✓ | ✓ | |
| TikTok | ✓ | ✓ | ✓ | ✓ |
| Instagram | ✓ | ✓ 图集全部图片 | ✓ | |
| Threads | ✓ 含串文 | ✓ | ✓ | |

2026-12-23 用真实公开内容逐个平台试过。平台会改版，哪天某个平台存不了，请[提一个 Issue](https://github.com/mcncarl/yichen-content-archive/issues)。每个平台的细节见[平台说明](skills/yichen-content-archive/references/platforms.md)。

YouTube、知乎、视频号、Reddit、Facebook 和 LinkedIn 没有放进来。它们不登录就存不全，做一半不如不做。

## 存下来是什么样

每条内容一个文件夹，能直接放进 Obsidian：

```text
content-archive/
├── index.md                 目录，先打开它
└── items/douyin/2026-02-28-标题-7611845735025364265/
    ├── content.md           正文，图片、视频和文字稿都从这里点得到
    ├── transcript.txt       文字稿
    ├── cover.jpg
    └── video.mp4
```

存过的不会重复存，中断了下次接着存，缺的图片和视频会自动补。你在 `content.md` 里写了笔记，程序就不会再动它。作者后来改了文字，你当初存的那一版也会留着。

## 收藏是怎么导出来的

在你自己已经登录的浏览器里打开收藏页，运行一小段脚本。它只是把页面往下滚，把作品链接记下来，最后存成一个文本文件。Agent 有浏览器工具时可以替你做，没有时自己粘贴一次也行，两分钟左右。步骤见[导出收藏](skills/yichen-content-archive/references/favorites.md)。

装了 [Field Theory](https://github.com/afar1/fieldtheory-cli) 的话，X 书签可以直接从它的本机数据里读。

## 视频转文字

小红书和 TikTok 自带的字幕会直接存下来。其他视频可按需调用另行安装的 [yichen-asr](https://github.com/mcncarl/yichen-skills/tree/main/yichen-asr)。本机 Whisper 转写不产生 API 费用，首次使用需下载模型。商用时请确认书面授权也覆盖 yichen-asr。

## 常见问题

**会不会影响我的账号？** 存内容时不登录，用的是任何人都能打开的公开页面，和你的账号没有关系。只有导出收藏那一步在你自己的浏览器里进行，相当于你自己往下翻。

**几百条要多久？** 抖音每条之间停 4 秒，算上下载，一百条大约十几分钟。平台嫌快时会先让这个平台歇半小时，再接着存。它不会去绕过验证。

**占多大地方？** 视频大约每分钟 10 MB。只想要文字和图片，跟 Agent 说一声就行。也可以指定存到外接硬盘。

**为什么有的收藏存不下来？** 作者删了、设成私密、小红书的链接过期了，或者是抖音的“文章”，它要登录才给看。这些会列在目录最后，写明原因。

**图片里的字能搜到吗？** 搜不到，只搜标题、正文和文字稿。图文笔记的内容常常在图上，让 AI 打开那几张图看就行。

**抖音视频有水印吗？** 有。存的是网页分享版，画面上带抖音的水印。

## 隐私

- 收藏清单和存下来的内容只在你的电脑上，没有服务器，没有统计。
- 只访问你给的链接所在的平台，和平台自己转交过去的下载网络。X 要经过公共接口 [FxTwitter](https://github.com/FxEmbed/FxEmbed)，它会知道读了哪几条帖子。
- 不读 Cookie，不保存登录信息。链接里的分享人信息会去掉。
- 不会删除你的文件。

本工具的商用授权不包含所保存文章、图片、音视频的版权许可。转载或商用这些内容前，请另行确认你有相应权利。

## 自己敲命令

```bash
cd skills/yichen-content-archive/scripts
python3 archive.py save "链接" --media images
python3 archive.py save --from 抖音收藏-2026-12-23.txt --preview
python3 archive.py search 定价 --platform douyin
python3 archive.py status
```

全部选项和状态说明见[资料库说明](skills/yichen-content-archive/references/library.md)。

## 同一作者的其他工具

- [Yichen Research](https://github.com/mcncarl/yichen-research-skill)：做调研，从找资料到写报告。
- [yichen-skills](https://github.com/mcncarl/yichen-skills)：其他 Skill 的合集。
- [公众号归档](https://yichen.ai/products/skills/wechat-archive/)：按账号整理公众号历史文章，本机运行，买断。
- [SocialBatchAPI](https://socialbatchapi.com/zh)：在程序里批量取社媒数据，按量计费。

## 参与开发

测试全部离线，不需要账号：

```bash
python3 -m unittest discover -s tests -t .
```

每个平台是 `readers/` 下的一个小文件，改版时只动那一个。提交前请补一条能复现问题的测试，内容用编的，不要放真实用户的帖子。
