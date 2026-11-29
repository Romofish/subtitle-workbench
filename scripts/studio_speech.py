"""Local inference for the Studio worker. Run ASR and CUDA separation in separate processes."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import wave

import numpy as np


RATE = 16000
MAX_WINDOW_MS = 10000


def windows(rttm, duration):
    events = defaultdict(Counter)
    for line in rttm.splitlines():
        if not line.strip():
            continue
        kind, _, _, onset, length, _, _, speaker, *_ = line.split()
        if kind != "SPEAKER":
            continue
        start = max(0, round(float(onset) * 1000))
        end = min(duration, round((float(onset) + float(length)) * 1000))
        if start < end:
            events[start][speaker] += 1
            events[end][speaker] -= 1
    active = Counter()
    previous = 0
    spans = []
    for time in sorted(events):
        speakers = sorted(s for s, count in active.items() if count > 0)
        if speakers and previous < time:
            if spans and spans[-1][1:] == [previous, speakers]:
                spans[-1][1] = time
            else:
                spans.append([previous, time, speakers])
        active.update(events[time])
        previous = time
    for start, end, speakers in spans:
        for left in range(start, end, MAX_WINDOW_MS):
            yield left, min(left + MAX_WINDOW_MS, end), speakers


def read_samples(wav, start, end):
    wav.setpos(start * 16)
    return np.frombuffer(wav.readframes((end - start) * 16), dtype="<i2").astype(np.float32) / 32768


def write_wav(path, samples):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(np.rint(np.clip(samples * 32768, -32768, 32767)).astype("<i2").tobytes())


def align_continuous(segments, ranges, duration):
    """Keep words crossing a turn or outside detected speech available for human review."""
    starts = [row[0] for row in ranges]
    aligned = defaultdict(list)
    uncertain = []
    for segment in segments:
        previous = None
        words = segment.words or [segment]
        for word in words:
            text = getattr(word, "word", None) or getattr(word, "text", "")
            left = max(0, min(round(word.start * 1000), duration - 1))
            right = min(duration, max(left + 1, round(word.end * 1000)))
            if not text.strip() or right <= left:
                continue
            index = bisect_right(starts, (left + right) / 2) - 1
            if index >= 0:
                start, end, _ = ranges[index]
                covered = min(right, end) - max(left, start)
                if covered >= 0.8 * (right - left):
                    aligned[index].append(text)
                    previous = None
                    continue
            if previous is not None and left - previous["end"] <= 350:
                previous["text"] += text
                previous["end"] = right
            else:
                previous = dict(start=left, end=right, candidates=[], stem=None, text=text,
                                flags=["unmatched_speech"])
                uncertain.append(previous)
    return {index: "".join(parts).strip() for index, parts in aligned.items()}, uncertain


def cuda_directory():
    tools = Path(os.environ.get("WORKBENCH_TOOLS_DIR", Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/SubtitleWorkbench"))
    portable = tools / "vocal-separator/venv/Lib/site-packages/torch/lib"
    return os.environ.get("STUDIO_CUDA_DLL_DIR") or (str(portable) if portable.is_dir() else None)


def load_separator(model):
    import onnxruntime as ort
    dll_dir = cuda_directory()
    if dll_dir:
        ort.preload_dlls(directory=dll_dir)
    else:
        ort.preload_dlls()
    options = ort.SessionOptions()
    options.log_severity_level = 3
    session = ort.InferenceSession(str(model), options, providers=["CUDAExecutionProvider"])
    if "CUDAExecutionProvider" not in session.get_providers():
        raise RuntimeError("MossFormer2 需要可用的 CUDA 12 和 cuDNN 9 运行库")
    session.disable_fallback()
    return session


def separate(session, samples, folder):
    size = len(samples)
    padded = np.pad(samples, (0, (8 - size) % 2048))
    outputs = session.run(["sources"], {"mix": padded[None, :]})[0][0, :, :size]
    if outputs.shape != (2, size) or not np.isfinite(outputs).all():
        raise ValueError("Invalid separated audio")
    # One gain for both stems preserves their relative volume.
    gain = max(1.0, float(np.max(np.abs(outputs))))
    folder.mkdir(parents=True, exist_ok=True)
    write_wav(folder / "mix.wav", samples)
    for name, output in zip(("A", "B"), outputs):
        write_wav(folder / (name + ".wav"), output / gain)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("split", "asr", "compare"))
    parser.add_argument("wav", type=Path)
    parser.add_argument("rttm", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--original-wav", type=Path)
    parser.add_argument("--asr", choices=("whisper_th", "qwen", "qwen17", "typhoon"), default="whisper_th")
    args = parser.parse_args()
    with wave.open(str(args.wav), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Expected mono PCM16 at 16 kHz")
        ranges = [] if args.mode == "compare" else list(windows(args.rttm.read_text(encoding="utf-8"), wav.getnframes() // 16))
        if args.mode == "split":
            session = None
            for start, end, speakers in ranges:
                if len(speakers) == 2:
                    if session is None:
                        session = load_separator(args.model)
                    folder = args.directory / "voices" / f"{start}-{end}"
                    separate(session, read_samples(wav, start, end), folder)
                    if args.original_wav and args.original_wav != args.wav:
                        with wave.open(str(args.original_wav), "rb") as original:
                            write_wav(folder / "mix.wav", read_samples(original, start, end))
            return
        from thai_audio_windows import decode_sherpa, make_qwen, make_transducer, review_flags
        if args.asr == "whisper_th":
            dll_dir = cuda_directory()
            if dll_dir:
                os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")
                if os.name == "nt":
                    cuda_handle = os.add_dll_directory(dll_dir)
            from faster_whisper import WhisperModel
            recognizer = WhisperModel(str(args.model), device="cuda", compute_type="float16", local_files_only=True)
            def transcribe(samples):
                segments, _ = recognizer.transcribe(samples, language="th", task="transcribe", beam_size=5,
                    temperature=0.0, condition_on_previous_text=False, vad_filter=False)
                return "".join(segment.text for segment in segments).strip()
        else:
            qwen = args.asr in ("qwen", "qwen17")
            recognizer = make_qwen(args.model, max_new_tokens=384) if qwen else make_transducer(args.model, "typhoon")
            def transcribe(samples):
                return decode_sherpa(recognizer, samples, "Thai" if qwen else None).text.strip()
        if args.mode == "compare":
            samples = read_samples(wav, 0, wav.getnframes() // 16)
            text = transcribe(samples) if len(samples) >= 4000 and np.any(samples) else ""
            (args.directory / (args.asr + ".json")).write_text(json.dumps({"text":text},ensure_ascii=False),encoding="utf-8")
            return
        result = []
        full_text = {}
        if args.asr == "whisper_th":
            segments, _ = recognizer.transcribe(str(args.wav), language="th", task="transcribe", beam_size=5,
                word_timestamps=True, temperature=0.0, condition_on_previous_text=False, vad_filter=False)
            full_text, result = align_continuous(segments, ranges, wav.getnframes() // 16)
        for index, (start, end, speakers) in enumerate(ranges):
            folder = args.directory / "voices" / f"{start}-{end}"
            for stem in (("A", "B") if (folder / "B.wav").is_file() else (None,)):
                if stem:
                    with wave.open(str(folder / (stem + ".wav")), "rb") as voice:
                        samples = read_samples(voice, 0, end - start)
                else:
                    samples = read_samples(wav, start, end)
                context = full_text.get(index, "")
                text = "" if stem else context
                if not text and len(speakers) <= 2 and len(samples) >= 4000 and np.any(samples):
                    text = transcribe(samples)
                result.append(dict(start=start, end=end, candidates=speakers, stem=stem, text=text,
                                   mix_text=context if stem else "", flags=review_flags(text, len(samples))))
            print(f"windows {index + 1}/{len(ranges)}", flush=True)
    (args.directory / "transcription.json").write_text(json.dumps({"result": {"language": "th"},
        "windows": sorted(result, key=lambda item: item["start"])}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
