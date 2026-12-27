# 内容归档 · Yichen Content Archive

[English](README.en.md) · [更新记录](CHANGELOG.md)

**这是一个 Skill，装进 Claude Code、Codex 等工具就能用。** 它把抖音收藏、小红书收藏、X 书签存成你自己的资料库。文字、图片、视频、文字稿都在你自己的电脑上，原帖删了也还在。之后让 AI 帮你找，帮你总结。

存收藏、存 16 个平台的链接、搜索和总结，说一句话就行，都免费，不需要 API Key。

免费拿不到的，比如小红书评论区、视频号里说了什么、博主的报价，可以选择付费拿到，先报价，你同意了才扣费。见[付费补全](#免费拿不到的可以付费补)。

**个人非商业使用免费。** 公司内部运营、员工或内部 Agent 用于业务、客户交付及其他商用，均须事先取得书面授权，即使不对外销售也一样。请按 [许可协议](LICENSE) 中的联系方式申请，并说明使用主体和用途。

本 Skill 包含内容归档和收藏导出。Yichen Research 的 MIT 许可仅适用于其授权的代码。沿用的代码和外部工具各自遵循原许可，详见[来源与许可声明](THIRD_PARTY_NOTICES.md)。

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 460, "diagramPadding": 80}}}%%
flowchart TD
    A["<b>整个收藏夹</b><br/>抖音收藏、小红书收藏、X 书签<br/>一次导出，逐条存下"]:::free
    B["<b>单条链接，支持 16 个平台</b><br/>抖音、小红书、X、公众号、微博、B 站<br/>快手、视频号、知乎、TikTok、Instagram、Threads<br/>YouTube、Facebook、LinkedIn、Reddit"]:::free
    E[("<b>你电脑上的资料库</b><br/>文字、图片、视频，视频还能转成文字稿<br/>原帖删了也还在")]:::lib
    F["<b>随时搜</b><br/>标题、正文、文字稿都能搜"]:::free
    G["<b>让 AI 总结</b><br/>每条观点都带来源链接"]:::free
    S["<b>还想要更多？接上 SocialBatchAPI</b><br/>在你的 AI 助手里直接问，先看价格，你同意才扣费<br/>新账号可领试用积分"]:::key
    P1["<b>看真实评论</b><br/>小红书、抖音评论区<br/>买过的人到底怎么说"]:::paid
    P2["<b>批量找素材</b><br/>公众号文章批量抓取<br/>视频号长视频转文字<br/>同行账号最近发了什么"]:::paid
    P3["<b>找博主，先看报价</b><br/>小红书蒲公英、抖音星图<br/>挂牌报价、粉丝画像"]:::paid

    A -->|免费存| E
    B -->|免费存| E
    E -->|免费用| F
    E -->|免费用| G
    E -.->|按需付费| S
    F ~~~ S
    G ~~~ S
    S --> P1
    S --> P2
    S --> P3

    classDef free fill:#e6f4ea,stroke:#34a853,color:#1e3a26
    classDef lib fill:#e3edfd,stroke:#4285f4,color:#15305e
    classDef key fill:#f9b66b,stroke:#d97706,color:#3d2300
    classDef paid fill:#fdebd3,stroke:#e8912d,color:#5a3300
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
| 抖音 | ✓ | ✓ 图文图片 | ✓ | |
| 小红书 | ✓ | ✓ 全部图片 | ✓ 含可获取的实况片段 | ✓ |
| X | ✓ 帖子、串文、长文 | ✓ | ✓ 可选更高清 | |
| 公众号 | ✓ 保留排版 | ✓ 在原来的位置 | 尝试保存嵌入的腾讯视频和微信原生视频 | |
| 微博 | ✓ 含转发原文、公开头条文章 | ✓ | ✓ | |
| B 站 | ✓ 标题、简介、公开专栏 | ✓ 封面、正文图 | ✓ 可选更高清 | 公开分集 CC |
| 快手 | ✓ | ✓ | ✓ 可选更高清 | |
| TikTok | ✓ | ✓ | ✓ | ✓ |
| Instagram | ✓ | ✓ 图集全部图片 | ✓ | |
| Threads | ✓ 含串文 | ✓ | ✓ | |
| YouTube | 标题、简介 | 封面 | 公开单条、Shorts | 有则保存 |
| Facebook | 公开帖子、视频说明 | 可用配图、封面 | 公开视频 | 有则保存 |
| LinkedIn | 公开动态、Pulse 文章 | 配图 | 可访问的原生视频 | |
| Reddit | PullPush 公开快照 | 原生图片、图集、正文插图 | 原生视频，尝试合并音轨 | |
| 知乎 | 日报全文。回答和专栏多数要登录，可付费补文字 | 可用配图 | | |
| 视频号 | 说明、作者和互动数，文字稿可付费补 | 封面 | 不提供 | |

