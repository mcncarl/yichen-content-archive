# 资料库说明

## 文件夹长什么样

```text
content-archive/
├── index.md              给人看的目录，先打开它
├── index.json            给 AI 和程序读的目录
├── unavailable.json      打不开的链接和原因
├── runs/                 每次运行的完整记录
├── lists/                付费取来的账号作品清单，用过才有
├── orders/               付费订单和原始结果，用过才有
└── items/
    └── douyin/
        └── 2026-02-28-标题-7611845735025364265/
            ├── content.md        正文。图片、视频、文字稿都从这里点得到
            ├── metadata.json     作者、时间、来源、互动数、缺了什么
            ├── transcript.txt    文字稿
            ├── cover.jpg
            ├── images/001.jpg
            └── video.mp4
```

- 每条内容自己说明自己。删掉一个文件夹，下次运行时目录会自动更新。想分类就在 `items/` 下面自己建文件夹，把整条拖进去，照样找得到，也不会重复存。
- 可以整个放进 Obsidian、同步盘或外接硬盘，里面全是相对路径。
- 笔记直接写在 `content.md` 里。改过的文件不会再被程序改写，后来补到的图片、视频和文字稿会放在旁边。`index.md` 每次都会重写，不要往里写。
- 以后补图片或视频时，如果作者已经改过文字，你当初存的那一版会留在旁边，文件名像 `content-2026-02-28.md`，搜索也找得到。作者后来删掉的图还留在正文末尾。
- 小红书的来源链接带着访问参数，没有它打不开。把资料库发给别人前留意这一点。

## 结果里的状态

`status` 的 `supported_platforms` 和 `transcribe_choices` 列出可选择的入口。是否安装工具看 `companions`，服务商账号与余额需另行核对。已有字幕会优先使用，未指定引擎时不启动语音识别。看到 `check_billing` 时先查服务商任务和账单。显式重试可能重新提交先前处理过的分段。

| `status` | 意思 | 怎么办 |
| --- | --- | --- |
| `saved` | 要的都存好了 | |
| `existing` | 以前存过，跳过 | |
| `incomplete` | 文字已存，还缺东西，见 `missing` | 网络错误下次自动补，预览卡片不会反复下载。云端转写状态不明时先核对账单 |
| `remaining` | 这次没轮到，或平台正在歇着（`resting`） | 按 `again` 做：`now` 现在再跑，`later` 等 `next` 里写的时间 |
| `unavailable` | 已删除、不公开或失效 | 记下来了，不再请求。想再试加 `--retry` |
| `failed` | 这次没取到 | 看 `message`。以后每次运行会再试，满三次就算打不开 |
| `filled` | 付费补到了 | 看 `credits` 和 `missing` |
| `unsupported` | 不是单条内容，或平台不支持 | 换链接 |
| `repeated` | 清单里重复了 | |

清单里先处理从来没试过的，再处理上次没存全的，最后才是失败过的，所以一条卡住不会耽误后面的。

## 原因

`missing` 里每一项是“类别:数量:原因”，例如 `images:2:timeout`。没存成的那条，原因写在 `reason` 里。

