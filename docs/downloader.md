# 独立下载器

YouTube 和 CH3+ 下载器按片目归档原片、封面及带来源记录的字幕。Windows 与 Mac 共用下载和目录整理代码。X 帖子视频使用下文的独立入口。[下载核心](../scripts/downloader.py) · [目录整理模块](../scripts/download_organizer.py)

## YouTube 下载入口

Windows 可以双击 `youtube_download.cmd` 后粘贴网址，或在 PowerShell 运行下列命令。将 `VIDEO_ID` 替换为实际视频 ID。

```powershell
.\youtube_download.cmd --check
.\youtube_download.ps1 --simulate 'https://www.youtube.com/watch?v=VIDEO_ID'
.\youtube_download.ps1 'https://www.youtube.com/watch?v=VIDEO_ID&t=657s'
```

Mac 的终端入口是 `youtube_download.command`。

```bash
./youtube_download.command --check
./youtube_download.command --simulate 'https://www.youtube.com/watch?v=VIDEO_ID'
./youtube_download.command 'https://www.youtube.com/watch?v=VIDEO_ID'
```

`--check` 显示本机工具与配置。`--simulate` 读取平台元数据，预览选中的视频流、可选格式、日期依据和带标题的目录名。实际下载时才分配序号并写文件。带 `t=` 的网址仍下载整片。

需要 Python 3.10+、yt-dlp、FFmpeg 和 ffprobe，Deno 可辅助解析 YouTube。包装脚本查找兼容的全局 Python。也可将 `DOWNLOADER_PYTHON` 指向解释器完整路径，已有显式配置 `WORKBENCH_PYTHON` 仍兼容。项目代码使用 Python 标准库。Windows 可用全局 Python 3.11+ 运行 `python scripts/install_windows_tools.py --only core` 补充下载工具。Mac 可用 Homebrew 安装缺少的 `yt-dlp`、`ffmpeg`、`python` 或 `deno`。

| 可选环境变量 | 作用 |
|---|---|
| `YOUTUBE_DOWNLOAD_DIR` | 设置归档根目录。默认使用系统下载目录下的 `YouTube/`，支持 Windows 重定向的 Downloads。 |
| `DOWNLOAD_SUBS` | 默认 `yes`。设为 `no` 时跳过字幕。 |
| `SUB_LANGS` | 默认 `th.*,zh.*,en.*`，按语言代码筛选。只考虑泰语时用 `th.*`。 |
| `ALLOW_TRANSLATED_SUBS` | 默认 `no`。确实需要收集平台自动翻译参考时才设为 `yes`。 |
| `PROXY_URL` | 需要为本次请求指定代理时填写自己的地址。省略时沿用环境与 yt-dlp 配置。 |
| `WORKBENCH_TOOLS_DIR` | Windows 上指定便携工具根目录。默认目录及查找顺序见 [Windows 说明](windows-setup.md)。 |

## 自动优先增强比特率

直接粘贴 YouTube 链接即可。下载器先沿用 yt-dlp 的排序确定分辨率，然后优先下载当前会话中同分辨率的增强比特率视频流。没有可用的同分辨率增强档时，就下载原先选中的版本。增强版在同一片目目录中按格式编号另存，例如 `节目日期_序号.f616.mkv`，同一增强档重跑时复用对应文件。