给一条链接就能存。Reddit 读的是公开快照，可能过时。抖音的长“文章”读不到。收藏导出仍限抖音、小红书和 X。平台会改版，哪天某个平台存不了，请[提一个 Issue](https://github.com/mcncarl/yichen-content-archive/issues)。每个平台的细节见[平台说明](skills/yichen-content-archive/references/platforms.md)。

公众号文章先存正文，再下载文章里的腾讯视频和微信原生视频。文章里的视频号卡片保留账号、说明和回看入口。如果正文另列了视频号短链，会向微信核对账号和说明，相符才放到卡片旁边。

YouTube、Facebook 和公众号内嵌的腾讯视频解析依赖本机 `yt-dlp`。视频合并与校验需要 `ffmpeg` 和 `ffprobe`。用 `status` 检查工具。缺少工具时，可能只存到预览或正文。给新链接加 `--high-quality` 可让 X、B 站和快手尝试更高画质，实际分辨率取决于平台和文件大小限制。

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

优先保存平台已有字幕，已存文字稿不会重复转写。没有字幕时可选装 [yichen-asr](https://github.com/mcncarl/yichen-skills/tree/main/yichen-asr)。按所装版本确认支持的后端，商用前核对转写授权。

- `--transcribe whisper` 在本机转写，首次使用需要模型。遇到异常长的连续重复，按时间码局部重听，无法确认时保留原始稿并标注待复核。
- `--transcribe doubao` 使用豆包（火山引擎），要求支持豆包的 yichen-asr。
- `--transcribe stepfun` 使用阶跃，要求已配置阶跃转写后端。

后两种会向相应服务商发送音频，可能计费。只有明确同意服务和费用后才选。不会自动切换供应商。提交结果不明时先查服务商任务或账单。命令行只传引擎名，密钥由本机凭据管理工具注入。

## 免费拿不到的，可以付费补

[SocialBatchAPI](https://socialbatchapi.com/zh?utm_source=content_archive&utm_medium=readme) 是逸尘做的付费服务，这个 Skill 也是逸尘做的。归档不会主动推荐它。你问怎么拿到时，Agent 会先免费报价，你说可以才下单。不用它也不影响其他功能。

下面是 2026 年 12 月的价格，以[价目页](https://socialbatchapi.com/zh/pricing?utm_source=content_archive&utm_medium=readme)和当次报价为准。用谷歌、GitHub、Gmail、QQ 邮箱或 Outlook 注册的新账户送 5,000 积分，值 0.5 美元。

### 在归档里直接补

结果存回同一个资料库。

| 想要什么 | 拿到什么 | 大约多少钱 |
| --- | --- | --- |
| 视频号长视频转文字 | 完整文字稿、说明、互动数 | 1 分钟以内 0.06 美元，之后每分钟 0.005 美元，60 分钟 0.35 美元 |
| 公众号文章批量抓取 | 一个号最近的文章清单，正文和图片再免费逐篇存 | 30 篇 0.026 美元 |
| 同行账号最近发了什么 | 作品清单。清单里的抖音、B 站、X、微博等链接，免费逐条存 | 抖音 20 条 0.01 美元 |
| 读不到的知乎回答、专栏 | 全文文字，不含配图和排版 | 0.006 美元 |
| 很多视频没字幕，电脑转得慢 | 文字稿 | 抖音 1 分钟以内 0.01 美元 |

- 报价会把公开链接发给 SocialBatchAPI，不需要密钥，也不扣费。
- 下单时带上你同意的上限，由服务端保证不超过。没取到的条目不收费。
- 网络断了不会重复扣费。再跑一次同样的命令，会先按单号查到原来那一单。
- 视频超过 15 分钟的，告诉 Agent 大概多长，它会按时长重新报价。没充过值的账户，要先充值一次才能转这么长的。
- 密钥放在环境变量 `SOCIALBATCH_API_KEY` 里，不会写进资料库，也不要贴进对话。
- 只给文字和数据，不给视频文件。
- 小红书、知乎和视频号的账号清单只有标题和链接，这些链接免费打不开或只能存到卡片，要正文还得逐条付费。报价时会先告诉你。

> 这条视频号讲了什么？（贴上链接）

> 把这个公众号最近 30 篇都存下来。（贴上其中一篇的链接）

### 接进 AI 助手再问

归档不存评论，不查博主报价，也不去平台上搜新内容。需要这些，可以把 SocialBatchAPI [接进你在用的 AI 助手](https://socialbatchapi.com/zh/integrations?utm_source=content_archive&utm_medium=readme)，一样先报价，你同意才扣费。

| 想要什么 | 拿到什么 | 大约多少钱 |
| --- | --- | --- |
| 小红书评论区 | 一篇笔记的 100 条评论 | 0.35 美元 |
| 抖音评论区 | 一条视频的 100 条评论 | 0.025 美元 |
| 抖音星图的博主报价 | 一位博主各种合作形式的挂牌报价 | 0.002 美元 |
| 小红书蒲公英的博主报价 | 一位博主的图文和视频挂牌报价、粉丝数、阅读中位数 | 0.064 美元 |

星图和蒲公英给的是挂牌价，不是成交价。没入驻蒲公英的博主，查了也收费。没入驻星图的不收费。

> 这篇笔记的评论里，大家都在抱怨什么？（贴上链接）

> 这几位博主在星图上报价多少？（贴上主页链接）

## 常见问题

**会不会影响我的账号？** 存链接不登录，用不到你的账号。只有导出收藏会用你自己已经登录的浏览器打开收藏页。

**几百条要多久？** 抖音每条之间停 4 秒，算上下载，一百条大约十几分钟。平台嫌快或要求验证时，会先让这个平台歇半小时，再接着存。它不会去绕过验证。实测一个公众号的 30 篇，中间歇了一次，全部存下。

**占多大地方？** 视频大约每分钟 10 MB。只想要文字和图片，跟 Agent 说一声就行。也可以指定存到外接硬盘。

**为什么有的收藏存不下来？** 作者删了、设成私密、小红书的链接过期了，或者它是抖音的长“文章”。这些会列在目录最后，写明原因。

**图片里的字能搜到吗？** 搜不到，只搜标题、正文和文字稿。图文笔记的内容常常在图上，让 AI 打开那几张图看就行。

**抖音视频有水印吗？** 有。存的是网页分享版，画面上带抖音的水印。

## 隐私

- 收藏清单和存下来的内容只在你的电脑上，Skill 不收集使用数据。
- 归档请求会发给平台及媒体分发网络。读取 X 时 [FxTwitter](https://github.com/FxEmbed/FxEmbed) 会收到帖子编号。读取 Reddit 时 [PullPush](https://pullpush.io/) 会收到帖子编号。云端转写会把声音发给所选服务商。
- 只有你选择报价或付费补全时，相关公开链接才会发给 SocialBatchAPI。存下来的内容不会上传。
- 指向 SocialBatchAPI 的链接带来源标记，只写明来自这个 Skill，不含你的任何信息。
- 不导出浏览器 Cookie，不保存登录凭据。
- 不会删除你的文件。

本工具的商用授权不包含所保存文章、图片、音视频的版权许可。转载或商用这些内容前，请另行确认你有相应权利。

## 自己敲命令

```bash
cd skills/yichen-content-archive/scripts
python3 archive.py save "链接" --media images
python3 archive.py save --retry --transcribe whisper "已存的公众号文章链接"
python3 archive.py save --from 抖音收藏-2026-12-23.txt --preview
python3 archive.py search 定价 --platform douyin
python3 archive.py status
python3 archive.py quote "视频号链接"
python3 archive.py fill "视频号链接" --max-credits 1290
```

全部选项和状态说明见[资料库说明](skills/yichen-content-archive/references/library.md)。

## 同一作者的其他工具

- [Yichen Research](https://github.com/mcncarl/yichen-research-skill)：做调研，从找资料到写报告。
- [yichen-skills](https://github.com/mcncarl/yichen-skills)：其他 Skill 的合集。
- [公众号归档](https://yichen.ai/products/skills/wechat-archive/)：按账号整理公众号历史文章，本机运行，买断。
- [SocialBatchAPI](https://socialbatchapi.com/zh?utm_source=content_archive&utm_medium=readme)：批量取 16 个平台的公开数据，按量计费。

## 参与开发

测试全部离线，不需要账号：

```bash
python3 -m unittest discover -s tests -t .
```

每个平台是 `readers/` 下的一个小文件，改版时只动那一个。提交前请补一条能复现问题的测试，内容用编的，不要放真实用户的帖子。
