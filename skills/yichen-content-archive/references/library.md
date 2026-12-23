# 资料库说明

## 文件夹长什么样

```text
content-archive/
├── index.md              给人看的目录，先打开它
├── index.json            给 AI 和程序读的目录
├── unavailable.json      打不开的链接和原因
├── runs/                 每次运行的完整记录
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

- 每条内容自己说明自己。删掉或移走一个文件夹，下次运行时目录会自动更新。
- 可以整个放进 Obsidian、同步盘或外接硬盘，里面全是相对路径。
- 笔记直接写在 `content.md` 里。改过的文件不会再被程序改写，后来补到的图片、视频和文字稿会放在旁边。
- 小红书的来源链接带着访问参数，没有它打不开。把资料库发给别人前留意这一点。

## 结果里的状态

| `status` | 意思 | 怎么办 |
| --- | --- | --- |
| `saved` | 要的都存好了 | |
| `existing` | 以前存过，跳过 | |
| `incomplete` | 文字已存，还缺东西，见 `missing` | 再跑一次会自动补，补三次没成就不再试 |
| `remaining` | 这次没轮到，或平台正在歇着（`resting`） | 按 `again` 做：`now` 现在再跑，`later` 等 `next` 里写的时间 |
| `unavailable` | 已删除、不公开或失效 | 记下来了，不再请求。想再试加 `--retry` |
| `failed` | 这次没取到 | 看 `message` |
| `unsupported` | 不是单条内容，或平台不支持 | 换链接 |
| `repeated` | 清单里重复了 | |

## 缺了什么

`missing` 里每一项是“类别:数量:原因”，例如 `images:2:timeout`。

| 原因 | 意思 |
| --- | --- |
| `network_error`、`timeout`、`incomplete_download`、`certificate_error` | 网络问题，再跑一次。总是出现就检查网络、代理和系统时间 |
| `rate_limited`、`blocked_or_verification` | 平台嫌太快或要验证，自动歇半小时 |
| `login_required` | 平台要求登录，存不了 |
| `http_error` | 平台服务器出错，稍后再跑 |
| `unexpected_response` | 页面和预期不一样。偶尔一条不要紧，同一平台连着出现就是改版了，先更新这个 Skill |
| `video_too_large` | 超过上限，确定要就加 `--max-video 1000`（单位 MB） |
| `share_link_needed` | 小红书链接缺少访问参数，重新复制 |
| `companion_missing`、`missing_dependency` | 转文字的工具没装好，按 `install` 里的命令安装 |
| `no_speech` | 没有识别出人声 |
| `write_failed`、`disk_low` | 磁盘写不进或快满了 |
| `host_not_allowed` | 文件在陌生的服务器上，为安全没有下载 |

`limits` 是这个工具存不了的部分：`video:embedded` 是文章里嵌的视频，`audio_not_saved` 是文章里的音频，`video:login_required` 是要登录或会员才能看的视频，`part:2/10` 表示这是 10 集里的第 2 集，`article:` 开头表示 X 长文里有认不出的部分。

## 选项

| 选项 | 作用 |
| --- | --- |
| `--library 路径` | 资料库位置。也可以设环境变量 `YICHEN_ARCHIVE_HOME` |
| `--from 文件` | 从文本文件读链接。`-` 是标准输入，`fieldtheory` 是本机的 X 书签 |
| `--collection 名字` | 给这一批加标签。收藏夹清单里自带 |
| `--media all`、`images`、`none` | 存什么。以后想补视频，用 `all` 再跑一次 |
| `--transcribe whisper`、`stepfun` | 把视频里的话转成文字 |
| `--max-video MB` | 单个视频的大小上限，默认 500 |
| `--limit N`、`--minutes N` | 一次最多处理几条、几分钟，默认 30 条、8 分钟 |
| `--retry` | 把记为打不开的也再试一次，正在歇着的平台也试 |
| `--preview` | 不联网，只看会做什么 |

退出码：0 是跑完了，具体看 `counts`。1 是一条都没存成。2 是开始前就停下了，看 `error`。
