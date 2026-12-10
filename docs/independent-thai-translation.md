# Codex/Claude 单人本地泰译中

把节目目录和翻译要求交给 Codex/Claude，即可顺序做原声取证、中文翻译、校对稿导出和验证。有现成稿时保留原文件及书签，优先处理缺译、否定、人称、角色名和关键动词。首次下载公开模型后，下面的识别和导出均可离线运行。

## 一集怎样做完

1. **找对音轨。** 用 FFprobe 列出原片的音轨、时长和起点，选同版泰语原声。先看一个有明确张口和收声的短样，分别查能否解码画面和音频、本次会话能否实际听辨。只有直接回听过的区间记为听校。已有校对稿和书签先原样备份到本期工作稿。原声清楚时直接使用同版音画，重配乐或密集抢话处先配对原声与分离人声，逐段记实际原片起点并检查偏移。[本机工具及对齐步骤](agent-audio-visual-runbook.md)
2. **第一遍从原声找话轮。** 从片头走到片尾，按场景逐段落盘。可以实际听音时先听写；会话仅能读文件、图像和识别结果时，先用泰语专训模型跑原声，把识别候选和词级时间放到相应镜头。对照近景口型、服装、场记动作、原片泰文字卡，分别记录角色台词、片场指令、演员闲聊、歌词和画面花字。切到听者反应镜头时，画面人物仍可能只在听。
3. **复查会改变意思的词。** 把争议词及前后一句各自裁窗，在同一原片时码比较原声、人声、两种架构的泰文结果。再向前后移动窗边界，检查词是否落在本句、相邻话轮或重复拍摄的另一条里。一个识别器在八种声道上说出同一个词，只算一种模型；另一种模型返回相反意思时查看实际动作、泰文花字和上下文。音乐延续、重复套话和沉默都可能产生流畅的假句。VAD 起止及说话人聚类供定位。
4. **逐轮译成中文。** 在当期工作稿「泰中对照.tsv」填写原片起点、终点、类别、说话人、泰文证据或候选、中文、备注。类别用 dialogue、song 或 screen，时码用 HH:MM:SS,mmm。原声只支持部分意思时，只取能独立成立且不会误导的那部分。无法确定否定、对象或应答方向时，保留泰文分歧和窄时段，中文留空，另入「待复核.tsv」。演戏时区分角色用名字自称和演员私下互称。英文参考轨只按项目已规定的条件逐段只读核对。[台词、称呼和分色](subtitle-workflow.md)
5. **用整片时轴收尾。** 顺查片头、接缝、多人抢话、片尾，再反查中文稿的关键动词是否有对应泰文依据。疑点窗含前后余量时核对整个窗的原稿话轮。先在本期工作稿下的新目录导出，核对 SRT 对白与歌词、ASS 花字、各自书签和人工修订。选亮暗背景、泰文字卡、长句和抢话的代表画面试烧。核对后将当前一套字幕和书签归入 `字幕校对/`，保留实际听校区间、缺译数及待核原因，随交付附投稿选项。确认投稿成片时再从原片压制。[SE 与交付](subtitle-workflow.md#validation)

## Windows 命令

以下 PowerShell 在仓库根目录运行。单个 Agent 可以直接执行。已装 Python 3.11、NumPy、sherpa-onnx 2.0.3、FFmpeg 和 whisper.cpp 的机器可复用现有文件。新机可用项目的 Windows 工具安装入口准备 FFmpeg、FFprobe 与 whisper.cpp；两个 FFmpeg 程序需放在同一目录。[Windows 工具安装](windows-setup.md)

~~~powershell
$pkgDir = 'output/speaker-diarization/packages'
if (!(Test-Path "$pkgDir/sherpa_onnx")) {
    python -m pip install --target $pkgDir 'numpy==1.25.2' 'sherpa-onnx==2.0.3'
}
$env:PYTHONPATH = (Resolve-Path $pkgDir).Path
python scripts/install_thai_asr.py
python scripts/install_thai_asr.py --model thonburian
~~~

下载器固定版本并校验每个文件的 SHA-256，重复运行会验证已下载文件。Typhoon INT8 权重约 138 MB，Thonburian Whisper large-v3 Q5_0 约 1.08 GB。源音频只交给本地进程。[Typhoon 原模型](https://huggingface.co/typhoon-ai/typhoon-asr-realtime) · [Typhoon ONNX，CC BY 4.0](https://huggingface.co/juti-ai/typhoon-asr-realtime-onnx) · [Thonburian 原模型](https://huggingface.co/biodatlab/whisper-th-large-v3-combined) · [Thonburian GGML，Apache 2.0](https://huggingface.co/Freitag621/thonburian-whisper-large-v3-ggml)

以下用本机 EP.1 复现。换片时更改节目目录、原片文件和第一段时码。多音轨原片用 `--audio-track` 指定已核实的泰语音轨，它按音频流从 0 编号，对应 FFmpeg `0:a:N` 的 `N`。先用轻量的 Typhoon 取整段候选，需要第二架构时加泰语专训 Whisper。每次选择新输出名，原结果可与下一轮逐窗比对。

~~~powershell
$ep = 'C:\Users\flora\Downloads\CH3Plus\2025-10-24_01 Behind the scene รักสุดท้าย My Safe Zone EP.1'
$media = Join-Path $ep '2025-10-24_01.mp4'
$work = Join-Path $ep '中文字幕制作\工作稿'
$toolsDir = 'C:\Users\flora\AppData\Local\Programs\SubtitleWorkbench'
$ff = (Get-ChildItem (Join-Path $toolsDir 'ffmpeg') -Filter ffmpeg.exe -Recurse | Select-Object -First 1).FullName
$typhoon = '.workbench-data/models/typhoon-asr-th-int8'
$whisper = Join-Path $toolsDir 'asr/bin/whisper-cli.exe'
$thaiLarge = '.workbench-data/models/thonburian-th-large-v3/thonburian-large-v3-q5_0.bin'
$runId = Get-Date -Format 'yyyyMMdd-HHmmss'
$runs = Join-Path $work "本地泰译中/$runId"
New-Item -ItemType Directory -Force -Path $runs | Out-Null

python -X utf8 scripts/thai_audio_windows.py $media --span 0 120 --typhoon-model $typhoon --ffmpeg $ff --out "$runs/scene01.jsonl"
python -X utf8 scripts/thai_audio_windows.py $media --span 112.62 114.83 --pad 0 --typhoon-model $typhoon --whisper-cli $whisper --whisper-model $thaiLarge --ffmpeg $ff --out "$runs/marriage.jsonl"
python -X utf8 scripts/thai_audio_windows.py "$work/chunks/c01/vocals16k.wav" --span 111.60 119.20 --pad 0 --typhoon-model $typhoon --whisper-cli $whisper --whisper-model $thaiLarge --ffmpeg $ff --out "$runs/marriage-with-context.jsonl"
python -X utf8 scripts/thai_audio_windows.py $media --gaps "$work/待复核.tsv" --typhoon-model $typhoon --ffmpeg $ff --out "$runs/all-gaps.jsonl"
~~~

「待复核.tsv」用「原片起点」「原片终点」「状态」三列选取状态以「缺译」开头的行。用已对齐的人声片段重跑时，将输入换为该段 WAV，并用 --origin 指定**工作片在原片的实际起点**。例如 EP.1 第四段含片头上下文，实际从 358 秒开始。结果中的 target_ms、window_ms 和 Typhoon 词的时间均已还原到原片，不能第二次加偏移。

~~~powershell
python -X utf8 scripts/thai_audio_windows.py "$work/chunks/c04/vocals16k.wav" --origin 358 --span 457.6 463.8 --pad 0 --typhoon-model $typhoon --ffmpeg $ff --out "$runs/corn-vocals.jsonl"
~~~

**循环配乐盖住一两个词时**，从有前后文的原声 WAV 估计反复出现的伴奏频谱，再从目标短窗里削弱它。脚本使用 NumPy、SciPy，输出单声道 16 kHz WAV 和一份原片起止时间记录。用常规分离、原声和这个结果交叉比较，保留相同词在原片上的锚点。EP.1 的两次排戏中，01:54 和 05:45 附近都由此找到了 ชอบผู้ชาย（喜欢男人）。准备时要给滤波器实际存在的前后文，只有两三秒的 WAV 不够估计背景。

本机的 Zipformer 放在下例目录中。新机按上游页面的 Thai 2024-06-20 小节下载模型，给 --zipformer-model 传入解包后含 encoder、decoder、joiner 和 tokens.txt 的目录。[sherpa-onnx 泰语 Zipformer 下载说明](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/zipformer-transducer-models.html#sherpa-onnx-zipformer-thai-2024-06-20-thai)

~~~powershell
python -m pip install --target $pkgDir --no-deps 'scipy==1.13.0'
python -X utf8 scripts/suppress_repeating_music.py "$work/chunks/c03/original44k.wav" "$runs/second-take.wav" --source-offset 238 --start 344.6 --end 347.3 --context 14 --strength mild
python -X utf8 scripts/thai_audio_windows.py "$runs/second-take.wav" --origin 344.6 --span 344.6 347.3 --pad 0 --typhoon-model $typhoon --zipformer-model 'output/speaker-diarization/zipformer-thai-int8' --ffmpeg $ff --out "$runs/second-take.jsonl"
~~~

需要模型对照时，可用 `--qwen-model` 指向备用的本地 Qwen3-ASR ONNX 目录，里面包含 tokenizer、`conv_frontend.onnx` 及 INT8 编解码器。当前备用目录为 `.runtime/studio-audio/qwen3-asr-1.7b-int8`，旧 0.6B 只在重现实验时用 `py -3.11 scripts/install_thai_asr.py --model qwen06-legacy` 恢复。Studio 的 Qwen-Audio 3.1 使用独立的百炼云端入口。[Studio 听写选项](local-studio.md)

脚本为每个窗建立新识别流并指定 Thai。JSONL 保存原片范围、取样范围和 PCM 哈希，可回查各模型是否读取同一段声音。数字全零的输入直接记为空。`review_flags` 标出连环重复及相对时长异常的候选，另看画面判断真实重复和笑场。[sherpa-onnx 的 Qwen3-ASR 调用示例](https://github.com/k2-fsa/sherpa-onnx/blob/master/python-api-examples/offline-qwen3-asr-decode-files.py)

**导出一套新校对稿。** 从泰中对照表读取有中文的行。画面花字进 ASS，歌词和对白同时进 SRT 与 ASS。可选「书签」列只放希望在 SE 回查的问题，未提供这列时使用「备注」。有原片花字遮挡的行，可在「ASS排版」列写入试烧确认过的位置标签。已有单片样式可以用 `--template` 指定只有样式、尚未加入事件的 ASS 文件。`--out-dir` 使用本期工作稿下尚未建立的子目录。核对导出和已有手修稿，按片合入手改、归档上一套字幕和书签后，再将本期当前校对稿置于 `字幕校对/`。

~~~powershell
python -X utf8 scripts/export_thai_review.py "$work/泰中对照.tsv" --duration '00:18:27,615' --name 'My Safe Zone EP01 花絮.zh-Hans' --out-dir "$runs/校对稿"
~~~

## EP.1 实测

原片长 18:27.615，唯一一条 AAC 立体声音轨的语言标签写着 eng，实际能在原声中定位到泰语对白。上一稿的 75 个缺译区间全部进入泰语专训模型和 Qwen 的本地复查。另对相同 PCM 做了六段语言设置对照。Qwen 自动判语种时四段输出中文，固定 Thai 后六段都输出泰文。三秒数字静音在固定 Thai 时也触发了长串泰文重复。因此字幕取舍必须落实到台词、原声位置和场景。

- 01:52 的旧稿出现“骗我”。Typhoon 和 Zipformer 都识出“为什么结婚”。把分离人声的上下文扩到 01:51.60–01:59.20，泰语专训 Whisper 也辨出 แต่งงานกับ…ทำไม 和后一句 ชอบผู้ชาย。称呼结合 Alin 在这场戏用名字自称，中文处理为“你为什么要跟我结婚？”。同一个窄窗里，Qwen 和通用 Whisper 给出的字都不可靠。
- 07:39 谈到玉米。只切旧字幕长度时，识别像是另一句话；把窗口扩到 07:37.60–07:43.80 后，原声中的 สีขาว 和 เล็ก 都能定位回旧句。这次应保留“白色的，小小的”。
- 14:21 节目花字是一句提问。短窗在原声和分离人声中多次识出另一个 เลี้ยง，画面里 Lena 也转头作答。花字和她的回答各自占一条。15:46 的相似音则在多次裁窗后仍出现“哭”和另一种读法，保留待核。

本轮交付的 SRT 从 153 条增至 179 条，另订正 9 条原有译文或时轴，ASS 还保留 11 条花字。75 个旧标记中，3 个整段补完、17 个补回部分内容、1 个查明是已覆盖的接缝。整理余下时段后，复核表有 80 行缺译标记，合并相接或重叠时码后共 72 段，含音乐与杂声。字幕经格式解析和四处画面试渲，本次没有逐句直接听校。
