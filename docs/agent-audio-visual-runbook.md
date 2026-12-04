# 初版制作工具调用与音画双向测试手册

本手册面向在本机 Windows 上执行初版听写、人声分离与质检的 AI Agent（如 GPT-Terra / Codex）及本地脚本流程，配合[字幕制作流程](subtitle-workflow.md)、[长片切段与回并](long-video-workflow.md)与[Windows 工具与操作](windows-setup.md)使用。

> **执行铁律（跑预处理前必须遵守）**
> 1. 用户只委托预处理时，输出完整解码参考、按区间切片、配对人声、对齐检验及清单。用户委托 Codex 翻译时，完成这些步骤后继续做泰文听写候选、说话人核对、中文初译和字幕交付。操作见[单人本地泰译中](independent-thai-translation.md)。
> 2. **轻量看画工作片体积铁律**：供多模态模型观看的视频切片必须压至 **480p、CRF 28、AAC 96k**（每段约 2 分钟，单文件严格控制在 **≤ 25 MB**，严禁 ≥ 50 MB，绝对禁止接近或超过 100 MB）。
> 3. 严禁猜测工具路径或用系统 CPU 硬跑人声分离，必须调用下表指定的便携工具和 RTX 4070 CUDA 环境。
> 4. 严禁把 30–60 分钟整片音轨一次性塞进人声分离；必须按场景/话轮分段处理（每段约 2 分钟，前后各留 2 秒重叠），先拿 **1 段试跑并通过音画双向测试**，再批量跑其余分段。
> 5. 严禁只听人声分离轨定稿：BS-RoFormer 会削弱部分极轻声、气音、合唱与抢话句尾，**必须成对保留 `original44k.wav` 与 `vocals44k.wav` / `vocals16k.wav`**，疑难处回原声复核。
> 6. 严禁用英文轨生成转写、初译、补词或校时；英文轨仅在原声仍无法辨认或独立初译后做逐段只读对照。
> 7. 手动交给 Gemini 独立听译时，从同版原片准备 P 编号看画片及原声，原样附上下载时保存的随片英文字幕供只读复核，工作台的既有稿件和人物标记留在本机。[独立手动交接](long-video-workflow.md#独立手动交接原声与随片英文) 走 Studio 内置交接时，在工作台确认内容切点、勾选参考材料，再按段发送或直连。[Studio 内置交接](long-video-workflow.md#studio-内置交接)
> 8. 产出的中间文件、切片、人声轨与对齐报告统一写入该期 `中文字幕制作/工作稿/`，不污染 `字幕校对/` 和 `最终交付/`。

---

## 1. 本机工具清单与职责分工

本机便携工具根目录默认位于 `%LOCALAPPDATA%\Programs\SubtitleWorkbench`（如设置 `WORKBENCH_TOOLS_DIR` 则以该变量为准），本机已验证 GPU 为 **NVIDIA GeForce RTX 4070（torch 2.6.0+cu124，CUDA 可用）**。

| 环节 | 应调用的工具 | 本机路径 | 用途与禁止事项 |
| --- | --- | --- | --- |
| 媒体探测 / 切片 / 抽音 / 截帧 / 压制 | FFmpeg 9.0.2 & ffprobe | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\ffmpeg\ffmpeg-9.0.2-essentials_build\bin\ffmpeg.exe`（同目录 `ffprobe.exe`） | 所有切工作片、抽音轨、抽帧比对和硬烧成片都必须先将此目录加入当前会话 `PATH`。 |
| 人声分离（重 BGM / 嘈杂 / 抢话） | `audio-separator`（BS-RoFormer） | 程序：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\vocal-separator\venv\Scripts\audio-separator.exe`<br>模型目录：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\vocal-separator\models`<br>模型：`model_bs_roformer_ep_317_sdr_12.9755.ckpt` | 必须喂 **44.1 kHz 双声道 16-bit PCM WAV**，且带 `--single_stem Vocals --output_format WAV --use_autocast`。禁止直接喂 MKV/MP4 或整部超长视频。 |
| 本地泰语 ASR（命令行批量） | Whisper CPP（CUDA） | 程序：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\asr\bin\whisper-cli.exe`<br>模型：`%LOCALAPPDATA%\Programs\SubtitleWorkbench\asr\models\ggml-large-v3-turbo-q5_0.bin` | 喂 **16 kHz 单声道 16-bit PCM WAV**，固定 `-l th`。人声轨和原声轨分别留存识别稿，标注所用音频来源。 |
| 说话人换人候选 | `speaker_diarization.py`（sherpa-onnx 2.0.3） | 脚本：`scripts/speaker_diarization.py`<br>运行库与模型：`output/speaker-diarization/`（`packages`、`sherpa-onnx-pyannote-segmentation-3-0/model.onnx`、`3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx`） | 输入必须为 **16 kHz 单声道 16-bit PCM WAV**，传 `--offset <原片起点秒>`。只输出 `speaker_00` 等换人候选，最终人名必须靠画面+原声核实。 |
| 音画对齐检验 | 全局 Python 3.11 + NumPy | `python`（系统 3.11，含 `numpy`） | 用于自动计算切片、人声轨、试烧成片与原片之间的毫秒级延迟（`lag_ms`）和波形相关系数。 |
| 场景边界参考（可选） | LosslessCut | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\LosslessCut\LosslessCut.exe` | **仅用于人工看场景边界和导出切点 CSV**。禁止直接拿无损关键帧剪切产物做零起点精确校时片。 |
| 听校 / 排版 / 试烧 | Subtitle Edit 5.3.0 | `%LOCALAPPDATA%\Programs\SubtitleWorkbench\SubtitleEdit\SubtitleEdit.exe` | 最终人工听校（`F5` 回放、`Ctrl+Shift+B` 书签）、合并字幕、局部试烧。 |

### 启动前自检（Preflight）

抽音与直接听辨分别检查。FFmpeg 抽取 5–10 秒原声，先用 `ffprobe` 核对音频流和时长，再用本机 ASR 验证能从该文件读出语音。如果本次会话提供音频输入，再用同一小样确认模型能实际接收音频。播放器能打开 WAV、命令能读取文件、ASR 已出泰文，是三个可分别记录的结果。若会话丢弃音频输入，继续保留同版原声与分离人声，用原声转写和画面完成可判断的初译。将需直接辨词、辨人、辨语气的片段按原片时码留给具备音视频输入的复核方。只有实际回听的区间才记为听校完成。

每次开工先跑一遍下列 PowerShell 自检；任一项失败立即停下排查，不要硬跑后续步骤：

```powershell
$tools = if ($env:WORKBENCH_TOOLS_DIR) { $env:WORKBENCH_TOOLS_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench' }
$ffbin = (Get-ChildItem -LiteralPath (Join-Path $tools 'ffmpeg') -Filter ffmpeg.exe -Recurse | Select-Object -First 1).DirectoryName
$env:PATH = "$ffbin;$env:PATH"

$sepExe   = Join-Path $tools 'vocal-separator\venv\Scripts\audio-separator.exe'
$sepPy    = Join-Path $tools 'vocal-separator\venv\Scripts\python.exe'
$sepModel = Join-Path $tools 'vocal-separator\models\model_bs_roformer_ep_317_sdr_12.9755.ckpt'
$whisper  = Join-Path $tools 'asr\bin\whisper-cli.exe'
$wModel   = Join-Path $tools 'asr\models\ggml-large-v3-turbo-q5_0.bin'

foreach ($p in @("$ffbin\ffmpeg.exe", "$ffbin\ffprobe.exe", $sepExe, $sepModel, $whisper, $wModel)) {
    if (-not (Test-Path -LiteralPath $p)) { throw "缺少必需工具或模型: $p" }
}
& ffmpeg -version | Select-Object -First 1
& $sepPy -c "import torch; assert torch.cuda.is_available(), 'CUDA 不可用'; print('CUDA OK:', torch.cuda.get_device_name(0))"
python -c "import numpy; print('Python NumPy OK:', numpy.__version__)"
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

## 3. 标准预处理流程：探测 → 切片 → 人声分离 → 建清单

以下步骤全部在当前节目目录的 `中文字幕制作/工作稿/` 下执行（以单段试跑 `c01` 为例，试跑通过后再按 `分节.tsv` 循环批处理）。

### Step 1：先用 `ffprobe` 确认原片参数与泰语音轨

```powershell
$src = 'C:\Users\flora\Downloads\YouTube\你的节目目录\原片.mkv'
ffprobe -v error -show_entries 'format=duration:stream=index,codec_type,codec_name,sample_rate,channels,r_frame_rate,start_time:stream_tags=language,title' -of json $src
```

确认：视频流编号（通常 `0:v:0`）、泰语原声音轨编号（通常 `0:a:0`）、帧率、分辨率与总时长，并记入 `工作稿/制作笔记.md`。

### Step 2：同一起点精确切出「看画工作片」与「44.1 kHz 原声 WAV」

注意：`-ss` 与 `-t` 必须完全一致，重编码输出保证 `video.start_time == 0` 且 `audio.start_time == 0`：

```powershell
$workDir   = 'C:\Users\flora\Downloads\YouTube\你的节目目录\中文字幕制作\工作稿\chunks'
$vocalsDir = Join-Path $workDir 'vocals'
New-Item -ItemType Directory -Force -Path $workDir, $vocalsDir | Out-Null

$chunkId  = 'c01_0000_0200'
$startSec = 0.0      # 原片实际起点（秒），例如第二段重叠 2 秒则写 118.0
$durSec   = 124.0    # 实际切出时长（秒），含尾部重叠

$clipMp4  = Join-Path $workDir "$chunkId.mp4"
$origWav  = Join-Path $workDir "$chunkId.orig44k.wav"

# 1) 看口型/辨画面/核花字的轻量工作片（精确寻址重编码，零起点）
# 实测提示（EP.5 Reaction）：若源片为 Opus/AAC 且 `-ss` 非 0，`libx264` 默认 B-frames 与 `-avoid_negative_ts make_zero`
# 易带来约 80 ms 视频起点偏移与 ~21 ms AAC priming 延迟；可改用 `-vf "scale=-2:480,setpts=PTS-STARTPTS" -af "asetpts=PTS-STARTPTS" -bf 0`
# （省略 `-avoid_negative_ts make_zero`），首段从 0 起播时亦可直接混入已校准的 `P001.original.flac`，确保 `start_time=0.0` 与 `|lag_ms| <= 1 ms`。
ffmpeg -v error -nostdin -y -ss $startSec -i $src -t $durSec `
    -map 0:v:0 -map 0:a:0 -vf 'scale=960:-2' `
    -c:v libx264 -preset ultrafast -crf 22 -pix_fmt yuv420p `
    -c:a aac -b:a 192k -ar 48000 -ac 2 -avoid_negative_ts make_zero $clipMp4

# 2) 与工作片严格同起止的 44.1 kHz 双声道 PCM 原声（专供 BS-RoFormer 与原声回听）
ffmpeg -v error -nostdin -y -ss $startSec -i $src -t $durSec `
    -map 0:a:0 -ac 2 -ar 44100 -c:a pcm_s16le $origWav
```

### Step 3：运行 BS-RoFormer 提取纯净人声（RTX 4070 CUDA）

```powershell
$tools   = if ($env:WORKBENCH_TOOLS_DIR) { $env:WORKBENCH_TOOLS_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\SubtitleWorkbench' }
$sepRoot = Join-Path $tools 'vocal-separator'

& "$sepRoot\venv\Scripts\audio-separator.exe" $origWav `
    --model_file_dir "$sepRoot\models" `
    -m 'model_bs_roformer_ep_317_sdr_12.9755.ckpt' `
    --single_stem Vocals `
    --output_format WAV `
    --output_dir $vocalsDir `
    --use_autocast
```

分离完成后，在 `$vocalsDir` 会生成 `c01_0000_0200.orig44k_(Vocals)_model_bs_roformer_ep_317_sdr_12.9755.wav`。**立刻将其重命名为规范路径** `$chunkId.vocals44k.wav`，并保留 `$origWav` 配对，随后为 ASR / 说话人检测另转一份 16 kHz 单声道 WAV：

```powershell
$vocalWav = Join-Path $vocalsDir "$chunkId.vocals44k.wav"
$asrWav   = Join-Path $vocalsDir "$chunkId.vocals16k.wav"
ffmpeg -v error -nostdin -y -i $vocalWav -ac 1 -ar 16000 -c:a pcm_s16le $asrWav
```

### Step 4：生成配对清单（`工作稿/分节.tsv`）

每段必须写一行到 `工作稿/分节.tsv`（UTF-8，Tab 分隔）：

```tsv
chunk_id	scene	assign_start_sec	assign_end_sec	orig_start_sec	clip_dur_sec	clip_mp4	orig_wav	vocal_wav	sync_lag_ms	sync_corr	status
c01_0000_0200	开场	0.0	120.0	0.0	124.0	chunks/c01_0000_0200.mp4	chunks/c01_0000_0200.orig44k.wav	chunks/vocals/c01_0000_0200.vocals44k.wav	0.0	0.9994	verified
```

> **时码回算铁律**：片段内所有字幕与说话人候选时间，统一按 **`原片时码 = orig_start_sec + 片段内时码`** 还原，并用 `assign_start_sec` ~ `assign_end_sec` 处理相邻分段重叠区去重。

---

## 4. 音画双向测试（工程层 + 内容层）

任何切片、人声分离轨、初译底稿或试烧成片，必须完成下面两层双向测试并留存记录。

### A. 工程层音画同步测试（机器硬验收，不通过不得进入下一环节）

#### 1) 封装起点、时长与完整解码检查

对每个工作片 `clipMp4`、原声 `origWav`、分离人声 `vocalWav`（以及最终试烧/成片 MP4）检查：

```powershell
# 1. 检查音视频流 start_time 均为 0.000000，且时长误差 <= 50 ms
ffprobe -v error -show_entries 'format=duration:stream=codec_type,start_time,nb_frames,duration' -of json $clipMp4
ffprobe -v error -show_entries 'format=duration:stream=sample_rate,channels' -of json $origWav
ffprobe -v error -show_entries 'format=duration:stream=sample_rate,channels' -of json $vocalWav

# 2. 完整解码零错误检查（有任意输出即不合格）
ffmpeg -v error -i $clipMp4 -f null -
```

**合格标准**：
- `video.start_time == 0.000000` 且 `audio.start_time == 0.000000`；
- `clipMp4`、`origWav`、`vocalWav` 三者 `duration` 相互误差 `<= 0.05 s`；
- 完整解码退出码为 `0` 且 stderr 为空。

#### 2) 音频互相关零偏移测试（验证切片、人声分离、试烧零漂移）

将下面脚本保存为本期 `工作稿/check_av_sync.py`（仅依赖全局 Python + NumPy + FFmpeg），对「原片对应区间 vs 工作片」「原片对应区间 vs 人声分离轨」「原片 vs 试烧成片」跑毫秒级延迟与相关系数检验：

```python
import argparse, json, subprocess, tempfile
from pathlib import Path
import wave
import numpy as np

def load_mono_16k(media_path: str, start_sec: float, dur_sec: float) -> np.ndarray:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        cmd = [
            "ffmpeg", "-v", "error", "-nostdin", "-y",
            "-ss", f"{start_sec:.3f}", "-i", media_path, "-t", f"{dur_sec:.3f}",
            "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(tmp_path),
        ]
        subprocess.run(cmd, check=True)
        with wave.open(str(tmp_path), "rb") as w:
            data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64)
        return data / 32768.0
    finally:
        tmp_path.unlink(missing_ok=True)

def measure_lag(ref: np.ndarray, cand: np.ndarray, sr: int = 16000, max_lag_ms: int = 500):
    n = min(len(ref), len(cand))
    a = ref[:n] - np.mean(ref[:n])
    b = cand[:n] - np.mean(cand[:n])
    if np.linalg.norm(a) < 1e-6 or np.linalg.norm(b) < 1e-6:
        return {"lag_ms": None, "correlation": 0.0, "warning": "静音或能量过低，请改选有人声的测试点"}
    max_lag = int(sr * max_lag_ms / 1000)
    lags = np.arange(-max_lag, max_lag + 1)
    # FFT 互相关，毫秒级精度
    size = 1 << (2 * n - 1).bit_length()
    corr_full = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    scores = np.array([corr_full[lag % size] / denom for lag in lags])
    idx = int(np.argmax(scores))
    return {"lag_ms": round(float(lags[idx]) * 1000.0 / sr, 2), "correlation": round(float(scores[idx]), 5)}

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, help="原片路径")
    p.add_argument("--target", required=True, help="待测工作片 / 人声轨 / 试烧成片")
    p.add_argument("--orig-start", type=float, default=0.0, help="待测文件在原片的起点（秒），整片成片填 0")
    p.add_argument("--probe-at", type=float, nargs="+", required=True, help="测试点在待测文件内的秒数（如 10 60 110）")
    p.add_argument("--window", type=float, default=8.0, help="每个测试点截取窗口秒数")
    args = p.parse_args()

    results = []
    for t in args.probe_at:
        ref = load_mono_16k(args.source, args.orig_start + t, args.window)
        cand = load_mono_16k(args.target, t, args.window)
        res = measure_lag(ref, cand)
        res.update({"target_time_s": t, "source_time_s": round(args.orig_start + t, 3)})
        results.append(res)
    print(json.dumps(results, ensure_ascii=False, indent=2))
```

调用示例与合格阈值：

```powershell
# 测工作片 vs 原片（要求 |lag_ms| <= 10 ms，correlation >= 0.99）
python -X utf8 check_av_sync.py --source $src --target $clipMp4 --orig-start $startSec --probe-at 5 60 110

# 测分离人声轨 vs 原片（挑有人声的时刻；要求 |lag_ms| <= 20 ms，无整体漂移）
python -X utf8 check_av_sync.py --source $src --target $vocalWav --orig-start $startSec --probe-at 10 65 105

# 测试烧/最终成片 MP4 vs 原片（抽首、中、修订处、尾至少 4 处；要求 |lag_ms| <= 10 ms，correlation >= 0.99）
python -X utf8 check_av_sync.py --source $src --target $finalMp4 --orig-start 0 --probe-at 15 600 1200 2200
```

> 说明：由于 BS-RoFormer 剥离了 BGM，人声轨与原片的 `correlation` 会低于重编码音频（尤其重 BGM 段落），**对人声轨主要看 `|lag_ms| <= 20 ms` 且各测试点 lag 稳定不随时间递增**；若 lag 持续漂移或 `|lag_ms| > 20 ms`，说明切片起点、采样率或分离过程有问题，必须重做。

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

### B. 内容层音画双向质检（初版转写、辨人与初译必做）

工程零偏移通过后，才用 `$asrWav` 跑泰语转写与说话人换人候选：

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

拿到泰文底稿和换人候选后，**按两个方向交叉核对**：

| 检查方向 | 具体动作 | 要拦住的典型错误 |
| --- | --- | --- |
| **音 → 画**（听声查画） | 听清原声/人声轨的换人点、停顿、称呼（`พี่/น้อง`、`หนู`、`เรา`、`ตัวเอง`、`Lalee`、`Lumi`）和笑点后，**抽看对应时刻画面或播放工作片**，核对谁在动口型、视线看向谁、镜头是否切走但仍在画外接话、手里拿的什么物品。 | 把画外音/工作人员错标成 Lena 或 Miu；弄反受话人；把玩偶 Lumi 与真人混淆；把戏内角色与本人混译。 |
| **画 → 音**（看画查音） | 顺着工作片画面巡检：凡看到人物张嘴、点头应答、突然转头逗趣、画面底部出现原片泰文或闪现花字，**必须切回原声（不仅是人声轨）**复听该区间。 | BS-RoFormer 吃掉极轻声、耳语、气音或抢话句尾导致漏句；把节目后期吐槽花字误当人物对白；把滚动泰文重复译两遍；译文提前剧透下一句。 |
| **双轨互证**（人声轨 ↔ 原声轨） | 重 BGM 段以人声轨辨词为主；凡出现 ASR 乱码、极短句、重叠抢话、合唱或情感语气判断（如 `Lalee❤️` vs `Lalee💢`），必须对照原声 WAV 确认。 | 只听人声轨导致语气误判、漏掉背景插话或合唱歌词。 |

仍有歧义、两轨矛盾或画面也无法确认说话人的条目，**不要猜写定稿**，统一登记到本期 `工作稿/待复核.tsv`（写明原片起止时码、听到什么、画面线索、待确认问题），并在 SE 中加书签留给人工听校。

---

## 5. 发给 GPT-Terra 的标准开工指令（可直接复制）

把新下载好的视频路径替换后，直接发给 GPT-Terra：

> 请先阅读仓库中的 `AGENTS.md`、`docs/subtitle-workflow.md` 和 `docs/agent-audio-visual-runbook.md`，严格按手册执行，不要自创路径或跳过检验。
>
> 本次素材路径：`[填入本机原片完整路径]`
>
> 请按以下顺序推进，**第 2 步未通过前不要批量跑全片**：
> 1. 先跑手册第 1 节的 Preflight 自检与 `ffprobe` 音轨探测，汇报 GPU CUDA 状态、工具路径和原片音视频流信息。
> 2. 只先切出前 1 段（约 2 分钟）做试跑：按手册第 3 节切出看画工作片（`960:-2`）与同起止 44.1 kHz 双声道 PCM 原声 WAV，用本机 `vocal-separator\venv\Scripts\audio-separator.exe` + `model_bs_roformer_ep_317_sdr_12.9755.ckpt`（CUDA）分离人声。
> 3. 对该试跑段执行手册第 4 节 A 的工程层音画同步测试：`ffprobe` 起止校验、完整解码零报错、`check_av_sync.py` 毫秒级 lag 与相关性测试、2 处画面抽帧对比，把实测数值和产物路径汇报给我。
> 4. 工程校验通过后，再按每段约 2 分钟（前后各留 2 秒重叠）批处理全片：输出 `manifest.json`、每段 `original44k.wav`、`vocals44k.wav`/`vocals16k.wav` 以及 **480p 轻量看画切片（单段 ≤ 25 MB）**，并完成 0 ms 对齐校验。**到此为止即可交接，不要跑 Whisper 翻译或生成机器中文初稿。**
