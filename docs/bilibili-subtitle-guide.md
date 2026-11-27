# 泰语节目制作中文字幕

适用于 Windows 上的 Subtitle Edit 5.3.0。原片、下载的字幕与来源清单放在同一节目目录，中文稿和导出视频放在 `中文字幕制作`。

继续校读本期字幕时，用 `B站投稿/分色深底版/字幕复核/B站投稿字幕-去重校读.ass`，它保存了 46 号字、人物分色、半透明深底和花字避让。只需要文字与时间码时，用同目录的 `B站投稿字幕-去重校读.zh-CN.srt`。分色深底版主目录下的 ASS 和当时导出的 MP4 对应，可用于对照。该历史初稿用过泰文轨的时码和原声识别、OCR 抽查，口语、多人抢话和个别时间仍需逐句听校，相关条目见 `工作稿/待复核.tsv`。新任务按[原声优先流程](se-workflow-plan.md#translation-quality)执行。

## 以后只需把本机素材路径交给 Codex

在这个项目里发视频、音频或素材目录的完整路径。希望先定剪时，用剪好的那版作输入。知道人名和指定称呼就附上。

Codex 会在本机从原声转写泰语，核对说话人、受话人和时轴，再用听校泰文生成 UTF-8 简体中文 SRT。LenaMiu 素材可查[人物小传和中文用语](lenamiu-translation-reference.md)。保存有明确时间的疑点供复核。你在 Subtitle Edit 打开同版视频和中文 SRT，回放、校时、微调，再决定是否导出成片。

可复制到项目里的新对话：

> 请读取这个本机文件或文件夹：[完整路径]。按项目的原声优先流程，从同版泰语音频转写、核对说话人，再翻译成带时码的简体中文 SRT。原片泰文辅助核对。英文只在音频无法辨清和译后双向质检时只读参考，禁止用它产出台词或时轴。按项目的称呼约定记录存疑时码。我会在 Subtitle Edit 导入、微调和验片，这次交付到 SRT 就行。

## B 站投稿版和 Logo

字幕在 Subtitle Edit 微调完成后，把定稿 SRT 或 ASS 交给 Codex。ASS 可以保留本片中文位于原泰文上方和局部字卡移位的位置。项目已保存透明 PNG `assets/branding/tes-ai-cinema.png`，投稿成片默认全程把它放在右侧靠上，给 B 站左上角水印留位。遇到原片右上有节目台标，角标沿右侧下移。换 Logo 时再给新文件。

用原始 MKV 一次合成字幕和 Logo 再编码。此片保持 1920×1080、50 fps、SDR BT.709。投稿版用 MP4/H.264 High，Windows 本片的质量优先预设为 NVENC `p6` / `hq` / `CQ 18`。泰语原声从原始 Opus 直接转 AAC-LC，保持 48 kHz 双声道，目标 320 kb/s。B 站生成播放档后，用最高可用清晰度抽看细节与音画同步。[B 站技术团队的转码说明](https://www.bilibili.com/opus/1102679599969468464)

## 自己改一个词或几句对白

编辑或校读本片时打开「字幕复核」里的去重校读 ASS。同目录的 SRT 适合交给其他工具，保存文字和时间码。

1. 打开 **Subtitle Edit → File → Open**，选 ASS。然后用 **Video → Open video** 打开原始 MKV，在原画面上看中文字幕预览。
2. 用 **Edit → Find** 搜索你看到的一小段中文，例如「星期四」。也可按已播放时间在视频进度上定位。播放器若显示还剩约 35 分钟，这一段在 39:15 全片的 **04:31–04:46**。
3. 点中对应字幕，在下方 **Text** 框改文字。人名、用词和标点的微调只改文字，照旧使用这条的起止时间。选中条目按 **F5** 回放，前后各看一两条，特别是多人接话的地方。
4. 用 **File → Save as** 另存成 `B站投稿字幕-修订.ass`。保持 ASS 格式，保留本片中文在泰文上方以及局部移位。保存后重开一次核对。只想在自己的播放器里试片，可打开原始 MKV 并载入这份 ASS。
5. 改动想显示在 B 站投稿视频里，就用**原始 MKV 和修订后的 ASS** 重导。现有 MP4 里的中文已经压进画面。重导时继续用原始 MKV，可以把本地压制控制在一次。

<a id="styler-birthday"></a>

### 本片练习 04:31–04:46 的生日对话

节目在谈两件事，**出生当天是星期几**，以及**每年几月几日过生日**。Lena 和 Miu 的生日都是 **11 月 25 日**，出生年份不同。按公开档案上的生日计算，Lena 的 1999-11-25 是星期四，Miu 的 2001-11-25 是星期日。Ann 在节目中说自己是星期一出生。[两人的出生日期](https://lenamiu.com/en/artists)

| 开始时间 | 原片的说话顺序 | 在 SE 中可采用的字幕 |
|---|---|---|
| 04:31.880 | Miu 回答自己的出生星期 | 我是星期日出生的。 |
| 04:33.120 | Ann 指向 Lena 猜星期一 | 等等，先别说，我猜你是星期一。 |
| 04:35.320 | Lena 回答星期四，画面泰文是「วันพฤหัสบดี」 | 星期四。 |
| 04:36.240 | Ann 接回自己的出生星期，现稿这句断在「好，我是……」 | 好，我是星期一出生的。 |
| 04:37.320 | 有人接着问 Ann。原画面泰文直接提到 Ann | Ann，你星期几出生？ |
| 04:39.000 | Ann 说自己星期一出生，性格比较温和 | 我是星期一出生的，性格最温和。你们俩更淘气。 |
| 04:42.240 | 三人谈到 Lena 和 Miu 的生日同月同日 | 她俩的生日还是同一天呢。 |
| 04:43.680 | 画面字幕说的是 11 月 25 日，现稿只写了 25 号 | 对，都是 11 月 25 日。 |

优先改 04:36、04:37 和 04:43 三条，就能把哪位在说以及「同一天」的含义交代清楚。星期四那条本身可保留。本片投稿版的生日段使用前一版措辞，表中是你可以用原片对照后自行采用的修订。

### 本片复核 18:28 的粉丝见面会

原画面泰文「แฟนมีต」指粉丝见面会。英文参考稿在 18:28 左右将它误成男朋友家，旧中文字幕把相邻两句也译错并错开了问答。修订版 18:25.840 起显示「今年会在我们的粉丝见面会上一起庆生」。同版将 22:56–25:39 的六处 Rumi 统一改为娃娃的名字 Lumi。遇到类似问题，可在 SE 按时间逐句回放，核对原画面泰文和是谁在接话。

### 查连续重复和句子太长

在 SE 打开原片与 ASS，把前后几条一起从原声回放。如果泰语一句话被滚动字幕切成几条，中文只显示一次并在相应发言范围内给足阅读时间。先缩去冗余，必要时按自然停顿拆成两条，下一条承接剩下的意思。换人、提问与回答分别对齐，真实复问和歌词保留。

本期另存了「分色深底版/字幕复核」，ASS 和 SRT 都已整理重复，例如 19:37 左右的跑步问答。用原视频 MKV 载入这份 ASS 检查。同目录改动明细可按时间对照上一版。

## 说话人和字幕颜色

Codex 先用音频检测换人，再对照画面和上下文确认姓名。Whisper 的泰语转写和说话人候选是两份记录，按时间核对后一起交给翻译。检测无法确定的地方用白字幕并记时间点。确认是画外音就标「画外音」。字幕有空位、观众又需要辨认时才把名字写出来。

导入分色稿时，在 Subtitle Edit 打开 ASS，并在字幕列表查看 Actor 和 Style 栏。想更正姓名时，核对 Actor、Style 和画面上显示的姓名。Lena 用浅紫，Miu 用暖金，Ann 用浅蓝。半透明深底随每条字数大小变化，播放时抽看亮画面、暗画面和中泰字幕的间距。

项目里的样式文件是 `assets/subtitles/speaker-styles-1080p.ass`。确认说话人后，应用对应的样式，并在需要时把姓名放在对应对白前。本期的「分色深底版」把这些样式用在完整成片中。要校对谁在说话，打开同目录的「说话人跟踪.tsv」，按时间和标注依据查找。上一版 ASS、SRT 仍可用来对照。

Windows 试跑工具是 `scripts/speaker_diarization.py`，读取从同版视频抽取的 16 kHz、16 位单声道 PCM WAV，输出候选说话人 TSV。当前 `output/speaker-diarization/` 留有试跑模型、运行库和试验记录。可用项目 FFmpeg 的 `-map 0:a:0 -ac 1 -ar 16000 -c:a pcm_s16le` 生成 WAV。试跑调用如下，`--offset` 把片段的时间换回原片，整片时可省略。有把握才传 `--speakers`；另有画外音或临时说话人时，让工具估计人数。

```powershell
$tool = 'E:/SideJob/subtitle-workbench/output/speaker-diarization'
$env:PYTHONPATH = "$tool/packages"
python 'E:/SideJob/subtitle-workbench/scripts/speaker_diarization.py' "$tool/d4QH2qoUNe8-1816.wav" --offset 1096 --speakers 3 --segmentation-model "$tool/sherpa-onnx-pyannote-segmentation-3-0/model.onnx" --embedding-model "$tool/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
```

运行库是本机隔离安装的 sherpa-onnx 2.0.3，试跑配置使用 pyannote segmentation 3.0 和 3D-Speaker 的 ERes2Net。模型文件见 [sherpa-onnx 模型文档](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html#sherpa-onnx-pyannote-segmentation-3-0)。

## 自己试烧和重导

- **先看局部。** 在 SE 选中改动附近几条，右键 **Selected lines → Generate video with burned-in subtitles**。确认 **Cut** 范围并导出短样。要导全片，从 **Video → Generate video with burned-in subtitles** 进入，确认没有选区裁剪。试烧检查中文字幕与原泰文的间距和声音同步。[SE 5.3.0 硬字幕菜单说明](https://github.com/SubtitleEdit/subtitleedit/blob/v5.3.0/docs/features/burn-in.md)
- **复刻本片的 B 站投稿版。** 保持 1080p、50 fps 和 BT.709，把字幕和项目 Logo 同一次叠上原片。本片示例将 Logo 放在右上节目台标下方。下面是在这台 Windows 上用已有 RTX 4070 和 FFmpeg 的完整办法。编辑好 ASS 后，在 PowerShell 粘贴整个代码块，它会请你依次输入原始 MKV 和修订 ASS 的完整路径。可在资源管理器对文件使用「复制为路径」。最后的 MP4 会保存在修订 ASS 所在目录，名称含导出时间。

```powershell
$project = 'E:\SideJob\subtitle-workbench'
$originalPath = (Read-Host '原始 MKV 的完整路径').Trim().Trim('"')
$editedPath = (Read-Host '修订后的 ASS 完整路径').Trim().Trim('"')
$original = Get-Item -LiteralPath $originalPath -ErrorAction Stop
$edited = Get-Item -LiteralPath $editedPath -ErrorAction Stop
$logo = Get-Item -LiteralPath (Join-Path $project 'assets\branding\tes-ai-cinema.png') -ErrorAction Stop
if ($edited.Extension -ne '.ass') { throw '请选择修订后的 ASS 文件' }

$toolRoot = Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench\ffmpeg'
$ffmpeg = (Get-ChildItem -LiteralPath $toolRoot -Filter ffmpeg.exe -Recurse |
    Select-Object -First 1).FullName
if (-not $ffmpeg) { throw '在项目工具目录里找不到 FFmpeg' }

$outputStem = 'B站投稿-修订-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
$output = Join-Path $edited.DirectoryName ($outputStem + '.mp4')
$staging = Join-Path $edited.DirectoryName ($outputStem + '.partial.mp4')
$subDir = Join-Path $env:TEMP ('subtitle-publish-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $subDir | Out-Null
$subCopy = Join-Path $subDir 'edit.ass'

$filter = '[0:v]ass=edit.ass[v];[1:v]format=rgba,crop=1704:276:512:632,scale=228:-2:flags=lanczos,pad=iw+8:ih+8:4:4:color=black@0,split[art][cast];[art]colorchannelmixer=aa=0.94,format=yuva444p[logo];[cast]colorchannelmixer=rr=0:gg=0:bb=0:aa=0.72,format=yuva444p,gblur=sigma=1.15:planes=8[shade];[v][shade]overlay=x=main_w-overlay_w-54:y=226:alpha=straight[base];[base][logo]overlay=x=main_w-overlay_w-56:y=224:alpha=straight[out]'

$ffArgs = @(
    '-hide_banner', '-nostdin', '-n', '-hwaccel', 'cuda', '-i', $original.FullName, '-i', $logo.FullName,
    '-filter_complex', $filter, '-map', '[out]', '-map', '0:a:0', '-map_chapters', '-1', '-map_metadata', '-1',
    '-c:v', 'h264_nvenc', '-preset', 'p6', '-tune', 'hq', '-rc', 'vbr', '-b:v', '0',
    '-cq', '18', '-maxrate', '18M', '-bufsize', '36M', '-profile:v', 'high', '-pix_fmt', 'yuv420p',
    '-color_range', 'tv', '-colorspace', 'bt709', '-color_trc', 'bt709', '-color_primaries', 'bt709',
    '-c:a', 'aac', '-profile:a', 'aac_low', '-b:a', '320k', '-ar', '48000', '-ac', '2',
    '-metadata:s:a:0', 'language=tha', '-movflags', '+faststart', $staging
)
Copy-Item -LiteralPath $edited.FullName -Destination $subCopy -ErrorAction Stop
Push-Location -LiteralPath $subDir
try {
    & $ffmpeg @ffArgs
    if ($LASTEXITCODE -ne 0) { throw 'FFmpeg 导出失败，请查看上面的提示' }
    Move-Item -LiteralPath $staging -Destination $output -ErrorAction Stop
    Write-Host "已导出 $output"
}
finally {
    Pop-Location
    Remove-Item -LiteralPath $subCopy -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $subDir -ErrorAction SilentlyContinue
}
```

导出后看一次片头、改动处、片中和片尾。上传 B 站后等高清档出现，再看一次改动处和运动画面。

## 完整流程手动参考

1. **收素材。** 已有视频直接用。新片用桌面或开始菜单的 **YouTube Downloader - SE Workflow**。保留原片、`.sources.json` 和可用 SRT。查看来源清单，`platform_automatic_asr` 表示平台自动识别。`th-orig`、`en-orig` 是文件命名，仍须核对字幕来源和时间。
2. **先定剪，再从原声转写。** 保留全片可以跳过剪辑。重 BGM 或嘈杂素材先按[路径 A](se-workflow-plan.md#translation-quality)做人声分离并核对配对时码。以下是原声清晰时在 SE 中的手动操作。打开 **Subtitle Edit - SE Workflow**，用 **Video → Open video** 打开交付版本。用 **Video → Speech to text** 从该版泰语音频生成字幕。Windows 可复用实测的 **Whisper CPP / cuBLAS / large-v3-turbo-q5_0 / Thai**，Silero VAD 视静音、轻声和抢话的实测表现调整。保存 ASR 原稿，再另存工作稿。按原声校正滚动重复、断句和起止，抽查首、中、尾是否存在偏移。
3. **用原片复核。** 在 SE 选中一句按 **F5** 回放。有节目自带的底部泰文时，可用 **Video → OCR burned-in subtitle** 先测试一帧，再用识别到的画面字辅助辨认。框住底部对白，避开节目花字。仅在原声仍听不清或初译后做双向质检时，通过 **File → Open original subtitle** 只读对照对应的英文。按时间和含义定位，留意英文错时。英文线索仍未被原声确认时，留在复核记录里。
4. **分段翻译。** 每次取 1–3 分钟带时间的泰文，附上人物、场景和前后问答。翻译时按完整意思断句，允许合并或拆分同一人的相邻条目。回看中文 SRT，确认字幕出现在对应发言内，观众有时间读完。也可用 SE 的 **Translate → Auto-translate via copy/paste**，按该窗口的格式用独占一行的 `(...)` 分隔，核对预览再采用。先回放并修正否定、数字、人名、代词、多个人抢话的短句。生日、星期或人物指代看似矛盾时，连同前后对白回听，核对说话人和画面泰文。改好后另存 UTF-8 中文 SRT。
5. **查译注和花字。** 对白译完后按[实施计划](se-workflow-plan.md#translator-notes-and-screen-text)通看同版视频，确认地名、专名与特殊称呼，核对花字的原文和出现时间。ASS 用 `TranslatorNote` 将「＊注」放在画面上方空白处。用 `OnScreenText` 搭配 `\pos` 或 `\move` 将中文花字放在原字附近。
6. **先试烧，再导全片。** 在 SE 打开中文工作稿，用 **Video → Generate video with burned-in subtitles** 预览字形和位置。画面已有泰文对白时，优先把中文放在泰文正上方，保持两处文字之间有空隙。本片是 1920×1080，初版字号为 42，修订版和后续 1080p 新片用 46 号（ASS 的 `PlayResY=1080`）。另存 ASS 后，在样式里把普通对白和局部移位样式都设为 46。试烧时先看最长的两行字幕和花字密集处。太长就重新断行，必要时按对白节奏拆条。和原画面泰文或花字重叠时，把受影响的几句单独移位。
7. **验成片。** 用播放器实际看首、中、尾和存疑段，检查字幕、原声与口型。关闭播放器字幕后，中文仍可见即是硬字幕。成片轨道只有视频和所需原声音轨，原片已经印在画面里的泰文会随画面保留。中文 SRT 单独留作修订，ASS 保存位置和字形。修改后重新从原片压制，可以避免二次压缩成片。

## 可复制的翻译指令

> 请用以下从同版原声转写并听校的泰文、已确认的说话人和受话人、当前场景词表，生成自然简短的简体中文字幕。按完整话轮断句，允许合并同一发言或按停顿拆开。起止以对应原话为准，换人和问答各自显示，每条最多两行。去掉 ASR 滚动重复，保留真实复问、重复和歌词。用姓名或自然省略来处理一般年龄称呼，参照项目称呼约定。输入里遇到英文字幕请从本轮翻译排除。人物资料用于理解指代和专名，原声未交代的性别、关系和日期留原状。遇到听不清、泰文疑似错字、身份或数字未确认，请另列时码、疑点和复核证据。避免把下句的意思提前。

SE 菜单依据：[原画面字幕 OCR](https://github.com/SubtitleEdit/subtitleedit/blob/v5.3.0/docs/features/video-ocr.md)、[硬字幕导出](https://github.com/SubtitleEdit/subtitleedit/blob/v5.3.0/docs/features/burn-in.md)。
