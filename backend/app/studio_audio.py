"""Offline speaker-first analysis using the existing task queue and project format."""
import json
import os
from pathlib import Path
import re
import shutil
import wave

from .subtitles import new_segment, serialize

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime/studio-audio"
PYTHON = ROOT / ".runtime/studio-python/Scripts/python.exe"
QWEN = ROOT / "output/speaker-diarization/qwen3-asr-0.6b-int8"
QWEN17 = RUNTIME / "qwen3-asr-1.7b-int8"
TYPHOON = ROOT / ".workbench-data/models/typhoon-asr-th-int8"
DIAR = RUNTIME / "Nemotron-3-Diarization.q8_0.gguf"
MOSS = RUNTIME / "mossformer2_ss_16k.onnx"
SCRIPT = ROOT / "scripts/studio_speech.py"
WHISPER = RUNTIME / "typhoon-whisper-large-v3-ct2"
SHERPA = ROOT / "output/speaker-diarization"
SEGMENTATION = SHERPA / "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
EMBEDDING = SHERPA / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"


def vocal_install():
    tools = Path(os.environ.get("WORKBENCH_TOOLS_DIR") or Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/SubtitleWorkbench")
    return tools / "vocal-separator"


def settings(asr_model="whisper_th", diarizer="nemotron", separation="moss", preprocessing="original"):
    model = {"qwen": QWEN, "qwen17": QWEN17, "typhoon": TYPHOON, "whisper_th": WHISPER}[asr_model]
    cli = next((RUNTIME / "nemo").rglob("nemo-speech.exe"), None)
    reasons = []
    if not PYTHON.is_file():
        reasons.append("请先安装 Studio 语音环境，见 docs/local-studio.md")
    files = (["conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx", "tokenizer/vocab.json",
              "tokenizer/merges.txt", "tokenizer/tokenizer_config.json"] if asr_model in ("qwen","qwen17")
             else ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"])
    if asr_model == "whisper_th":
        files = ["model.bin", "config.json", "tokenizer.json", "preprocessor_config.json", "vocabulary.json"]
    if not all((model / name).is_file() for name in files):
        reasons.append(f"缺少 {asr_model} 的本地模型文件")
    if diarizer == "nemotron" and (not cli or not DIAR.is_file()):
        reasons.append("缺少 NeMo 推理程序或 Nemotron 3 权重")
    if separation == "moss" and not MOSS.is_file():
        reasons.append("缺少 MossFormer2 权重")
    if diarizer == "sherpa" and not all(p.is_file() for p in (SEGMENTATION, EMBEDDING)):
        reasons.append("缺少本机 Sherpa 分段或声纹权重")
    if preprocessing == "vocals" and not all((vocal_install() / file).is_file() for file in
            ("venv/Scripts/python.exe", "models/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
             "models/model_bs_roformer_ep_317_sdr_12.9755.yaml")):
        reasons.append("缺少 BS-RoFormer 程序或本机权重")
    if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")):
        reasons.append("需要 FFmpeg 和 ffprobe")
    return {"ready": not reasons, "reasons": reasons, "engine": "faster-whisper" if asr_model == "whisper_th" else "sherpa-onnx",
            "model": {"whisper_th": "Typhoon Whisper Large v3 CT2", "qwen": "Qwen3-ASR-0.6B INT8",
                      "qwen17":"Qwen3-ASR-1.7B INT8", "typhoon": "Typhoon ASR RNN-T INT8"}[asr_model],
            "model_path": str(model), "cli_path": str(cli or ""), "local": True}


def analyze(task, directory, wav, config, run, stage):
    options = task["studio"]
    original = wav
    if options.get("preprocessing") == "vocals":
        stage("分段减弱背景音乐", 7)
        ffmpeg = ["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-y"]
        stereo, clean = directory / "source44.wav", directory / "vocals44.wav"
        run([*ffmpeg, "-copyts", "-start_at_zero", "-i", task["_path"], "-map", f"0:{task['audio_track']}",
             "-af", "aresample=async=1:first_pts=0", "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(stereo)], "vocals.log")
        install = vocal_install()
        run([str(install / "venv/Scripts/python.exe"), "-X", "utf8", str(ROOT / "scripts/studio_vocals.py"),
             str(stereo), str(clean), str(install / "models")], "vocals.log")
        wav = directory / "vocals16.wav"
        run([*ffmpeg, "-i", str(clean), "-ac", "1", "-ar", "16000", str(wav),
             "-c:a", "flac", str(directory / "vocals.flac")], "vocals-encode.log")
        stereo.unlink()
        clean.unlink()
    rttm = directory / "turns.rttm"
    if options["diarizer"] == "nemotron":
        stage("检测说话人与抢话", 10)
        run([config["cli_path"], "diarize", str(wav), "--model", str(DIAR), "--device", "vulkan",
             "--preset", "v3-offline", "--format", "rttm", "--output", str(rttm)], "diarization.log")
    elif options["diarizer"] == "sherpa":
        stage("检测声音分段与聚类", 10)
        run([str(PYTHON), "-X", "utf8", str(ROOT / "scripts/speaker_diarization.py"), str(wav),
             "--segmentation-model", str(SEGMENTATION), "--embedding-model", str(EMBEDDING),
             "--rttm", str(rttm)], "diarization.log")
    else:
        with wave.open(str(wav), "rb") as source:
            duration = source.getnframes() / source.getframerate()
        rttm.write_text(f"SPEAKER local 1 0 {duration:.6f} <NA> <NA> unassigned <NA> <NA>\n", encoding="ascii")
    args = [str(PYTHON), "-X", "utf8", str(SCRIPT)]
    if options["separation"] == "moss" and options["diarizer"] != "manual":
        stage("分离两人同时说话的区间", 25)
        run([*args, "split", str(wav), str(rttm), str(MOSS), str(directory), "--original-wav", str(original)], "separation.log")
    stage("按话轮听写泰语", 40)
    def progress(line):
        matches = re.findall(r"windows (\d+)/(\d+)", line)
        return 40 + int(matches[-1][0]) * 55 // int(matches[-1][1]) if matches else None
    run([*args, "asr", str(wav), str(rttm), config["model_path"], str(directory),
         "--asr", options["asr_model"]], "asr.log", progress)
    evidence = json.loads((directory / "transcription.json").read_text(encoding="utf-8"))
    segments = []
    for item in evidence["windows"]:
        s = new_segment(item["start"], item["end"], item["text"])
        speakers = [label for label in item["candidates"] if label != "unassigned"]
        s.update(voice_evidence={"candidates": speakers, "stem": item["stem"],
                                 "start_ms": item["start"], "end_ms": item["end"],
                                 "mix_text": item.get("mix_text", ""), "flags": item["flags"]},
                 overlap=len(speakers) > 1, unclear=not item["text"] or bool(item["flags"]))
        segments.append(s)
    if not segments:
        raise RuntimeError("没有检测到发言。请核实音轨，或选择人工分人重新听写。")
    raw = serialize({"segments": segments}, "srt", "source")[0] if any(s["source_text"] for s in segments) else b""
    return segments, raw, evidence
