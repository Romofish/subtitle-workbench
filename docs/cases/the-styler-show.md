# 《The Styler Show》年末特辑校读记录

适用版本为 `d4QH2qoUNe8`，时长约 39 分 15 秒。Ann 主持，Lena、Miu 参与。下列时间均从该版片头算起。[节目原片](https://www.youtube.com/watch?v=d4QH2qoUNe8)

## 找到对应的稿件

从本期下载目录进入 `中文字幕制作/`。素材及本机验证报告随制作项目保存。

| 要做的事 | 文件与覆盖范围 |
| --- | --- |
| 接着听校、改字或调位置 | `字幕校对/B站投稿字幕-去重校读.ass`。对应的 `.zh-CN.srt` 用于文本和时轴。此轮扫描 1,009 条，在 47 处调整滚动重复、断句与明显错位，整理为 913 条。该轮只改字幕。 |
| 对照修改理由或核查谁在说话 | `工作稿/旧交付/B站投稿/分色深底版/字幕复核/` 内的改动明细和说话人跟踪。需回听的疑点另见本期 `工作稿/待复核.tsv`。 |
| 复现既有 MP4 | `最终交付/` 中的 MP4 对应 `工作稿/旧交付/B站投稿/分色深底版/` 内的 `B站投稿字幕.ass` 与 `B站投稿字幕.zh-CN.srt`，共 1,009 条。工程报告记录全片解码成功及九处音频对齐。 |

初稿使用过泰文轨时码、原声识别和 OCR 抽查。已有验证覆盖工程和定点修订，全片逐句原声听校尚未完成。主要本机记录为 `output/se-validation/d4QH2qoUNe8-speaker-boxes/` 和 `output/se-validation/d4QH2qoUNe8-repeat-review/`。[工作流实测记录](../workflow-validation.md)

<a id="styler-birthday"></a>

## 04:31–04:46　出生星期与生日

Miu 和 Lena 都在 11 月 25 日过生日，出生年份不同。按已记载的公历日期，Miu 生于星期日，Lena 生于星期四。Ann 在这段说自己生于星期一。以下是旧手册留给听校的候选修订，需与同版原声、画面字和各版实际字幕对照。[人物与背景](../knowledge/lenamiu.md)

| 开始时间 | 原片的说话顺序 | 在 SE 中可采用的字幕 |
|---|---|---|
| 04:31.880 | Miu 回答自己的出生星期 | 我是星期日出生的。 |
| 04:33.120 | Ann 指向 Lena 猜星期一 | 等等，先别说，我猜你是星期一。 |
| 04:35.320 | Lena 回答星期四，画面泰文是「วันพฤหัสบดี」 | 星期四。 |
| 04:36.240 | Ann 接回自己的出生星期，旧稿此处断在「好，我是……」 | 好，我是星期一出生的。 |
| 04:37.320 | 有人接着问 Ann。原画面泰文直接提到 Ann | Ann，你星期几出生？ |
| 04:39.000 | Ann 说自己星期一出生，性格比较温和 | 我是星期一出生的，性格最温和。你们俩更淘气。 |
| 04:42.240 | 三人谈到 Lena 和 Miu 的生日同月同日 | 她俩的生日还是同一天呢。 |
| 04:43.680 | 画面字幕写 11 月 25 日，旧稿只写了 25 号 | 对，都是 11 月 25 日。 |

## 18:25–18:58　庆生地点与换人

18:28 附近的画面泰文为 `แฟนมีต`。此前英文参考把见面会误解为「男朋友家」，相邻问答也随之错位。修订版从 18:25.840 起显示「今年会在我们的粉丝见面会上一起庆生」。复核时从提问开始回放，听谁在什么时候接过话。短段识别、截图和修订分别保存在本机 `output/se-validation/d4QH2qoUNe8-revision/` 及同版制作目录。

## 19:37 的重复和 22:56–25:39 的专名

校读稿合并了跑步问答中滚动带回的内容，保留真实复问及换人。另一段在展示玩偶，修订版将六处误识的 Rumi 改为 Lumi。新片先核对画面与指代，再使用[人物与圈内用语](../knowledge/lenamiu.md#glossary)。

## 本片重导参数

原片为 1920×1080、50 fps、SDR BT.709，原声为 48 kHz 双声道 Opus。历史投稿版从原始 MKV 一次叠加定稿 ASS 和 Logo，在本机 RTX 4070 使用 H.264 NVENC、`p6`、`hq`、VBR CQ 18，原声转 AAC-LC。该版 Logo 位于右侧，在节目台标下方。新投稿按[现行角标与交付规则](../bilibili-posting-rules.md#本账号成片的角标)试烧。

<details>
<summary>在原 Windows 环境按历史参数重导本期 MP4</summary>

在仓库根目录打开 PowerShell，输入本期原始 MKV、待烧 ASS 和「中文字幕制作」目录的完整路径。按历史构图重导的副本放在本期 `工作稿/历史重导/`，导出后抽看片头、改动处、片中和片尾。

```powershell
$project = (Get-Location).Path
$originalPath = (Read-Host '原始 MKV 的完整路径').Trim().Trim('"')
$editedPath = (Read-Host '本次用于重导的 ASS 完整路径').Trim().Trim('"')
$productionPath = (Read-Host '本期中文字幕制作目录的完整路径').Trim().Trim('"')
$original = Get-Item -LiteralPath $originalPath -ErrorAction Stop
$edited = Get-Item -LiteralPath $editedPath -ErrorAction Stop
$production = Get-Item -LiteralPath $productionPath -ErrorAction Stop
$logo = Get-Item -LiteralPath (Join-Path $project 'assets\branding\tes-ai-cinema.png') -ErrorAction Stop
if ($edited.Extension -ne '.ass') { throw '请选择本次用于重导的 ASS 文件' }
if (-not $production.PSIsContainer -or $production.Name -ne '中文字幕制作') {
    throw '请选择本期的中文字幕制作目录'
}

$toolRoot = Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench\ffmpeg'
$ffmpeg = (Get-ChildItem -LiteralPath $toolRoot -Filter ffmpeg.exe -Recurse |
    Select-Object -First 1).FullName
if (-not $ffmpeg) { throw '在项目工具目录里找不到 FFmpeg' }

$renderDir = Join-Path $production.FullName '工作稿\历史重导'
[System.IO.Directory]::CreateDirectory($renderDir) | Out-Null
$outputStem = 'The Styler Show-历史重导-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
$output = Join-Path $renderDir ($outputStem + '.mp4')
$staging = Join-Path $renderDir ($outputStem + '.partial.mp4')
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

</details>
