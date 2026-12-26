# 来源与许可声明 / Sources and notices

[本项目的许可协议](LICENSE)适用于内容归档与收藏导出这个组合产品。下列已有代码保留原许可。使用 Yichen Research 的 MIT 代码无需另购本产品授权，单独安装或调用本产品用于公司业务则须事先取得书面授权。

The [project license](LICENSE) covers Yichen Content Archive as a combined product, including bookmark export. The original terms below continue to apply to the identified material. They do not extend to the entire product.

## Yichen Research

This project shares portions of its article parser, file handling, HTTP utilities, X reader, subprocess helpers and test fixtures with [Yichen Research](https://github.com/mcncarl/yichen-research-skill/tree/c798f8376c6b7d5115b09211203f964ebae4c35b). The following notice applies to those portions.

```text
MIT License

Copyright (c) 2026 Yichen (@mcncarl)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Related projects

The WeChat article parser also shares code with the author's [original reader](https://github.com/mcncarl/yichen-skills/tree/31d1ae11ce5435a132784884ff7d3cb978f72160/yichen-wechat-reader). The original collection's [license](https://github.com/mcncarl/yichen-skills/blob/31d1ae11ce5435a132784884ff7d3cb978f72160/LICENSE) and [source notes](https://github.com/mcncarl/yichen-skills/blob/31d1ae11ce5435a132784884ff7d3cb978f72160/yichen-wechat-reader/THIRD_PARTY_NOTICES.md) describe that distribution.

## External tools and services

- [yichen-asr](https://github.com/mcncarl/yichen-skills/tree/main/yichen-asr) is an optional, separately installed transcription Skill covered by its [own terms](https://github.com/mcncarl/yichen-skills/blob/main/LICENSE).
- [FxTwitter](https://github.com/FxEmbed/FxEmbed) is an external service used to read X links. This package does not include its server code.
- The optional [Field Theory](https://github.com/afar1/fieldtheory-cli) integration reads bookmarks with a separately installed `ft list` command. Its code and executable are not included. The notice below is for Field Theory only.

```text
MIT License

Copyright (c) 2026 Field Theory

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Optional media tools and data sources

The user may separately install [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [FFmpeg](https://ffmpeg.org/) including ffprobe. They run as local commands and are not bundled. Reddit submissions come from the public [PullPush](https://pullpush.io/) snapshot index. X posts use [FxTwitter](https://github.com/FxEmbed/FxEmbed). These services receive the requested identifiers. Their terms apply independently.

The optional commands `quote` and `fill` send public links to [SocialBatchAPI](https://socialbatchapi.com), a paid service by the author of this Skill, under its own [terms](https://socialbatchapi.com/terms) and [privacy policy](https://socialbatchapi.com/privacy). Nothing is sent to it otherwise.