`--simulate` 可以查看自动选择结果、编码、帧率和平台报告的估算码率。合流格式有时只报告音视频合计码率。若增强档只向会员提供，可加 `--cookies-from-browser firefox` 使用已登录 Premium 的 Firefox 会话，也可填写其他 yt-dlp 能读取的已登录浏览器。[YouTube 画质说明](https://support.google.com/youtube/answer/6308116) · [yt-dlp 登录会话说明](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp)

```powershell
.\youtube_download.ps1 --simulate --cookies-from-browser firefox 'https://www.youtube.com/watch?v=VIDEO_ID'
.\youtube_download.ps1 --cookies-from-browser firefox 'https://www.youtube.com/watch?v=VIDEO_ID'
```

Mac 用 `./youtube_download.command` 执行同样的参数。公开可用的增强档可以省略登录参数。需要指定某条视频流时，传入 `--video-format ID` 可以覆盖自动选择。如果编号不可用，命令会报告选流失败。

## YouTube 要求登录验证

出现 `Sign in to confirm you’re not a bot` 时，下载器在读取视频格式的阶段就被拒绝。先在使用同一网络出口的浏览器中登录 YouTube，并确认能播放该链接。回到下载窗口输入 `b`，再按回车使用 Chrome。也可以输入 `edge`、`firefox` 等已登录的浏览器。使用多个浏览器用户配置时，可以指定浏览器和配置，例如 `chrome:Profile 1`。Windows 上遇到 Cookie 数据库复制错误，可完全退出 Chrome 或 Edge 后重试。遇到解密错误，可改用已登录的 Firefox。[yt-dlp 浏览器会话说明](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp) · [数据库占用](https://github.com/yt-dlp/yt-dlp/issues/7271) · [Windows Chromium Cookie 解密](https://github.com/yt-dlp/yt-dlp/issues/10927)

已有本机导出的 YouTube Netscape 格式 Cookie 文件时，也可以输入 `c` 后粘贴路径。登录来源选好后，下载器会按原来的画质和字幕选项重试这条链接。成功后记住浏览器配置或文件路径，下次双击时自动使用。浏览器会话或文件失效后，可在同一个提示里更换。请把 Cookie 文件留在本机的私有位置。下载器使用临时副本，原文件与项目归档里都不会写入本轮的 Cookie 数据。[yt-dlp 的 YouTube Cookie 导出说明](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies)

命令行参数可覆盖保存的登录来源。用 `--clear-login` 清除下载器保存的偏好。

```powershell
.\youtube_download.cmd --simulate --cookies-from-browser chrome 'https://www.youtube.com/watch?v=VIDEO_ID'
.\youtube_download.cmd --cookies 'C:\path\to\youtube.cookies.txt' 'https://www.youtube.com/watch?v=VIDEO_ID'
.\youtube_download.cmd --clear-login
```

Mac 用 `./youtube_download.command` 执行同样的参数。如果浏览器可播放，下载器仍反复收到验证，核对浏览器和终端所用的代理出口是否一致，按需通过 `PROXY_URL` 指定终端代理。认证是否通过取决于当前会话和 YouTube 的验证结果。[yt-dlp 网络与 Cookie 说明](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#i-extracted-a-video-url-but-it-does-not-play-on-another-machine--in-my-web-browser)

## CH3+ 视频与《My Safe Zone》花絮

[CH3+ 下载入口](../scripts/ch3_download.py)复用下方的节目归档、封面和字幕来源记录。默认归档到系统下载目录下的 `CH3Plus/`。用 `--output` 或 `CH3_DOWNLOAD_DIR` 可改保存位置。支持官网播放器正常提供的 ByteArk HLS 串流。会员视频需要可正常播放该节目的账号。登录发生在脚本打开的浏览器窗口内，脚本使用本次播放器取得的有效清单。

Windows 双击仓库根目录的 [`ch3_download.cmd`](../ch3_download.cmd)，输入 `1` 下载《My Safe Zone》八集花絮，或粘贴一个或多个 CH3+ 视频页链接。首次打开时会为下载器准备独立的 Playwright 环境，使用已安装的 Chrome。下载器先复用浏览器会话。可在 Windows 终端运行 `.\ch3_download.cmd --set-login`，用隐藏输入把邮箱和密码保存到当前用户的 Windows 凭据管理器（`SubtitleWorkbench/CH3Plus`）。会话过期后，下载器会在官网表单尝试自动登录一次。网站要求验证或自动登录失败时，在弹出的窗口完成登录，确认能播放后回到下载窗口按回车。可用同一命令更新凭据，也可在 Windows 凭据管理器中删除该项。

Windows 也可在 PowerShell 指定下载网址、预览或改用 Edge。

```powershell
.\ch3_download.cmd --my-safe-zone
.\ch3_download.cmd --simulate --url 'https://ch3plus.com/v/259146'
.\ch3_download.cmd --browser msedge --url 'https://ch3plus.com/v/259146'
```

Mac 使用 `python3 -m pip install playwright` 准备依赖，再以 `python3 -X utf8 scripts/ch3_download.py` 运行同一菜单。`--my-safe-zone` 使用[官方花絮 EP.1 的同系列列表](https://ch3plus.com/v/259146)，覆盖 EP.1–8。`--list-my-safe-zone` 可离线查看八集链接。播放授权过期时，重跑对应视频页获取新的播放清单。站点提供的字幕默认按语言独立保存为 SRT，也可用 `SUB_LANGS` 筛选。

## X 帖子视频

Windows 双击 [`x_download.cmd`](../x_download.cmd) 后粘贴 X 或 Twitter 帖子链接。帖子链接可下载其中的多个视频，链接带 `/video/N` 时可指定其中一条。用 Python 入口传入选项，Mac 用 `python3` 执行。需要 yt-dlp 和 FFmpeg。[X 下载脚本](../scripts/x_download.py)

```powershell
python -X utf8 scripts/x_download.py --check
python -X utf8 scripts/x_download.py --simulate 'https://x.com/ACCOUNT/status/POST_ID'
python -X utf8 scripts/x_download.py 'https://x.com/ACCOUNT/status/POST_ID'
```

默认写入系统下载目录的 `X/`，可用 `--output` 或 `X_DOWNLOAD_DIR` 指定目录。该入口按可用流的分辨率、码率、帧率选档，无需重编码。文件名包含帖子、视频和格式编号。要制作字幕时，按片目整理原片及原帖出处，再建本期制作目录。[每期制作目录](subtitle-workflow.md#production-layout)

## 节目日期、目录和封面

YouTube 和 CH3+ 的每个视频使用一个目录。日期优先取标题或简介中能够明确辨认的播出日期，再依次取平台 `release_date`、`upload_date`。文本日期冲突时转用平台字段并记录冲突。缺少可靠日期则归为「节目日期未知」。平台首播、发布日期分别保留其来源，下载当天的日期不参与判断。

同日按首次分配的顺序编号，目录名为 `节目日期_序号 原始节目名`。路径特殊字符会转换，超长标题按 UTF-8 字符边界截短，完整目录名上限 120 字节。无可用标题时目录只含日期及序号。下面的目录示例中，视频基名只含日期和序号。

```text
YouTube/
└── 2026-11-20_01 节目名/
    ├── 2026-11-20_01.mkv
    ├── cover.jpg
    ├── .download.json
    ├── 2026-11-20_01.sources.json
    ├── sources-history/视频ID.20261126T000000Z-abc123.json
    └── 中文字幕制作/
        ├── 字幕校对/
        ├── 最终交付/
        └── 工作稿/
            └── 平台字幕/2026-11-20_01.20261126T000000Z-abc123.th.srt
```

日期未知的示例为 `节目日期未知_01 节目名/`。`.download.json` 保存视频 ID、提取器、完整原标题及日期依据。重试同一视频会复用有匹配登记的目录，包括旧的纯日期编号目录。未登记的旧文件就地保留。封面保存为同目录 `cover.jpg`，包括人工替换在内的既有封面会保留。交接节目时复制整个目录。

## 读取结果

1. 下载器先确认媒体落盘，再处理封面、建立制作目录及逐轨下载字幕。媒体扩展名按实际流确定，需要合并时使用 MKV。新取得的平台参考 SRT 在 `中文字幕制作/工作稿/平台字幕/`，文件名含本轮运行 ID。重试保留既有字幕与人工修订，旧下载路径仍可由历史清单找到。制作目录的职责见[每期制作目录](subtitle-workflow.md#production-layout)。
2. `*.sources.json` 保存最近一次媒体已完成的来源记录。打开其中的 `download`、`cover`、`subtitles` 分别核对结果。媒体和来源记录成功时，即使封面或部分字幕缺失，也会返回 0。`saved_srt_count` 和 `files` 记录本轮实际取得的字幕。
3. 媒体未完成且已取得可写的来源信息时，失败记录写入 `*.sources.failed.json`。解析或建档失败返回非零。每轮生成的清单另存 `sources-history/`。下载中断的媒体分片保留在归档根目录的 `.yt-dlp-work/<run_id>/`。再次运行会另开临时目录。
4. 遇到字幕 HTTP 429，本轮停止请求剩余字幕，已完成的媒体与字幕保留。长片下载期间字幕地址也可能过期，可在清单查看逐轨状态。来源记录保留公开页面和筛选后的证据，不收录签名下载地址、Cookie 或请求头。

| 来源记录里的类别 | 如何理解 |
|---|---|
| `platform_subtitles` | 平台普通字幕，作者与实际语言需另核。 |
| `platform_automatic_asr` | 自动字幕集合中有原语识别证据，如 `kind=asr`。 |
| `platform_automatic_translation` | 所选字幕有 `tlang` 等自动翻译证据。 |
| `unknown` | 来源信息不足，无法确认类别。 |

默认排除带自动翻译证据的轨道和未经确认的自动轨，保留平台普通字幕及匹配的独立原语 ASR 资源。相同资源会去重。泰语字幕制作从原声转写、核时。平台语言代码只供筛选。英文轨仅在原声仍无法辨认或初译后的双向质检中逐段只读对照。[字幕工作流](subtitle-workflow.md)

## 同步与复验

同步 YouTube 下载器时，两平台均需 `scripts/downloader.py` 和 `scripts/download_organizer.py`，并保持目录结构。Mac 加上 `youtube_download.command`。Windows 加上 `youtube_download.cmd`、`youtube_download.ps1`、`scripts/windows_environment.py`。仍在使用 `workbench.cmd download` 或 `workbench.ps1 download` 的 Windows 机器另带这两个兼容入口。使用 X 下载器时还要同步 `scripts/x_download.py`，Windows 双击入口另带 `x_download.cmd`。[跨平台交接](subtitle-workflow.md#cross-platform-sync)

下面的 Windows 命令使用全局 Python 检查目录、来源和各入口参数，再用本机 HTTP 测试素材完成一次下载。

```powershell
python -X utf8 -m unittest discover -s tests -p 'test_download*.py'
python -X utf8 tests/integration_downloader.py
python -X utf8 tests/integration_downloader_entrypoints.py
```

Mac 使用 `python3` 执行前两条。第三条专门检查 Windows 的四个入口。各平台已有的工程验证与实机范围见[验证记录](workflow-validation.md)。