| 原因 | 意思 |
| --- | --- |
| `not_found`、`deleted_or_unavailable`、`link_invalid_or_expired` | 平台明确说已删除、不公开或链接失效 |
| `videos:1:not_found` | 作品还在，但平台不把这个视频文件给没登录的人。文字和封面照存 |
| `not_available` | 平台没有给出内容，也没说为什么。多半是删了或不公开，也可能是暂时不放行 |
| `account_migrated` | 公众号换了主体，新链接在 `migrated_to` 里 |
| `network_error`、`timeout`、`incomplete_download`、`certificate_error` | 网络问题，再跑一次。总是出现就检查网络、代理和系统时间 |
| `rate_limited`、`blocked_or_verification` | 平台嫌太快或要验证，自动歇半小时 |
| `resting` | 平台刚拒绝过或连不上，正在歇着，时间见 `next` |
| `login_required` | 平台要求登录，存不了 |
| `server_error` | 对方服务器出错，稍后再跑 |
| `http_error` | 平台没有接受这个请求 |
| `unexpected_response` | 页面和预期不一样。偶尔一条不要紧，同一平台连着出现就是改版了，先更新这个 Skill |
| `video_too_large` | 超过上限，确定要就加 `--max-video 1000`（单位 MB） |
| `out_of_time` | 这次的时间不够。放到后台跑，加 `--minutes 60` |
| `interrupted` | 处理到一半被中断，再跑一次 |
| `paid_run_interrupted` | 云端转写中断，可能已计费。先核对服务商任务和账单，确认允许再次提交后才加 `--retry` |
| `transcript:partial` | 多个视频或转写分段中有一部分未完成。保留可用文字，核对服务商任务和费用后再决定是否重转 |
| `share_link_needed` | 小红书链接缺少访问参数，重新复制 |
| `companion_missing`、`missing_dependency`、`missing_credential` | 转文字的工具没装好或没配好，按 `install` 里的命令安装，没有命令就看 yichen-asr 的说明 |
| `invalid_engine`、`provider_mismatch` | 引擎参数错误，或服务商回执与请求不符，先核对再处理 |
| `text:unverified` | 归档文字、特殊排版或代码未核实，请回看原文 |
| `text:embedded_card` | 微博头条文章含未完整保存的嵌入卡片 |
| `text:preview_only` | 只有预览或摘要，不能当作全文 |
| `video:unavailable`、`video:missing_dependency` | 没有可保存的正片，或缺少 yt-dlp 等本地工具 |
| `images:partial`、`cover:unavailable`、`audio:unknown`、`audio:unavailable` | 缺少部分图片、封面、音轨不确定或音频无法获取 |
| `source:pullpush_snapshot` | 来自 PullPush 的历史快照，时间和互动数据以快照为准 |
| `transcription_failed`、`tool_unavailable` | 转写程序出错或没启动起来 |
| `no_speech` | 没有识别出人声。不算缺失，结果里写成 `"speech": "none"`，目录里写“没有人声” |
| `write_failed`、`disk_low` | 磁盘写不进或快满了 |
| `host_not_allowed`、`unexpected_redirect` | 被转到了陌生的服务器，为安全没有下载 |
| `unexpected_type`、`image_too_large`、`image_limit` | 返回的不是图片或 MP4，单张图超过 30 MB，或超过 300 张 |
| `target_mismatch`、`parse_failed` | 返回了别的内容，或页面读不懂，没有保存 |
| `missing_content`、`content_too_short` | 公众号页面里没有正文，或只有几个字 |
| `members_only` | B 站大会员或充电内容 |
| `wrong_link_type`、`unsupported`、`unsupported_url`、`invalid_url` | 链接不指向单条作品，或不支持。抖音的长“文章”也算在里面，分享页不给正文 |
| `images:not_included` | 正文是付费补来的，只有文字。原文有图时请回看原文 |
| `over_limit`、`price_changed` | 可能超过同意的上限，或价格刚变。没有下单，重新 `quote` 再问用户 |
| `balance_low` | SocialBatchAPI 积分不够，没有扣费。`top_up` 是官方充值页，由用户自己决定 |
| `not_permitted` | 密钥的额度或权限不允许，没有扣费 |
| `order_running` | 已经下了单，结果还没取到。过几分钟用同样的命令再跑，会接着取 |
| `order_unknown` | 单子发出后没有回执。用同样的命令再跑会先查单，不会重复下单 |
| `result_gone` | 已经扣过费，但来取的时候结果过了保留期。试用账户保留 1 天，付费账户 3 天 |
| `paid_already` | 付过费但没能放进资料库，不会自动再买。原始结果在 `orders/` 里。用户明确要再买一次时加 `--rebuy` |
| `no_posts` | 这个账号没有返回公开的作品。查询本身可能已经扣费，看 `credits` |
| `icloud_only` | 资料库里有文件只在 iCloud 云端，看不出买过什么。先把整个资料库下载到本机，免得重复买 |
| `no_lock` | 资料库所在的磁盘不支持文件锁，两个任务可能重复下单，所以付费补全不在上面跑。免费归档不受影响 |

开始前就停下时，原因在 `error` 里：`busy` 是另一个任务正在写同一个资料库，`not_an_archive` 是那个文件夹里有别的东西，`no_archive` 是还没有资料库，`no_links` 和 `no_link_file` 是没给链接或文件读不到，`bookmarks_unavailable` 是 Field Theory 没给出书签，`invalid_option` 是选项写错了。

`limits` 记录来源说明和已知限制。

- `video:embedded` 表示正文里仍有未取得的嵌入视频，`audio_not_saved` 是文章里的音频，`svg_text_skipped` 是画在图形里的字。
- `video:members_only` 是大会员或充电才能看的视频，`video:login_required` 是要登录的视频。
- `part:2/10` 表示这是 10 集里的第 2 集，`thread:longer` 表示串文后面还有。
- `text:only_the_beginning` 表示微博全文没取到，只有开头。
- `article:` 开头表示 X 长文里有认不出的部分。

公众号文章保留回看链接，只有视频文件下载通过检查后才算保存正片。用原链接加 `--retry` 补查旧文的嵌入视频，需要文字稿时再指定 `--transcribe whisper` 或已获授权的云端引擎。检查 `missing`、`limits` 和实际文件，视频号卡片的分享入口只用于回看或另行归档。

