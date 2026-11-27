# 下载脚本与字幕来源记录

更新：2026-11-26。本文仍有效，服务于 [SE 主流程实施计划](se-workflow-plan.md)。Windows 与 Mac 共用 [scripts/downloader.py](../scripts/downloader.py) 和 [scripts/download_organizer.py](../scripts/download_organizer.py)，入口为 [youtube_download.cmd](../youtube_download.cmd) / [youtube_download.command](../youtube_download.command)。Studio 已停止开发，下载器继续保留。

## `n challenge` 失败与慢速下载（2026-11-26）

若日志同时出现 `a.addOnDisposeCallback is not a function` 和 `n challenge solving failed`，这是 YouTube 新播放器引起的已知解析问题，包含播放器 `b485e332`；即使媒体继续传输，也不能视为解析完整成功。官方稳定版 **2026.11.23** 已包含修复，见 [Issue #18123](https://github.com/yt-dlp/yt-dlp/issues/18123) 和 [发布记录](https://github.com/yt-dlp/yt-dlp/releases/tag/2026.11.23)。Deno 2.9.8 与 Node 也会遇到此问题，单独更换运行时不是对应修复。

Windows 安装器已固定该版本和官方 SHA-256，下载缓存使用版本化文件名，保留旧安装包。`--check` 只检查本地工具，不能检测 YouTube 播放器兼容性；更新后用 `--simulate '视频链接'` 检查解析，实际速度仍需实测。已在运行的任务不会因为磁盘上的工具更新而重新解析；重新运行入口会建立新的临时目录，不会自动接续旧轮次的 `.part` 文件，旧文件会保留。

2026-11-26 Windows 实测：实际入口已更新为 2026.11.23，旧工具目录及安装清单已备份。视频 `d4QH2qoUNe8` 的新版解析退出码为 0、无 warning，取得 1080p/50 fps 视频与音频格式。两次各 4 MiB 的传输抽样约为 0.202 MiB/s（默认网络）和 0.252 MiB/s（仅测试进程显式使用本机已有代理）；原任务同期 10 秒文件增量约 358 KiB/s。未证明更新带来提速，也未确定网络瓶颈位置；原任务保持运行，未切换系统代理或代理配置。证据在 `output/se-validation/20261126-ytdlp-repair.json`、`20261126-ytdlp-proxy-probe.json`；这只是解析与小样本传输验证，不是新版整片交付验收。安装器既有 6 项离线测试通过。

## 429 故障与处理依据

实际故障案例在 `zh-Hans-th` 自动翻译字幕请求上收到 HTTP 429，旧脚本在下载媒体前处理字幕，因此中途报错连带阻断视频。`th.*,zh.*,en.*` 选中九条字幕，包含多条平台自动翻译。yt-dlp 维护者已记录自动翻译字幕的 429 问题；不能仅据此断定是代理故障、下载速度过快或版本过旧，也不能保证增加延时就解决。[官方问题记录](https://github.com/yt-dlp/yt-dlp/issues/13831)

该案例随后“不下载字幕”的重试成功。此前三个成功的 VTT 留在失败运行的 `.yt-dlp-work/` 中；旧记录的 `not_saved_or_not_confirmed` 表示缺少完成阶段证据，不表示已下载的文件消失。

内容检查又发现：`th` 和 `th-th` 内容相同，实际是英文，不能当作泰语原文；`th-orig` 是泰文平台自动识别稿。原 VTT 被保留，另转换为参考 SRT 并记录哈希；恢复不代表已经完成翻译、语义校对或累计文本去重。案例媒体、恢复字幕与个人来源记录不随仓库发布。

## 当前行为

1. 先解析节目日期、分配目录，再下载视频/音频并确认完成路径；媒体阶段禁用字幕写入和嵌入。
2. 随后逐轨下载独立字幕并转换 SRT，每条都有独立完成证据。某条失败不会撤销已完成媒体与字幕。
3. 遇到 429 立即停止本轮剩余字幕请求，记录未尝试轨；不连续高频重试。
4. 默认跳过有 `tlang` 证据的自动翻译和未经确认的自动轨。平台普通字幕和资源不同的 `-orig` ASR 轨都保留；只按同一字幕资源去重，不能因为语言代码相似就丢掉另一来源。
5. 字幕只作为独立 SRT 保存，本次不再新增内嵌轨；已有媒体的内嵌轨仍由 ffprobe 如实记录。SE 可直接打开独立字幕。
6. 媒体完成后单独保存 `cover.jpg`；封面失败不撤销视频或字幕，已有封面不覆盖。

“平台普通字幕”不保证人工制作、官方、准确或原语。语言代码也不证明实际内容语言，需要听音与文本核对。

制作泰语中文字幕时，从原声转写并校时。已下载的原片泰文轨辅助核词，英文轨只在音频无法辨认和译后双向质检时逐段只读参考。下载成功不会把任意字幕轨变成翻译数据源。 [AI 泰译中流程](se-workflow-plan.md#translation-quality)

## 节目日期、目录与封面

新下载按节目日期归档，**不使用下载当天的日期**。日期依次取标题或简介中可明确识别的播出日期、平台 `release_date`（首播／发行日期）、平台 `upload_date`（发布日期）。缺少可用日期时使用“节目日期未知”；有冲突或歧义的文本日期不直接猜测。平台日期是节目日期的后备依据，不保证等于原始电视播出日；实际采用的来源和证据会保留。

每个视频一个小文件夹，例如 `2026-11-20_01/`，同一节目日期的后续视频依次为 `2026-11-20_02/`、`2026-11-20_03/`。序号按首次分配目录的先后产生，未知日期也按 `节目日期未知_01/` 编号。已用新规则分配过目录的相同视频 ID／提取器会复用原目录，标题或日期元数据后续变化也不会另起目录。已有的旧标题目录和旧文件不自动搬移或改名。

视频文件名与目录名一致，封面保存为同目录的 `cover.jpg`。原标题、视频身份及日期来源保存在 `.download.json`，来源清单也保留原标题与 `organization` 信息；无需从泰文文件名识别节目。已有封面会保留，包括人工替换的封面；封面没有取得时单独报告结果，媒体与字幕仍独立判断完成。

`--simulate` 会解析并预览节目日期，不分配序号，也不创建下载目录、媒体、封面或来源记录；预览成功不等于实际下载已通过。

## 使用方式

需要 yt-dlp、FFmpeg / ffprobe、Python 3.10+；建议安装 Deno 供 YouTube 解析使用。已有组件优先复用。共享下载核心只用 Python 标准库，不需要 Studio 服务、FastAPI、前端或 Node。

**入口已独立化**：Windows 的 `youtube_download.cmd` 直接调用 `youtube_download.ps1`，使用兼容全局 Python；旧 `workbench.ps1 download` / `workbench.cmd download` 提前转发至此入口。Mac 入口查找 Homebrew 或系统的兼容 `python3`。两平台均不再自动选择项目 `.venv`，也不读取 Studio `.env`；不会安装或启动 Studio。

需要指定解释器时设置 `DOWNLOADER_PYTHON` 为其完整路径；兼容原先显式设置的 `WORKBENCH_PYTHON`，但新变量优先。显式路径不可用会报错，不默默换解释器。未显式指定时跳过激活的虚拟环境，复用兼容全局安装。此变更不删除已有环境或工具。

Mac 在仓库根目录执行（缺少工具且已有 Homebrew 时可按需安装 `yt-dlp ffmpeg python deno`）：

```bash
./youtube_download.command --check
./youtube_download.command --simulate 'https://www.youtube.com/watch?v=VIDEO_ID'
./youtube_download.command 'https://www.youtube.com/watch?v=VIDEO_ID'
```

Windows 当前入口：

```powershell
.\youtube_download.cmd --check
.\youtube_download.ps1 'https://www.youtube.com/watch?v=VIDEO_ID&t=657s'
```

PowerShell 中含 `&` 的链接推荐使用 `youtube_download.ps1` 并保留引号；`workbench.ps1 download` 仍兼容。双击 `.cmd` 后粘贴链接也可。带 `t=` 的网址仍下载整片，不自动截取片段。

若直接使用全局 Python 执行核心，可运行 `python3 -X utf8 scripts/downloader.py --check`（Windows 替换为实际全局 Python 路径）。Windows 核心自行复用 PATH、`WORKBENCH_TOOLS_DIR` 或 `%LOCALAPPDATA%\Programs\SubtitleWorkbench` 下的已装工具；不再依赖 Studio dispatcher 先配置 PATH。Mac 下载工具须在 PATH 中，入口补充 Homebrew 常用目录。

缺依赖时仅处理缺失工具，不再提示运行 `setup.cmd`。Windows 可选安装器需要全局 Python **3.11+**：执行 `scripts/install_windows_tools.py --only core`，但先检查并复用已有软件；日常下载本身支持 Python 3.10+，不会自动调用安装器。自定义工具目录使用显式环境变量 `WORKBENCH_TOOLS_DIR`，不从旧 Studio `.env` 读取。

默认输出：Mac 为 `~/Downloads/YouTube/节目日期_序号/`；Windows 使用系统 Downloads 已知文件夹（支持重定向），其下建立 `YouTube/节目日期_序号/`。例如 `YouTube/2026-11-20_01/2026-11-20_01.mkv`。每个视频独立文件夹，字幕语言筛选仍为 `th.*,zh.*,en.*`，默认在元数据层排除自动翻译。

```bash
# 只考虑泰语，仍保留平台普通字幕与不同资源的原语 ASR
SUB_LANGS='th.*' ./youtube_download.command '视频链接'
# 明确要求平台自动翻译（仍可能遇到平台 429）
ALLOW_TRANSLATED_SUBS=yes SUB_LANGS='th.*,zh.*,en.*' ./youtube_download.command '视频链接'
DOWNLOAD_SUBS=no ./youtube_download.command '视频链接'
YOUTUBE_DOWNLOAD_DIR='/绝对路径/下载目录' ./youtube_download.command '视频链接'
PROXY_URL='http://127.0.0.1:7897' ./youtube_download.command '视频链接'
```

默认不显式指定代理；环境与 yt-dlp 配置仍可能影响网络。需要代理时通过 `PROXY_URL` 指定自己的地址，上例端口仅为示例。脚本不主动添加读取浏览器 Cookie 的参数，但用户已有 yt-dlp 配置仍可能生效；脚本不修改系统代理。

## 文件和完成语义

```text
YouTube/
├── 2026-11-20_01/
│   ├── 2026-11-20_01.mkv
│   ├── cover.jpg
│   ├── .download.json
│   ├── 2026-11-20_01.20261126T000000Z-abc123.th.srt
│   ├── 2026-11-20_01.sources.json
│   └── sources-history/视频ID.20261126T000000Z-abc123.json
├── 2026-11-20_02/
└── 节目日期未知_01/
```

字幕、封面和来源记录使用实际视频所在目录。字幕基名跟随媒体文件名，并保留每轮 run ID；旧字幕及人工修改不会因重跑覆盖。`.download.json` 负责保留目录与视频身份的对应关系，保全或移动一个视频时将整个文件夹一起保留。

媒体文件名稳定；每次字幕带独立 run ID，保护旧字幕及人工修改。媒体实际扩展名以取得的流为准；需要合并时使用 MKV。元数据处理可能更新媒体元数据，需固定审阅素材时另存归档副本。

清单 schema_version=2：`download` 表示媒体阶段结果；`organization` 保存日期与目录信息；`cover` 单独记录封面结果；`subtitles` 单独记录成功数量、尝试数量、429、逐轨状态及策略排除。媒体成功但字幕不齐或封面失败时返回码为 0，并明确报告缺口；媒体或来源记录失败仍返回非 0。不能仅靠返回码判断字幕和封面齐备。

`.sources.json` 是最近媒体完成记录；`.sources.failed.json` 保存媒体未完成记录，不覆盖成功记录。每轮另存 `sources-history`，旧失败记录不会在成功重试后自动删除，以时间与 run ID 区分。

| 来源类别 | 含义 |
|---|---|
| `platform_subtitles` | 在平台普通字幕集合中匹配；不保证原语或人工制作 |
| `platform_automatic_asr` | 自动集合匹配且含 `kind=asr` 等明确证据 |
| `platform_automatic_translation` | 所选字幕有 `tlang` 自动翻译证据 |
| `unknown` | 元数据不足，不根据文件名猜测 |

清单保存公开页面、原标题、节目日期依据及白名单语言/类型证据，不保存签名下载 URL、Cookie、请求头。完整临时元数据退出时清理。已下载字幕仅依据本轮独立完成快照和实际非空文件确认，不扫描旧文件猜测成功。

字幕阶段复用媒体阶段取得的地址。长视频下载后签名字幕地址可能过期，此时如实报错，不自动刷新或无限重试。媒体未完成的分片保留在 `.yt-dlp-work/<run_id>/`；新运行不会自动续传旧 run 分片，已完成媒体可以复用。脚本不删除这些遗留文件。

## 验证

2026-11-26 Windows 日期归档与封面验证：50 项自动检查通过（28 项日期/目录/并发发布、17 项下载器来源/失败处理、5 项入口契约）；9 类真实 yt-dlp + FFmpeg 离线场景通过，包含节目日期优先、同日编号、重复复用、JPEG 封面及人工稿保护、模拟不写文件、音视频合并、429 停止与封面失败不阻断媒体。四个 Windows 包装也通过最小文件集合的本地 HTTP 下载验证。另对 `d4QH2qoUNe8` 实际解析并取得封面：标题/简介没有明确日期，采用平台 `upload_date=20261126`，不是计算机下载日期。真实封面已目视检查；此次没有重新下载整片，也未在 Mac 实机运行。证据：`output/se-validation/20261126-downloader-layout-validation.json` 与 `programme-date-preview/validation.json`。已打开的旧下载窗口须退出后重新启动，才会载入新代码。

历史 Mac 验证包含 Bash 语法、依赖检查、来源/部分失败单测与真实 yt-dlp + FFmpeg 离线集成；当时没有重复请求 YouTube 验证限流是否解除。真实工具集成包含本地 HTTP 429 场景：媒体先完成、首条字幕保留、失败请求不重复、之后的轨未请求。

2026-10-25 既有 Windows 验证中，17 项下载器单测及 7 个真实工具离线场景通过；用户指定的 `7WbgUplUHWE` 完整视频、英文参考字幕和来源记录已取得。这个具体请求成功不保证其他视频或未来请求不会限流，也不代表 SE 转写、翻译、语言或成片质量通过。

P1 独立化后的入口验证使用临时最小文件集合，不放置 backend/frontend/Studio dispatcher。契约测试另外放置不可执行的 `.venv` 解释器，验证它不会被自动选中。检查带 `&` 的完整 URL、中泰字符与空格路径、明确退出码；真实工具集成只访问本地 HTTP 测试素材，不重复下载原片。Mac 包装在 Windows Git Bash 的语法/契约结果不能当作 Mac 实机验收；Mac 本机 P1 仍待执行。实际执行结果见[实施计划](se-workflow-plan.md#9-执行记录)。

```bash
python3 -m unittest discover -s tests -p 'test_downloader_manifest.py' -v
python3 -m unittest discover -s tests -p 'test_downloader_entrypoints.py' -v
python3 -m unittest discover -s tests -p 'test_download_organizer.py' -v
python3 tests/integration_downloader.py
# Windows 使用实际全局 Python；此项调用真实 PowerShell / cmd 入口
python tests/integration_downloader_entrypoints.py
```

历史桌面脚本备份保留在验证环境，不随仓库发布。独立 SRT 的格式转换不等于语义与时间正确；例如平台滚动 ASR 可能含空白 cue、重复文本或逐词标记，仍须在 SE 听音复核。

## 同步与保留范围

Mac 最小运行集合为 `youtube_download.command`、`scripts/downloader.py`、`scripts/download_organizer.py`；Windows 最小运行集合为 `youtube_download.cmd`、`youtube_download.ps1`、`scripts/downloader.py`、`scripts/download_organizer.py`、`scripts/windows_environment.py`，保持目录结构。兼容旧 workbench 命令时另带 `workbench.cmd` / `workbench.ps1`；独立入口不需要 `scripts/windows_entry.py`。共享核心、日期归档模块、对应测试和 `.gitattributes` 一并交接；不能只同步已跟踪文件而漏掉新文件。

源码同步不复制 `.venv`、工具二进制、模型、Cookie、`.env` 或下载成果；详见 [主计划的跨平台要求](se-workflow-plan.md#cross-platform-sync)。

实现依据：[yt-dlp 字幕选项](https://github.com/yt-dlp/yt-dlp#subtitle-options)、[ffprobe](https://ffmpeg.org/ffprobe.html)。
