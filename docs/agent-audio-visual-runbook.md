# 初版制作工具调用与音画双向测试手册

Codex/Claude 可按本手册在 Windows 预处理、辅助听写和验收。制作范围以本期委托为准，搭配[字幕制作流程](subtitle-workflow.md)、[长片切段与回并](long-video-workflow.md)与[Windows 工具与操作](windows-setup.md)使用。

- **先判定待处理区间的音质。** B 类原声清楚，预处理以轻量看画片、同步报告和分节清单为主。A 类强配乐、现场嘈杂或轻声抢话较多，先验证一段分离效果，再覆盖需要分离的区间。全片都受影响时按话轮分段覆盖，复用已校验的人声轨。单段配对保留 `original44k.wav` 和 `vocals44k.wav`，16 kHz 人声按候选工具需要生成。初译和争议最终回同版原声，分离轨用于局部对照。
- **先试一段再批量切。** 看画片优先用 480p H.264、CRF 28、AAC 96k，逐件核实大小不超过 25,000,000 字节。超限先试 CRF 30，仍超限就按完整话轮缩段。具体分段长度看[手动交接](long-video-workflow.md#manual-handoff)和 [Studio 内置交接](long-video-workflow.md#studio-内置交接)，适用时先试读工作片。
- **按委托交接。** 只做预处理时，媒体和工程记录齐备后交主译。独立手动包原样附同版英文 SRT（如有），按[英文轨规则](subtitle-workflow.md#translation-quality)只读复核。花字截图、分离音频和泰文候选按实际疑点选配。直接委托 Codex/Claude 翻译时，继续完成[单人本地泰译中](independent-thai-translation.md)。
- **工程与内容分别记账。** 切片、人声轨、清单及对齐报告写到对应下载目录的 `中文字幕制作/工作稿/`。汇报媒体检查和实际听校覆盖，保留未核实的发言、受话人和语气。

---

## 1. 本机工具清单与职责分工

本机便携工具根目录默认位于 `%LOCALAPPDATA%\Programs\SubtitleWorkbench`（如设置 `WORKBENCH_TOOLS_DIR` 则以该变量为准），本机已验证 GPU 为 **NVIDIA GeForce RTX 4070（torch 2.6.0+cu124，CUDA 可用）**。

| 环节 | 应调用的工具 | 本机路径 | 用途与禁止事项 |
| --- | --- | --- | --- |
| 媒体探测 / 切片 / 抽音 / 截帧 / 压制 | FFmpeg 9.0.2 & ffprobe | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\ffmpeg\ffmpeg-9.0.2-essentials_build\bin\ffmpeg.exe`（同目录 `ffprobe.exe`） | 所有切工作片、抽音轨、抽帧比对和硬烧成片都必须先将此目录加入当前会话 `PATH`。 |
| 人声分离（重 BGM / 嘈杂 / 抢话） | `audio-separator`（BS-RoFormer） | 程序：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\vocal-separator\venv\Scripts\audio-separator.exe`<br>模型目录：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\vocal-separator\models`<br>模型：`model_bs_roformer_ep_317_sdr_12.9755.ckpt` | 必须喂 **44.1 kHz 双声道 16-bit PCM WAV**，且带 `--single_stem Vocals --output_format WAV --use_autocast`。禁止直接喂 MKV/MP4 或整部超长视频。 |
| 泰语 ASR 辅助 | Typhoon、Thonburian Whisper 或现有 Whisper CPP | [单人本地泰译中](independent-thai-translation.md#windows-命令)列有模型和命令 | 只用所需引擎，根据原声覆盖和疑点决定范围。Whisper CPP 示例用 16 kHz 单声道 16-bit PCM WAV，固定 `-l th`。记录输入媒体、原片时码和模型。 |
| 说话人换人候选 | `speaker_diarization.py`（sherpa-onnx 2.0.3） | 脚本：`scripts/speaker_diarization.py`<br>运行库与模型：`output/speaker-diarization/`（`packages`、`sherpa-onnx-pyannote-segmentation-3-0/model.onnx`、`3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx`） | 输入必须为 **16 kHz 单声道 16-bit PCM WAV**，传 `--offset <原片起点秒>`。只输出 `speaker_00` 等换人候选，最终人名必须靠画面+原声核实。 |
| 音画对齐检验 | 全局 Python 3.11 + NumPy | `python`（系统 3.11，含 `numpy`） | 用于自动计算切片、人声轨、试烧成片与原片之间的毫秒级延迟（`lag_ms`）和波形相关系数。 |
| 场景边界参考（可选） | LosslessCut | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\LosslessCut\LosslessCut.exe` | **仅用于人工看场景边界和导出切点 CSV**。禁止直接拿无损关键帧剪切产物做零起点精确校时片。 |
| 听校 / 排版 / 试烧 | Subtitle Edit 5.3.0 | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\SubtitleEdit\SubtitleEdit.exe` | 最终人工听校（`F5` 回放、`Ctrl+Shift+B` 书签）、合并字幕、局部试烧。 |

### 启动前自检（Preflight）

抽音与直接听辨分别检查。用 FFmpeg 抽取 5–10 秒原声，再用 `ffprobe` 核对音频流和时长。本次需做听译时，用同一小样确认会话能实际接收音频和画面。需要用 ASR 时，另确认模型能从该文件读取泰语候选。当前会话无法听音时，可用泰语候选和画面完成可判断的初译，将需直接辨词、辨人、辨语气的片段按原片时码留给能听音的复核方。只有实际回听的区间才记为听校完成。

切片和同步检验先检查 FFmpeg、FFprobe、Python 和 NumPy。盘点实际会用的工具，分离和 ASR 各自自检。如果受限会话里的 `%LOCALAPPDATA%` 被重定向，用 `WORKBENCH_TOOLS_DIR` 指向实际安装目录。

```powershell
$tools = if ($env:WORKBENCH_TOOLS_DIR) { $env:WORKBENCH_TOOLS_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench' }
$ffbin = (Get-ChildItem -LiteralPath (Join-Path $tools 'ffmpeg') -Filter ffmpeg.exe -Recurse | Select-Object -First 1).DirectoryName
if (!$ffbin -or !(Test-Path -LiteralPath (Join-Path $ffbin 'ffprobe.exe'))) {
    throw '请先确认 FFmpeg 和 FFprobe 的实际安装路径。'
}
$env:PATH = "$ffbin;$env:PATH"
& ffmpeg -version | Select-Object -First 1
& ffprobe -version | Select-Object -First 1
python -c "import numpy; print('Python NumPy OK:', numpy.__version__)"
if ($LASTEXITCODE -ne 0) { throw '无法加载 NumPy。' }
```

需要 BS-RoFormer 时再检查分离工具、模型和 CUDA。

```powershell
$sepExe   = Join-Path $tools 'vocal-separator\venv\Scripts\audio-separator.exe'
$sepPy    = Join-Path $tools 'vocal-separator\venv\Scripts\python.exe'
$sepModel = Join-Path $tools 'vocal-separator\models\model_bs_roformer_ep_317_sdr_12.9755.ckpt'

foreach ($path in @($sepExe, $sepPy, $sepModel)) {
    if (!(Test-Path -LiteralPath $path)) { throw "缺少分离工具或模型：$path" }
}
& $sepPy -c "import torch; assert torch.cuda.is_available(), 'CUDA 不可用'; print('CUDA OK:', torch.cuda.get_device_name(0))"
if ($LASTEXITCODE -ne 0) { throw '分离环境 CUDA 自检失败。' }
```

在 Windows 受限工作区，若 BS-RoFormer 加载完成后卡在读取 PCM，检查堆栈是否停在 `numba.core.caching` 的临时文件创建。处理《爱的港湾》EP.3、EP.4 时，将 `NUMBA_CACHE_DIR` 设为工作区内的可写目录，并把 `NUMBA_CACHE_LOCATOR_CLASSES` 设为 `UserProvidedCacheLocator`，随后同一模型从原片分段继续在 CUDA 上运行。只在启动这批分离任务的终端中设置这两个环境变量。

---

## 2. 人声分离最容易踩的 5 个坑（以及强制规避写法）

1. **没把便携 FFmpeg 放进 `PATH`**：`audio-separator` 内部读写音频依赖 `ffmpeg`，未注入 `PATH` 会直接报错或静音截断。
2. **整片直接分离**：40 分钟以上长音频直接喂 BS-RoFormer 极易显存爆掉、命令超时或尾段漂移。必须按 **2–3 分钟分段（前后各留 2 秒重叠）** 逐段分离。
3. **直接喂视频或非 44.1 kHz 音轨**：不同源片可能是 48 kHz Opus/AAC，不先统一解码为 **44.1 kHz 双声道 16-bit PCM WAV**，分离前后容易出现采样率重采样舍入或封装前滚（preroll）偏移。
4. **未确认泰语音轨流号**：部分多音轨原片 `0:a:0` 不是泰语原声，必须先用 `ffprobe` 核实音轨索引再 `-map`。
5. **不留原片起点清单（`orig_start_sec`）**：分段产物若不登记实际起点秒数，合稿还原全片时轴就会整体错位。

---

## 3. 探测、切片与分节清单

以下命令以首段 `P001` 为例。产物写入本期 `中文字幕制作/工作稿/`，试跑通过后按分节清单处理其余段。

### Step 1：先用 `ffprobe` 确认原片参数与泰语音轨

```powershell
$src = 'C:\Users\flora\Downloads\YouTube\你的节目目录\原片.mkv'
ffprobe -v error -show_entries 'format=duration:stream=index,codec_type,codec_name,width,height,sample_rate,channels,r_frame_rate,start_time:stream_tags=language,title' -of json $src
```

在 `工作稿/制作笔记.md` 记原片版本、所选画面、泰语流的绝对 `index`、帧率、分辨率与时长。先听确认音轨，EP.1 有泰语原声被标为 `eng` 的实例。

### Step 2：切出轻量看画片

按分节清单预定的实际起止切片，夹在原片范围内，末段按剩余时长取值；若 B 类全片时长 ≤ 5 分钟，直接从 `0.000s` 编出单个看画片（不切分、无接缝）。示例沿用 Studio v4 看画编码，无损原声另按需抽取。横版或竖版都保持原画幅比例，设定输出高为 480。首段从零开始时省略 `-ss`，避免部分 Opus 原片首段触发寻址前滚差异。非零起点必须将 `$startSec` 对齐到原片帧间隔的整数倍（如 25 fps 取 `0.040 s` 整数倍），并在滤镜末尾加 `setpts=PTS-STARTPTS`，防止编码后的视频流 `start_time` 偏移一帧。旧命令使用 `-avoid_negative_ts make_zero` 时曾测得偏移，当前命令切完仍逐段验收。

```powershell
$workRoot = Join-Path (Split-Path -LiteralPath $src) '中文字幕制作\工作稿'
$chunkId = 'P001'
$workDir = Join-Path $workRoot "分节媒体\$chunkId"
New-Item -ItemType Directory -Force -Path $workDir | Out-Null

$thaiStream = 2  # 换为 ffprobe 中已确认的绝对 index
$startSec = 0.0  # 实际起点（非零时须对齐原片帧间隔整数倍，含前余量）
$durSec = 122.0  # 实际工作片时长，含余量，本例正文 120 秒
$invariant = [Globalization.CultureInfo]::InvariantCulture
$seekArgs = if ($startSec -gt 0) { @('-ss', $startSec.ToString('F3', $invariant)) } else { @() }
$duration = $durSec.ToString('F3', $invariant)
$samples = [int64][Math]::Round($durSec * 48000)
$clipMp4 = Join-Path $workDir "$chunkId.preview.mp4"

if (Test-Path -LiteralPath $clipMp4) { throw '工作片已存在，请先核对当前试跑文件。' }
foreach ($quality in @(28, 30)) {
    $candidate = Join-Path $workDir "$chunkId.preview.crf$quality.mp4"
    ffmpeg -v error -nostdin -n @seekArgs -i $src -t $duration `
        -map 0:v:0 -map "0:$thaiStream" -sn -dn `
        -vf "scale=w='max(2,round(480*dar/2)*2)':h=480,setsar=1,setpts=PTS-STARTPTS" `
        -c:v libx264 -preset veryfast -crf $quality -pix_fmt yuv420p -bf 0 `
        -af "aresample=48000:async=1:first_pts=0,apad,atrim=end_sample=$samples,asetpts=PTS-STARTPTS" `
        -ac 2 -c:a aac -b:a 96k -movflags +faststart $candidate
    if ($LASTEXITCODE -ne 0) { throw '工作片编码失败。' }
    if ((Get-Item -LiteralPath $candidate).Length -le 25000000) {
        Move-Item -LiteralPath $candidate -Destination $clipMp4
        break
    }
}
if (!(Test-Path -LiteralPath $clipMp4)) { throw '看画片超过 25 MB，请按完整话轮缩短本段后重新试跑。' }
```

### Step 3：需要时抽取原声并分离人声（RTX 4070 CUDA）

B 类可直接登记清单。A 类需要分离的区间用与看画片相同的实际起止和泰语流抽取原声。

```powershell
$tools   = if ($env:WORKBENCH_TOOLS_DIR) { $env:WORKBENCH_TOOLS_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench' }
$sepRoot = Join-Path $tools 'vocal-separator'
$origWav = Join-Path $workDir 'original44k.wav'
$vocalsDir = $workDir

ffmpeg -v error -nostdin -n @seekArgs -i $src -t $duration `
    -map "0:$thaiStream" -ac 2 -ar 44100 -c:a pcm_s16le $origWav
if ($LASTEXITCODE -ne 0) { throw '原声抽取失败。' }

& "$sepRoot\venv\Scripts\audio-separator.exe" $origWav `
    --model_file_dir "$sepRoot\models" `
    -m 'model_bs_roformer_ep_317_sdr_12.9755.ckpt' `
    --single_stem Vocals `
    --output_format WAV `
    --output_dir $vocalsDir `
    --use_autocast
if ($LASTEXITCODE -ne 0) { throw '人声分离失败。' }
```

把输出的 `original44k_(Vocals)_model_bs_roformer_ep_317_sdr_12.9755.wav` 重命名为 `vocals44k.wav`，与原声配对保存。使用需要 16 kHz 输入的 ASR 或分人工具时再转一份。

```powershell
$vocalWav = Join-Path $vocalsDir 'vocals44k.wav'
$asrWav = Join-Path $vocalsDir 'vocals16k.wav'
ffmpeg -v error -nostdin -n -i $vocalWav -ac 1 -ar 16000 -c:a pcm_s16le $asrWav
```

### Step 4：生成配对清单（`工作稿/分节.tsv`）

在 `工作稿/分节.tsv` 每段写一行（UTF-8 TSV），记录正文起止、工作片在原片的实际起点与时长、原片泰语流号、文件及验收记录。工作片实际终点为 `orig_start_sec + clip_dur_sec`。B 类未生成的配对 WAV 留空。独立手动交接可将同一份清单复制为包内 `00_分节与时间对照.tsv`，按包内相对路径更新文件列，核对时码字段一致。Studio 生成的原生清单按其版本保留。

```tsv
chunk_id	scene	assign_start_sec	assign_end_sec	orig_start_sec	clip_dur_sec	source_audio_stream	clip_mp4	orig_wav	vocal_wav	sync_report	status
P001	开场	0.0	120.0	0.0	122.0	2	分节媒体/P001/P001.preview.mp4	分节媒体/P001/original44k.wav	分节媒体/P001/vocals44k.wav	分节媒体/P001/sync.json	verified
```

片内时码按 **`原片时码 = orig_start_sec + 片内时码`** 回算一次。已标原片时码的稿件直接并入；以正文范围分工，并回听交界处决定完整话轮归属。

---

## 4. 音画双向测试（工程层 + 内容层）

预处理交付完成工程验收。涉及转写、辨人、翻译或成片时，另记录实际做过的听校与画面检查。

### A. 工程层音画同步测试（机器硬验收，不通过不得进入下一环节）

#### 1) 封装起点、时长与完整解码检查

核对工作片的音视频封装起点与预定工作片时长。已抽取配对的原声或人声时，另核对两条 WAV 的时长及完整解码。试烧和成片按实际定剪时长检查。

```powershell
# 各工作片检查大小、封装起点、时长和完整解码
(Get-Item -LiteralPath $clipMp4).Length
ffprobe -v error -show_entries 'format=duration:stream=codec_type,start_time,nb_frames,duration' -of json $clipMp4
ffmpeg -v error -xerror -nostdin -i $clipMp4 -map 0:v:0 -map 0:a:0 -f null -
if ($LASTEXITCODE -ne 0) { throw '看画片完整解码失败。' }

# 仅已抽取的 WAV 需要此项
foreach ($wav in @($origWav, $vocalWav)) {
    if (!$wav -or !(Test-Path -LiteralPath $wav)) { continue }
    ffprobe -v error -show_entries 'format=duration:stream=sample_rate,channels' -of json $wav
    ffmpeg -v error -xerror -nostdin -i $wav -map 0:a:0 -f null -
    if ($LASTEXITCODE -ne 0) { throw "音轨完整解码失败：$wav" }
}
```

工作片不超过 25,000,000 字节，音视频流的 `start_time` 都为零，媒体时长与计划时长相差不超过 50 ms。对已生成的配对 WAV 用同一时长基准。完整解码退出码为 0 且 stderr 为空。若末段到实际片尾、音轨有缺口或预定起点落在两帧之间，先用原片帧和声音事件确认实际范围，再修正清单或切点。

#### 2) 抽样测量音频滞后与相关性

将下面脚本保存为本期 `工作稿/check_av_sync.py`（Python、NumPy、FFmpeg）。`--source-audio` 与 `--target-audio` 接受各自的 FFmpeg 流选择器，例如 `0:2` 为文件内绝对流编号 2，`0:a:0` 为第一条音轨。测量时在 `-i` 之后用 `-ss` 从解码音频取窗，避免压缩流快速寻址影响抽样波形。长片靠后的抽查窗耗时会增加。[Reaction 复测](workflow-validation.md#切片与同步示例复验--2026-12-10)

```python
import argparse
import json
import subprocess

import numpy as np


def load_mono_16k(path: str, audio_map: str, start_sec: float, duration: float) -> np.ndarray:
    seek = ["-ss", f"{start_sec:.3f}"] if start_sec > 0 else []
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", path, *seek,
        "-t", f"{duration:.3f}", "-map", audio_map, "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
    ]
    pcm = subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768.0


def measure_lag(ref: np.ndarray, cand: np.ndarray, sr: int = 16000, max_lag_ms: int = 500):
    n = min(len(ref), len(cand))
    if n < sr // 10:
        return {"lag_ms": None, "correlation": None, "warning": "有效样本不足 0.1 秒，请调整测试窗"}
    a = ref[:n] - np.mean(ref[:n])
    b = cand[:n] - np.mean(cand[:n])
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    if denom < 1e-12:
        return {"lag_ms": None, "correlation": None, "warning": "静音或能量过低，请改选有声测试点"}
    max_lag = min(int(sr * max_lag_ms / 1000), n - 1)
    lags = np.arange(-max_lag, max_lag + 1)
    # FFT 互相关，毫秒级精度
    size = 1 << (2 * n - 1).bit_length()
    corr_full = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    scores = np.array([corr_full[lag % size] / denom for lag in lags])
    idx = int(np.argmax(scores))
    return {"lag_ms": round(float(lags[idx]) * 1000.0 / sr, 2), "correlation": round(float(scores[idx]), 5)}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, help="原片路径")
    p.add_argument("--target", required=True, help="待测工作片 / 人声轨 / 试烧成片")
    p.add_argument("--source-audio", default="0:a:0", help="原片泰语音轨的 FFmpeg 流选择器")
    p.add_argument("--target-audio", default="0:a:0", help="待测文件内的 FFmpeg 流选择器")
    p.add_argument("--orig-start", type=float, default=0.0, help="待测文件在原片的起点（秒），整片成片填 0")
    p.add_argument("--probe-at", type=float, nargs="+", required=True, help="测试点在待测文件内的秒数（如 10 60 110）")
    p.add_argument("--window", type=float, default=8.0, help="每个测试点截取窗口秒数")
    args = p.parse_args()
    if args.orig_start < 0 or args.window <= 0 or any(t < 0 for t in args.probe_at):
        p.error("起点须为非负值，测试窗时长须大于零")

    results = []
    for t in args.probe_at:
        ref = load_mono_16k(args.source, args.source_audio, args.orig_start + t, args.window)
        cand = load_mono_16k(args.target, args.target_audio, t, args.window)
        res = measure_lag(ref, cand)
        res.update({"target_time_s": t, "source_time_s": round(args.orig_start + t, 3),
                    "target_audio": args.target_audio, "source_audio": args.source_audio})
        results.append(res)
    print(json.dumps(results, ensure_ascii=False, indent=2))
```

示例测试点适用于前文 122 秒的工作片。按真实时长挑首、中、尾部的同一发声事件，短尾段用 `--window` 缩短，避免窗口超出待测文件。

```powershell
$syncScript = Join-Path $workRoot 'check_av_sync.py'
python -X utf8 $syncScript --source $src --source-audio "0:$thaiStream" `
    --target $clipMp4 --target-audio '0:a:0' --orig-start $startSec --probe-at 5 60 110

# 已分离的人声使用有对白的测试点
python -X utf8 $syncScript --source $src --source-audio "0:$thaiStream" `
    --target $vocalWav --target-audio '0:a:0' --orig-start $startSec --probe-at 10 65 105

# 约 40 分钟整片示例，按本片实际音轨及首、中、修订处、尾调整
python -X utf8 $syncScript --source $src --source-audio "0:$thaiStream" `
    --target $finalMp4 --target-audio '0:a:0' --orig-start 0 --probe-at 15 600 1200 2200
```

- **封装零起点**来自 FFprobe。**`lag_ms`** 是原片与目标在所测窗口中波形最接近的位置差。按原声混音导出的工作片或成片，抽测 `|lag_ms| ≤ 10 ms` 且各窗无明显累积偏移。分离人声按有对白的窗口抽测 `|lag_ms| ≤ 20 ms`，同样检查是否随时间漂移。记录实测值。
- **`correlation`** 衡量该窗波形相似程度。原声混音可把 0.99 作为波形保真检查值。低于此值时核对音轨映射、底噪和编码损失，换有明确声源的窗口复测，并用同版 WAV 或 FLAC 比对有无偏移与漏声。人声分离会改变波形，相关性只供辅助判断。无有效样本或无法确认对齐时，把该窗记为待核并重新取证。

#### 3) 画面帧对齐与视觉抽检（Visual Frame-Sync Check）

在工作片中挑 2–3 个清晰视觉锚点（镜头切换瞬间、人物张嘴/拍手、原片花字刚出现的一帧），同时从原片（`orig_start + t`）与工作片（`t`）抽帧对比：

```powershell
$t = 42.5
$tOrig = $startSec + $t
ffmpeg -v error -nostdin -y -ss $tOrig -i $src     -frames:v 1 (Join-Path $workDir "sync_orig_${t}.png")
ffmpeg -v error -nostdin -y -ss $t     -i $clipMp4 -frames:v 1 (Join-Path $workDir "sync_clip_${t}.png")
```

- **工作片抽帧检查**：两张图必须是同一画面/同一切镜边沿，无关键帧错位。
- **试烧/成片抽帧检查**：同时检查中文字幕位置（底部居中或原泰文正上方留间距）、人物分色、昵称图标字形（`Lalee❤️` / `Lalee💢`）、贴近左边缘的站子 Logo 是否避让原台标和顶注，以及亮暗背景下的可读性、人物脸部与原画面文字的遮挡情况。

---

### B. 内容层音画双向质检

具备音视频输入的主译先听同版原声、看画面并按话轮记稿。能解码文件而当前会话无法直接听音时，以泰语 ASR 候选和画面辅助出稿，记录仍需回听的区间。需要核对争议词时优先用 [Typhoon 和 Thonburian Whisper](independent-thai-translation.md#windows-命令)寻找窄窗候选。手动包按需求附已筛选的候选，Studio 的听写和分人按[工作台入口](local-studio.md)操作。

需要复用已安装的 Whisper CPP 或匿名分人时，先确认 `$asrWav` 指向当前段的 16 kHz 单声道 WAV。有分离人声可选配对轨，直接处理 B 类可抽同段原声。分人结果只供定位。

```powershell
# 1) Whisper CPP CUDA 泰语初识（优先用干净人声轨；轻声段可另跑原声 16k WAV 交叉比对）
& "$tools\asr\bin\whisper-cli.exe" -m "$tools\asr\models\ggml-large-v3-turbo-q5_0.bin" `
    -f $asrWav -l th -osrt -of (Join-Path $workDir "$chunkId.vocals.th")

# 2) 说话人换人候选（输出已自动加上 orig_start_sec 偏移）
$diarRoot = (Resolve-Path 'output/speaker-diarization').Path
$env:PYTHONPATH = Join-Path $diarRoot 'packages'
python -X utf8 scripts/speaker_diarization.py $asrWav --offset $startSec `
    --segmentation-model (Join-Path $diarRoot 'sherpa-onnx-pyannote-segmentation-3-0/model.onnx') `
    --embedding-model (Join-Path $diarRoot '3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx') `
    > (Join-Path $workDir "$chunkId.turns.tsv")
```

对泰文底稿和有疑问的话轮，按下表交叉核对。

| 检查方向 | 具体动作 | 要拦住的典型错误 |
| --- | --- | --- |
| **音 → 画**（听声查画） | 听清原声/人声轨的换人点、停顿、称呼（`พี่/น้อง`、`หนู`、`เรา`、`ตัวเอง`、`Lalee`、`Lumi`）和笑点后，**抽看对应时刻画面或播放工作片**，核对谁在动口型、视线看向谁、镜头是否切走但仍在画外接话、手里拿的什么物品。 | 把画外音/工作人员错标成 Lena 或 Miu；弄反受话人；把玩偶 Lumi 与真人混淆；把戏内角色与本人混译。 |
| **画 → 音**（看画查音） | 顺着工作片画面巡检：凡看到人物张嘴、点头应答、突然转头逗趣、画面底部出现原片泰文或闪现花字，**必须切回原声（不仅是人声轨）**复听该区间。 | BS-RoFormer 吃掉极轻声、耳语、气音或抢话句尾导致漏句；把节目后期吐槽花字误当人物对白；把滚动泰文重复译两遍；译文提前剧透下一句。 |
| **双轨互证**（人声轨 ↔ 原声轨） | 重 BGM 段以人声轨辨词为主；凡出现 ASR 乱码、极短句、重叠抢话、合唱或情感语气判断（如 `Lalee❤️` vs `Lalee💢`），必须对照原声 WAV 确认。 | 只听人声轨导致语气误判、漏掉背景插话或合唱歌词。 |

仍有歧义、两轨矛盾或画面也无法确认说话人的条目，**不要猜写定稿**，统一登记到本期 `工作稿/待复核.tsv`（写明原片起止时码、听到什么、画面线索、待确认问题），并在 SE 中加书签留给人工听校。

---

## 5. 预处理委托模板（Codex/Claude）

把新下载好的视频路径替换后，按素材音质二选一发送：

### B 类原声清楚

> 本次只做独立手动预处理。先读 `AGENTS.md`、`docs/long-video-workflow.md` 和 `docs/agent-audio-visual-runbook.md`，核对音质后按 B 类执行。
>
> 本次素材路径：`[填入本机原片完整路径]`
>
> 1. 跑 `ffprobe` 音轨探测与工具路径检查，汇报原片分辨率、时长、泰语音轨流号及同目录已有平台字幕。
> 2. 切一段 480p 看画片并检查体积、零起点、完整解码、原声滞后和画面对应。本地接手方能直接读片并通过试跑时，可试 4–5 分钟，网页手动交接从约 2–2.5 分钟起试。超出 25 MB 或接手方读取不稳时按话轮缩段。
> 3. 试跑通过后批量切片，正文前后各留约 2 秒上下文。提交各段 `P00X.preview.mp4`、分节清单、同步记录及同版英文 SRT 原件（如有），英文注明只读复核条件。

### A 类强配乐、嘈杂或抢话多

> 本次只做独立手动预处理。先读 `AGENTS.md`、`docs/subtitle-workflow.md` 和 `docs/agent-audio-visual-runbook.md`，圈出 A 类区间。
>
> 本次素材路径：`[填入本机原片完整路径]`
>
> 1. 先跑手册第 1 节的 Preflight 自检与 `ffprobe` 音轨探测，汇报 GPU CUDA 状态、工具路径和原片音视频流信息。
> 2. 先试一段难辨素材，切出约 2–3 分钟的 480p 看画片和同起止 44.1 kHz 双声道 PCM WAV。用本机 BS-RoFormer 分离人声。做起止与完整解码检查、抽样测音频偏移和画面，记录数值及路径。
> 3. 验收通过后批量处理待分离区间，完整话轮优先，正文前后各留约 2 秒上下文。交接时附看画片、分节清单、同步记录、需要核听的配对原声与人声，以及同版英文 SRT 原件（如有）。已有影响理解的字卡或疑难声音窗可连同原片时码附上。