默认完整保存时，若只有一张可核对的普通视频号卡片，正文单列“视频号”短链，程序会向微信官方预览查询一次。只传公开短码，账号与完整说明都相符才在卡片旁附上正文链接。链接冲突、受限、多卡、多条短链或预览失败时不关联。只保存文字或图片、离线预检都不会发起这次请求。仍缺正片时会报告 `video:unavailable`。

付费补全的每一单先写进 `orders/` 再发出。断线或中途停下以后，下次 `fill` 会先核对没结的单。对方收到了就把结果取回来，不再下单。对方没收到，那个单号当场作废，不会迟到，也不会替用户重发。取回来的原始结果也存在 `orders/` 里。服务那边只保留 1 天（试用账户）到 3 天（付费账户），所以没结的单要尽快再跑一次，记录也不要删。

- `charged_credits` 是这次报告的扣费，按整单计。扣了费的单一定会出现在某一次报告里，中途停下就由下一次补报。
- `still_open`（`status` 里叫 `open_orders`）是还没结的单和它们的上限。
- `of_which_ordered_earlier` 是以前下的单这次才结的积分，已经算在 `charged_credits` 里。这一部分用的是当时同意的上限，不占这次的 `--max-credits`。对应的条目带 `ordered_earlier`。
- 买来的文字不会盖掉已有的内容。用户改过 `content.md` 时，新买的正文存成旁边的 `content-bought.md`（结果里的 `bought_text`）。原来的文字或文字稿里有新的没有的内容时，旧的留在旁边，见 `earlier_text` 和 `earlier_transcript`。
- 磁盘满之类的原因没放进去的，下次 `fill` 会从 `orders/` 再放一次，不再扣费。
- 买过的正文被删了，对同一条再用 `save` 或 `fill`，会从 `orders/` 免费写回来，结果里带 `restored`。所以结了的单也建议留着。
- 买过什么只记在这个资料库里。换一个资料库，同一条会再买一次。

旧版的小红书图文、Reddit 文字帖和 B 站视频可用原分享链接加 `--retry` 补查实况、插图和公开字幕。不会自动遍历旧库。
本地 Whisper 出现长段机械重复时，只按本次 SRT 重听对应片段，保留原文件。最终可搜索的文字稿在条目根目录。无法可靠识别时显示待复核及 `transcript:partial`。

## 选项

| 选项 | 作用 |
| --- | --- |
| `--library 路径` | 资料库位置。也可以设环境变量 `YICHEN_ARCHIVE_HOME` |
| `--from 文件` | 从文本文件读链接。`-` 是标准输入，`fieldtheory` 是本机的 X 书签 |
| `--collection 名字` | 给这一批加标签。收藏夹清单里自带 |
| `--media all`、`images`、`none` | 存什么。以后想补视频，用 `all` 再跑一次 |
| `--transcribe whisper`、`--transcribe doubao`、`--transcribe stepfun` | 有字幕时直接保存。没有字幕时使用本地 Whisper，或明确选择的豆包、阶跃服务。后两者上传音频且可能计费 |
| `--high-quality` | 新下载的 X、B 站和快手视频尝试更高分辨率 |
| `--channels-share URL` | 只配一篇公众号原文和一条公开分享链接。核对微信公开预览，不能与清单或只存文字和图片的选项合用。已存文章加 `--retry`。结果 `channels_check` 为 `matched` 表示账号与完整说明一致，`unmatched` 表示未能确认，`not_checked` 表示沿用旧存档。只加本项不会下载正片。 |
| `--max-video MB` | 单个视频的大小上限，默认 500 |
| `--limit N`、`--minutes N` | 一次最多处理几条、几分钟，默认 30 条、8 分钟 |
| `--retry` | 打不开的、缺了没补上的，每条再给一次机会，正在歇着的平台也马上再问一次。清单长要跑几次时，每次都带上它。你自己删掉的视频也会重新下载 |
| `--preview` | 不联网，只看会做什么 |

`quote`（免费报价）和 `fill`（付费补全）共用下面这些，`fill` 必须带 `--max-credits`：

| 选项 | 作用 |
| --- | --- |
| `--account 链接` | 一个账号最近的作品清单。公众号给它任意一篇文章的链接。一次一个账号 |
| `--posts N` | 要几条，默认 20，最多 200 |
| `--max-minutes N` | 每条视频最多为多少分钟的说话付费，默认 15。更长的不做，也不收费 |
| `--with-transcript`、`--text-only` | 默认只给视频平台要文字稿。前者一律要，后者一律不要 |
| `--max-credits N` | 用户同意这次新下的单最多花多少积分，1 万积分等于 1 美元。服务端保证不超过 |
| `--rebuy` | 付过费但没能放进资料库的，再买一次。只在用户明确要求时用 |
| `--minutes N` | `fill` 最多等几分钟，默认 8。没等到就下次接着取 |

退出码：0 是跑完了，具体看 `counts`。1 是一条都没存成。2 是没跑完或没开始，看 `error`，已经存好的都在。
