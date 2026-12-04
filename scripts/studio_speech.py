"""Prepare Studio speech evidence from local inference or a cloud transcript."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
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


def cloud_interval(row, duration):
    start, end = row.get("begin_time"), row.get("end_time")
    if type(start) is not int or type(end) is not int or not 0 <= start < min(end, duration):
        raise ValueError("百炼转写结果的时间戳无效")
    return start, min(end, duration)


def cloud_sentences(payload, duration):
    transcripts = payload.get("transcripts") if isinstance(payload, dict) else None
    if not isinstance(transcripts, list):
        raise ValueError("百炼转写结果缺少有效的 transcripts")
    sentences = []
    for transcript in transcripts:
        items = transcript.get("sentences") if isinstance(transcript, dict) else None
        if not isinstance(items, list):
            raise ValueError("百炼转写结果缺少有效的 sentences")
        if not items and transcript.get("text"):
            raise ValueError("百炼转写结果有文本但缺少字幕时码")
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                raise ValueError("百炼转写结果包含无效的句子")
            text = item["text"].strip()
            words = item.get("words")
            if words is None:
                words = []
            if not isinstance(words, list) or any(not isinstance(word, dict) for word in words):
                raise ValueError("百炼转写结果包含无效的词时间戳")
            if not text:
                if any(word.get("text") or word.get("punctuation") for word in words):
                    raise ValueError("百炼转写结果有词但缺少对应的句子文本")
                continue
            start, end = cloud_interval(item, duration)
            # Preserve the returned word evidence even when it cannot be aligned faithfully.
            word_evidence = [{key: word[key] for key in ("begin_time", "end_time", "text", "punctuation")
                              if key in word} for word in words]
            sentences.append(dict(begin_time=start, end_time=end, text=text, words=word_evidence))
    return sorted(sentences, key=lambda sentence: sentence["begin_time"])


def cloud_words(sentence, duration):
    """Map token times onto the provider's exact Thai spelling, spacing and punctuation."""
    text = sentence["text"]
    tokens = []
    for word in sentence["words"]:
        word_text, punctuation = word.get("text"), word.get("punctuation") or ""
        if not isinstance(word_text, str) or not isinstance(punctuation, str):
            return []
        token = re.sub(r"\s+", "", word_text + punctuation)
        if not token:
            continue
        try:
            start, end = cloud_interval(word, duration)
        except ValueError:
            return []
        if (tokens and start < tokens[-1][1]) or start < sentence["begin_time"] or end > sentence["end_time"]:
            return []
        tokens.append((token, start, end))
    if not tokens or "".join(token for token, _, _ in tokens) != re.sub(r"\s+", "", text):
        return []
    character_ends = [match.end() for match in re.finditer(r"\S", text)]
    fragments = []
    previous = consumed = 0
    for token, start, end in tokens:
        consumed += len(token)
        stop = character_ends[consumed - 1]
        fragments.append(SimpleNamespace(start=start / 1000, end=end / 1000, word=text[previous:stop]))
        previous = stop
    return fragments


def cloud_evidence(payload, duration, ranges, directory, manual, review_flags):
    sentences = cloud_sentences(payload, duration)
    if manual:
        result = [dict(start=sentence["begin_time"], end=sentence["end_time"], candidates=[], stem=None,
                       text=sentence["text"], flags=[]) for sentence in sentences]
    else:
        continuous = []
        for index, sentence in enumerate(sentences):
            words = cloud_words(sentence, duration)
            prefix = " " if index else ""
            if words:
                words[0].word = prefix + words[0].word
            continuous.append(SimpleNamespace(start=sentence["begin_time"] / 1000, end=sentence["end_time"] / 1000,
                              text=prefix + sentence["text"], words=words))
        full_text, result = align_continuous(continuous, ranges, duration)
        for index, (start, end, speakers) in enumerate(ranges):
            folder = directory / "voices" / f"{start}-{end}"
            item = dict(start=start, end=end, candidates=speakers, stem=None, text=full_text.get(index, ""), flags=[])
            if (folder / "A.wav").is_file() and (folder / "B.wav").is_file():
                item["has_stems"] = True
            result.append(item)
    for item in result:
        item["text"] = item["text"].strip()
        item["flags"].extend(review_flags(item["text"], (item["end"] - item["start"]) * 16))
    return {"result": {"language": "th", "sentences": sentences},
            "windows": sorted(result, key=lambda item: item["start"])}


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
    parser.add_argument("mode", choices=("split", "asr", "compare", "cloud"))
    parser.add_argument("wav", type=Path)
    parser.add_argument("rttm", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--original-wav", type=Path)
    parser.add_argument("--asr", choices=("whisper_th", "qwen", "qwen17", "typhoon"), default="whisper_th")
    parser.add_argument("--manual", action="store_true")
    args = parser.parse_args()
    if args.manual and args.mode != "cloud":
        parser.error("--manual is only available for cloud alignment")
    with wave.open(str(args.wav), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Expected mono PCM16 at 16 kHz")
        duration = wav.getnframes() // 16
        ranges = [] if args.mode == "compare" or args.manual else list(windows(args.rttm.read_text(encoding="utf-8"), duration))
        if args.mode == "cloud":
            from thai_audio_windows import review_flags
            payload = json.loads(args.model.read_text(encoding="utf-8"))
            evidence = cloud_evidence(payload, duration, ranges, args.directory, args.manual, review_flags)
            (args.directory / "transcription.json").write_text(json.dumps(evidence, ensure_ascii=False), encoding="utf-8")
            return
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
