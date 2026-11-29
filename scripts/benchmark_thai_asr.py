"""Compare a local Thai recognizer on the three pinned public TVSpeech recordings.

Run with the Studio Python interpreter. Example:
  python scripts/benchmark_thai_asr.py --engine rnnt --report results.md
  python scripts/benchmark_thai_asr.py --engine whisper --model-dir PATH --name NEW_MODEL
An external local recognizer can also supply --predictions JSON keyed by audio_id,
with values {"pcm_sha256": "...", "text": "..."} and --name MODEL_VERSION.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import urlopen
import wave


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.thai_metrics import edit_distance, normalized

CACHE = ROOT / ".runtime/studio-tvspeech"
DATASET = "https://huggingface.co/datasets/typhoon-ai/TVSpeech"
# Freeze the actual waveform and the exact human reference for like-for-like runs.
SAMPLES = {
    0: ("5c6hg2Vn43M_24416_53728", "b019fe339802a23b4148298e93c7a2414fd60593c3f6c9e1f05ea8b08e5cbd32",
        "2e83b798b65ea8499a67a6e09ca25d1f89147962394eda6ed453ba78f599d184"),
    250: ("NpKmGZ0nZWg_167008_196256", "529d88afbf2228d11fcf7bb5eb4dbce4ba92684dae415b6392e9328c099d35fa",
          "402e2d7dcaa942f99a1841d71108c986e1504b252670d1d1343a83dae39d5364"),
    500: ("7L7yCgjYAR4_3378048_3406416", "c0fa5866214696263d96ca3f5175f5f0b0717f67464c3436c0f9d213ea92b073",
          "b8f418f8a7fc666847489b11b34d7bc040f78b5a7c046aebc40320d42c21568a"),
}
MODELS = {
    "whisper": ("Typhoon Whisper Large v3 CT2", ".runtime/studio-audio/typhoon-whisper-large-v3-ct2"),
    "rnnt": ("Typhoon RNN-T INT8", ".workbench-data/models/typhoon-asr-th-int8"),
    "qwen17": ("Qwen3-ASR 1.7B INT8", ".runtime/studio-audio/qwen3-asr-1.7b-int8"),
    "qwen06": ("Qwen3-ASR 0.6B INT8", "output/speaker-diarization/qwen3-asr-0.6b-int8"),
}


def read_sample(folder, index, fetch):
    metadata, audio = folder / f"{index}.json", folder / f"{index}.audio"
    missing = not (metadata.is_file() and audio.is_file())
    if missing:
        if not fetch:
            raise ValueError(f"缺少公开测试集第 {index} 行。用 --fetch 获取三个公开样本。")
        query = urlencode(dict(dataset="typhoon-ai/TVSpeech", config="default", split="test", offset=index, length=1))
        with urlopen("https://datasets-server.huggingface.co/rows?" + query, timeout=30) as response:
            row = json.load(response)["rows"][0]["row"]
        ref = {key: row[key] for key in ("audio_id", "sentence")}
        wav_url = next(track["src"] for track in row["audio"] if track["type"] == "audio/wav")
        with urlopen(wav_url, timeout=45) as response:
            audio_bytes = response.read()
    else:
        ref = json.loads(metadata.read_text(encoding="utf-8-sig"))
        audio_bytes = audio.read_bytes()
    with wave.open(io.BytesIO(audio_bytes)) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"第 {index} 行的 WAV 规格已变化。")
        pcm = wav.readframes(wav.getnframes())
    actual = (ref["audio_id"], sha256(pcm).hexdigest(), sha256(ref["sentence"].encode()).hexdigest())
    if actual != SAMPLES[index]:
        raise ValueError(f"第 {index} 行的音频或参考稿与固定评测不符，无法比较。")
    if missing:
        folder.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(audio_bytes)
        metadata.write_text(json.dumps(ref, ensure_ascii=False), encoding="utf-8")
    return ref["sentence"], pcm


def recognizer(key, folder, stack):
    import numpy as np
    from thai_audio_windows import decode_sherpa, make_qwen, make_transducer

    if not folder.is_dir():
        raise ValueError(f"本机缺少此模型目录：{folder}")
    if key == "whisper":
        from studio_speech import cuda_directory
        dll = cuda_directory()
        if dll and os.name == "nt":
            stack.enter_context(os.add_dll_directory(dll))
            os.environ["PATH"] = dll + os.pathsep + os.environ["PATH"]
        from faster_whisper import WhisperModel
        engine = WhisperModel(str(folder), device="cuda", compute_type="float16", local_files_only=True)
        options = dict(language="th", beam_size=5, temperature=0.0, condition_on_previous_text=False,
                       vad_filter=False, word_timestamps=True)
        def transcribe(samples):
            segments, _ = engine.transcribe(samples, **options)
            return "".join(s.text for s in segments)
        settings = dict(runtime="faster-whisper " + version("faster-whisper"), device="cuda", precision="fp16", **options)
    else:
        qwen = key.startswith("qwen")
        engine = make_qwen(folder, max_new_tokens=384) if qwen else make_transducer(folder, "typhoon")
        def transcribe(samples):
            return decode_sherpa(engine, samples, "Thai" if qwen else None).text
        settings = dict(runtime="sherpa-onnx " + version("sherpa-onnx"), device="cpu", threads=4)
        if qwen:
            settings.update(max_new_tokens=384, language="Thai")
    return lambda pcm: transcribe(np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768), settings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--engine", choices=MODELS)
    source.add_argument("--predictions", type=Path, help="Score a separately run local candidate using its audio IDs and PCM hashes")
    parser.add_argument("--model-dir", type=Path, help="Alternative local model compatible with the selected engine")
    parser.add_argument("--name", help="Candidate model name/version (required for alternative models)")
    parser.add_argument("--samples", type=Path, default=CACHE)
    parser.add_argument("--fetch", action="store_true", help="Download missing public rows, verifying frozen hashes")
    parser.add_argument("--report", type=Path, help="Save the printable Markdown report for import into Studio")
    parser.add_argument("--json", type=Path, help="Save the scores, hashes and decoder settings as JSON")
    args = parser.parse_args()
    if (args.model_dir or args.predictions) and not args.name:
        parser.error("请用 --name 标明候选型号与版本。")
    if args.predictions and args.model_dir:
        parser.error("--model-dir 仅用于 --engine。")
    name = args.name or MODELS[args.engine][0]
    with ExitStack() as stack:
        inputs = {idx: read_sample(args.samples, idx, args.fetch) for idx in SAMPLES}
        if args.engine:
            model_dir = args.model_dir or ROOT / MODELS[args.engine][1]
            decode, settings = recognizer(args.engine, model_dir, stack)
            settings["model_dir"] = str(model_dir.resolve())
        else:
            preds = json.loads(args.predictions.read_text(encoding="utf-8-sig"))
            if set(preds) != {spec[0] for spec in SAMPLES.values()}:
                raise ValueError("候选结果须覆盖全部三个固定 audio_id。")
            settings = {"runtime":"外部本机听写结果", "predictions_sha256":sha256(args.predictions.read_bytes()).hexdigest()}
        results = []
        for idx, (reference, pcm) in inputs.items():
            audio_id, pcm_hash, ref_hash = SAMPLES[idx]
            if args.engine:
                candidate = decode(pcm)
            else:
                value = preds[audio_id]
                if value["pcm_sha256"] != pcm_hash or not isinstance(value["text"], str):
                    raise ValueError(f"第 {idx} 行的候选内容或输入哈希不符。")
                candidate = value["text"]
            baseline = normalized(reference)
            edits = edit_distance(baseline, normalized(candidate))
            results.append(dict(index=idx, audio_id=audio_id, pcm_sha256=pcm_hash, ref_sha256=ref_hash,
                                seconds=len(pcm)/32000, chars=len(baseline), edits=edits, cer=edits/len(baseline)))
    total_chars = sum(r["chars"] for r in results)
    errors = sum(r["edits"] for r in results)
    seconds = sum(r["seconds"] for r in results)
    date = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    lines = [f"{date} · {name} · TVSpeech 三段公开访谈字符错误率 {errors/total_chars:.2%}",
        f"测试集 {DATASET} · 泰语原声 → 泰文。按 NFC 和 casefold 统一，保留字母、数字、泰语组合符，移除空格及标点。",
        f"配置 {json.dumps(settings, ensure_ascii=False)}", "",
        "| 行号 | 时长（秒） | 错字编辑数 / 参考字符 | CER | PCM SHA-256 |", "|---|---:|---:|---:|---|"]
    for row in results:
        lines.append(f"| {row['index']} | {row['seconds']:.3f} | {row['edits']} / {row['chars']} | {row['cer']:.2%} | {row['pcm_sha256']} |")
    lines.extend(["", f"合计 {seconds:.3f} 秒，{errors} / {total_chars}。每片按完整录音解码。此结果仅衡量这三段的泰文听写。"])
    report = "\n".join(lines) + "\n"
    if args.json:
        args.json.write_text(json.dumps(dict(model=name, date=date, dataset=DATASET, settings=settings, rows=results,
            total=dict(seconds=seconds, edits=errors, chars=total_chars, cer=errors/total_chars)),
            ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    if args.report:
        args.report.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError) as exc:
        sys.exit(f"TVSpeech 评测未完成：{exc}")
