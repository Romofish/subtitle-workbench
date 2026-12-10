# Windows 上使用 Subtitle Edit 和下载器

开始菜单的 `Subtitle Workflow` 组可直接打开 **Subtitle Edit - SE Workflow** 或 **YouTube Downloader - SE Workflow**。也可以在仓库根目录运行下载入口。以下路径采用 Windows 当前用户的环境变量。

## 打开工具

| 工具 | 怎样找到或使用 |
|---|---|
| Subtitle Edit（SE） | 本项目便携版在 `%LOCALAPPDATA%\Programs\SubtitleWorkbench\SubtitleEdit\SubtitleEdit.exe`。另行安装的 SE 可从开始菜单打开。 |
| 下载器 | YouTube 双击 `youtube_download.cmd`。CH3+ 双击 `ch3_download.cmd`，需要时按提示在浏览器登录。X 双击 `x_download.cmd` 后粘贴帖子链接。[独立下载器](downloader.md) |
| 媒体与下载工具 | 下载器先使用 PATH 中的 yt-dlp、FFmpeg、ffprobe 和可选的 Deno，再查当前用户的 `Programs\SubtitleWorkbench` 工具目录。如使用其他便携目录，设置 `WORKBENCH_TOOLS_DIR`。 |

在仓库根目录用 PowerShell 检查下载工具，输出会列出所用可执行文件和保存目录。

```powershell
.\youtube_download.cmd --check
```

日常制作可用独立下载器归档，再从 Studio「项目库 → 导入文件夹」关联原片。双击 `start.cmd` 后按启动窗口显示的地址访问工作台。[Studio 项目库](local-studio.md#项目库)

要重建开始菜单和桌面快捷方式，先确认 SE 已安装并且仓库保留完整下载入口，再运行下列命令。仅需开始菜单时省略 `-Desktop`。脚本复用相同目标，名称冲突时加序号。[快捷方式脚本](../scripts/create_windows_shortcuts.ps1)

```powershell
powershell -NoProfile -File scripts/create_windows_shortcuts.ps1 -Desktop
```

## 在 SE 听写与听校

1. 在 SE 打开同版视频。已有泰语底稿时另存工作副本。需要识别时，实测可用的 Windows 配置为 **Whisper CPP → cuBLAS → large-v3-turbo-q5_0 → Thai**。此配置使用 NVIDIA GPU。保存带时码的原始识别稿，再在副本修订。
2. 背景音乐重或抢话多的片段可复用本机便携人声分离工具，其程序为工具根目录下的 `vocal-separator\venv\Scripts\audio-separator.exe`，模型在 `vocal-separator\models`。已使用的模型文件为 `model_bs_roformer_ep_317_sdr_12.9755.ckpt`。把分离轨与同版原片按实际起止配对，分段与复核顺序见[字幕工作流](subtitle-workflow.md)。
3. 在字幕列表选句按 **F5** 回放。按 **Ctrl+Shift+B** 为未确认的语句加书签。用于排版和说话人的 **Style / Actor** 随 ASS 保存。交接书签时一并复制字幕完整文件名加 `.SE.bookmarks` 的旁文件，例如 `review.ass.SE.bookmarks`。字幕自动备份和书签分别保存。

## 生成说话人候选

在仓库根目录打开 PowerShell。以下示例使用装有 NumPy 的 64 位 Python 3.11。先用 `python --version` 确认版本，多版本机器可指定 3.11 解释器的完整路径。将 `--check` 列出的 FFmpeg 目录加入当前窗口的 PATH。用同版视频切出所需片段，记下它在原片上的实际起点。将示例路径换成本片段和待写入的新 WAV。下例取第一条音轨，多音轨素材先确认哪一条是泰语原声。[候选脚本](../scripts/speaker_diarization.py)

```powershell
$clip = 'D:\素材\工作稿\片段.mp4'
$wav = 'D:\素材\工作稿\片段-听写.wav'
[double]$offset = Read-Host '片段在原片的实际起点（秒，整片填 0）'
ffmpeg -v error -nostdin -n -i $clip -map 0:a:0 -ac 1 -ar 16000 -c:a pcm_s16le $wav
if ($LASTEXITCODE -ne 0) { throw '请检查输入音轨与输出文件名' }

$bundle = (Resolve-Path 'output/speaker-diarization').Path
$segmentModel = Join-Path $bundle 'sherpa-onnx-pyannote-segmentation-3-0/model.onnx'
$voiceModel = Join-Path $bundle '3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx'
$savedPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $bundle 'packages'
    python -X utf8 scripts/speaker_diarization.py $wav --offset $offset --segmentation-model $segmentModel --embedding-model $voiceModel
} finally {
    $env:PYTHONPATH = $savedPythonPath
}
```

此命令从本机隔离目录加载 sherpa-onnx 2.0.3，输入为 16 kHz、16 位、单声道 PCM WAV。程序自行估算人数，以 TSV 输出原片起止秒数和 `speaker_00` 等编号。对照原声、口型及连续话轮，再把确认的人名写进工作稿。

## 从同版片段提取人声

重 BGM 或嘈杂素材可直接从这一步开始。先让当前窗口的 PATH 能找到 FFmpeg，再填入同版片段的路径并记下原片起点。从确认的泰语原声音轨取 44.1 kHz 双声道 PCM，保留原声，用便携版 BS-RoFormer 单独输出人声。下面按第一条音轨演示，输出目录选用本轮工作稿中的新目录。

```powershell
$clip = 'D:\素材\工作稿\片段.mp4'
$stereo = 'D:\素材\工作稿\片段-原声.wav'
$vocalsOut = 'D:\素材\工作稿\本批人声'
ffmpeg -v error -nostdin -n -i $clip -map 0:a:0 -ac 2 -ar 44100 -c:a pcm_s16le $stereo
if ($LASTEXITCODE -ne 0) { throw '请检查输入音轨与输出文件名' }

$toolsRoot = if ($env:WORKBENCH_TOOLS_DIR) { $env:WORKBENCH_TOOLS_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs/SubtitleWorkbench' }
$separator = Join-Path $toolsRoot 'vocal-separator'
& "$separator/venv/Scripts/audio-separator.exe" $stereo --model_file_dir "$separator/models" -m model_bs_roformer_ep_317_sdr_12.9755.ckpt --single_stem Vocals --output_format WAV --output_dir $vocalsOut --use_autocast
```

交给听写前记录片段、人声文件、原片实际起止和音轨时长，抽听相同声音事件核对对齐。长片按区间登记覆盖和交界。[分段与听写流程](subtitle-workflow.md)

切换机器时，分别核对源码、本机素材与目标设备的实测记录。[跨平台交接](subtitle-workflow.md#cross-platform-sync) · [验证记录](workflow-validation.md) · [独立下载器](downloader.md)
