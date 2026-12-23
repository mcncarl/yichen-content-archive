# 导出收藏

把用户自己的抖音收藏、小红书收藏、X 书签整理成一份链接清单，再交给 `save`。

## 开始之前

- 用户这一次要点名平台。说过一次不等于以后都可以，存抖音收藏也不等于可以读 X 书签。
- 用户自己登录。没登录就停下请用户登录，不要代填密码，不要读 Cookie。
- 只用用户平时让你用的浏览器工具。没有就走“手动导出”，一样能拿到清单。

## 用浏览器工具导出

适用于任何能在页面里运行脚本的工具。

1. 打开用户的收藏页，确认已经登录、收藏已经显示出来：

   | 平台 | 打开 |
   | --- | --- |
   | 抖音 | `https://www.douyin.com/user/self?showTab=favorite_collection`，停在“视频”这一栏 |
   | 小红书 | `https://www.xiaohongshu.com/`，点“我”，再点“收藏”。网址里要有 `tab=fav` |
   | X | `https://x.com/i/bookmarks`，会自动跳到“历史”页的“书签”栏。只要某个文件夹就先点开它 |

2. 把 `SKILL_DIR/scripts/favorites.js` 的完整内容放到这个页面里运行。它马上返回，之后自己往下滚。有的工具只收函数，就把整段包进 `() => { … }`。
3. 让这个标签页留在最前面，每隔 10 到 20 秒看一次 `window.__contentArchive.status` 和 `window.__contentArchive.count`。
   `message` 里写“标签页在后台”就是被别的标签页盖住、停住了，切回去才会继续。所以几个平台要一个一个来。页面自己显示加载出错时，它会歇几秒再点页面上的“重试”。
4. 滚到底以后它还会再等半分钟左右，确认没有新的才算完。`status` 变成 `done` 就是滚到底了。同时看一眼 `message`，里面有总数和要提醒用户的话。浏览器会下载一个文件，例如 `抖音收藏-2026-12-23.txt`。工具拦了下载时，分段读 `window.__contentArchive.text()`，自己写成文件。
5. 告诉用户条数。`expected` 是页面上写的总数，只有小红书会写，而且把看不到的笔记也算在内，实测写 49 条，能打开的只有 34 条。对不上时把两个数字都说出来。

`status` 是 `error` 时看 `message`，通常是没有停在收藏页。`stopped` 表示清单不完整或者可能不完整，`message` 里写着原因：点了停止、页面被切走、要求验证、连着五分钟加载不出来、到了时间上限，抖音没有写“没有更多”，或者电脑太卡、页面显示不出来。刷新页面再运行一次就行，会从头滚。

实测抖音 166 条约半分钟，X 385 条约七分钟。默认最多滚 60 分钟，X 书签超过两三千条时先在页面里运行 `window.__contentArchiveOptions = {minutes: 180}`，再运行脚本。

页面中途跳出登录、滑块或“安全限制”时，停下来请用户自己处理，处理完再从第 1 步重来。不要替用户过验证，也不要换账号再试。

脚本只滚动页面、收集链接。它不发送数据，不读取登录信息，也不改动收藏。

不导出的：抖音的音乐、合集和短剧，小红书的专辑和文件。

## 手动导出

不用任何工具，用户自己两分钟做完：

1. 在电脑上用 Chrome 或 Edge 打开上面的收藏页，确认已经登录。
2. 按 F12（Mac 按 ⌥⌘J），切到 Console。第一次粘贴前要先输入 `allow pasting` 再回车。
3. 复制 `favorites.js` 的完整内容，粘贴，回车。Mac 在终端里运行 `pbcopy < "SKILL_DIR/scripts/favorites.js"` 就能复制，Windows 在 PowerShell 里用 `Get-Content -Raw -Encoding UTF8 "SKILL_DIR/scripts/favorites.js" | Set-Clipboard`。把 `SKILL_DIR` 换成真实路径再给用户。
4. 右下角出现“已收集 N 条”。别切走这个标签页，等它自己滚到底。想提前停，点一下它。
5. 清单会下载到“下载”文件夹。

提醒用户：只粘贴这个文件里的内容。别人发来的代码不要往 Console 里贴。

## X 书签的另一条路

装过 [Field Theory](https://github.com/afar1/fieldtheory-cli) 的用户，书签已经在本机，不用再滚页面：

```bash
python3 "SKILL_DIR/scripts/archive.py" save --from fieldtheory --preview
```

它只增不减，在 X 上取消过的书签也还在里面。想和现在的书签一致，就用上面的收藏页导出。

这里只读它的本机目录，不会替用户同步。要更新就请用户先运行 `ft sync`，它会读取浏览器里的 X 登录状态，由用户自己决定。

## 存下来

```bash
python3 "SKILL_DIR/scripts/archive.py" save --from ~/Downloads/抖音收藏-2026-12-23.txt --preview
python3 "SKILL_DIR/scripts/archive.py" save --from ~/Downloads/抖音收藏-2026-12-23.txt
```

- 资料库不在默认位置时，每次都加上同一个 `--library 路径`。
- 清单第一行写着来自哪个收藏，资料库里会带上这个标签，以后可以用 `--collection 抖音收藏` 搜。
- 下个月再导出一次，用同样的命令。存过的自动跳过，只存新的。
- 几百条要分很多次跑。抖音每条之间会停几秒，太快会被要求验证。
- 小红书链接带有访问参数，隔很久才存可能失效。导出后尽快存，失效了就重新导出。
