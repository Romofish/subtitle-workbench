"""Transcribe source-timed Thai audio windows for subtitle drafting and review."""

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np


def timestamp(value):
    fields = value.replace(",", ".").split(":")
    if len(fields) == 1:
        seconds = float(fields[0])
    elif len(fields) == 3:
        hours, minutes, seconds = int(fields[0]), int(fields[1]), float(fields[2])
        if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
            raise ValueError(f"Invalid timestamp: {value}")
        seconds += hours * 3600 + minutes * 60
    else:
        raise ValueError(f"Invalid timestamp: {value}")
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Invalid timestamp: {value}")
    return round(seconds * 1000)


def intervals(args):
    if args.gaps:
        with args.gaps.open(encoding="utf-8-sig", newline="") as file:
            rows = csv.DictReader(file, delimiter="\t")
            required = {"原片起点", "原片终点", "状态"}
            if not required.issubset(rows.fieldnames or []):
                raise ValueError("Missing columns in review TSV: " + ", ".join(sorted(required)))
            ranges = [(timestamp(r["原片起点"]), timestamp(r["原片终点"]))
                      for r in rows if r["状态"].startswith("缺译")]
    else:
        ranges = [(timestamp(a), timestamp(b)) for a, b in args.span]
    if any(end <= start for start, end in ranges):
        raise ValueError("Each interval needs a positive duration")
    return ranges


def windows(ranges, window_ms, overlap_ms, pad_ms, origin, media_end):
    for start, end in ranges:
        if end <= origin or start >= media_end:
            continue
        left, right = max(start - pad_ms, origin), min(end + pad_ms, media_end)
        while left < right:
            stop = min(left + window_ms, right)
            yield start, end, left, stop
            if stop == right:
                break
            left = stop - overlap_ms


def make_qwen(model, max_new_tokens=112):
    import sherpa_onnx

    return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(model / "conv_frontend.onnx"),
        encoder=str(model / "encoder.int8.onnx"),
        decoder=str(model / "decoder.int8.onnx"),
        tokenizer=str(model / "tokenizer"),
        num_threads=4, max_new_tokens=max_new_tokens,
    )


def make_transducer(model, family):
    import sherpa_onnx

    if family == "typhoon":
        encoder, decoder, joiner = "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx"
        options = {"model_type": "nemo_transducer"}
    else:
        encoder, decoder, joiner = ("encoder-epoch-12-avg-5.int8.onnx", "decoder-epoch-12-avg-5.onnx",
                                    "joiner-epoch-12-avg-5.int8.onnx")
        options = {"decoding_method": "modified_beam_search", "max_active_paths": 4}
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(model / encoder), decoder=str(model / decoder), joiner=str(model / joiner),
        tokens=str(model / "tokens.txt"), num_threads=4, provider="cpu", **options,
    )


def decode_sherpa(recognizer, samples, language=None):
    stream = recognizer.create_stream()
    if language:
        stream.set_option("language", language)
    stream.accept_waveform(16000, samples)
    recognizer.decode_stream(stream)
    return stream.result


def review_flags(candidate, samples):
    # Flag likely decoder loops for review while retaining the original text.
    compact = re.sub(r"\s+", "", candidate)
    flags = []
    if re.search(r"(.{2,48}?)\1{3,}", compact):
        flags.append("repeated_sequence")
    if len(compact) > 28 * samples / 16000:
        flags.append("high_text_rate")
    return flags


def whisper_candidate(pcm, cli, model, folder):
    wav = folder / "window.wav"
    prefix = folder / "candidate"
    with wave.open(str(wav), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(pcm)
    # Each invocation begins with a fresh decoder context.
    json_file = prefix.with_suffix(".json")
    json_file.unlink(missing_ok=True)
    subprocess.run([str(cli), "-m", str(model), "-f", str(wav), "-l", "th",
                    "-mc", "0", "-nf", "-nt", "-bs", "1", "-bo", "1", "-oj", "-of", str(prefix)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    data = json.loads(json_file.read_text(encoding="utf-8-sig"))
    return " ".join(r["text"].strip() for r in data["transcription"]).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--gaps", type=Path, help="Review TSV from this workbench")
    inputs.add_argument("--span", action="append", nargs=2, metavar=("START", "END"))
    parser.add_argument("--origin", type=timestamp, default=0, help="Source time of the input file's zero")
    parser.add_argument("--audio-track", type=int, default=0, help="Zero-based index among audio streams")
    parser.add_argument("--window", type=timestamp, default=10000, help="Seconds per independent window")
    parser.add_argument("--overlap", type=timestamp, default=2000, help="Seconds shared by adjacent windows")
    parser.add_argument("--pad", type=timestamp, default=700, help="Context in seconds on each side")
    parser.add_argument("--ffmpeg", required=True, type=Path)
    parser.add_argument("--qwen-model", type=Path)
    parser.add_argument("--typhoon-model", type=Path)
    parser.add_argument("--zipformer-model", type=Path, help="Thai epoch-12-avg-5 INT8 release")
    parser.add_argument("--whisper-cli", type=Path)
    parser.add_argument("--whisper-model", type=Path)
    parser.add_argument("--out", required=True, type=Path, help="New JSONL run file, in original-video milliseconds")
    args = parser.parse_args()
    if not 0 <= args.overlap < args.window or args.audio_track < 0:
        parser.error("Require 0 <= overlap < window and a nonnegative audio track")
    if bool(args.whisper_cli) != bool(args.whisper_model):
        parser.error("Pass both Whisper options together")
    if not any((args.qwen_model, args.typhoon_model, args.zipformer_model, args.whisper_model)):
        parser.error("Choose at least one local Thai recognizer")
    probe = args.ffmpeg.with_name("ffprobe" + args.ffmpeg.suffix)
    duration = subprocess.check_output([str(probe), "-v", "error", "-show_entries", "format=duration",
                                        "-of", "default=nw=1:nk=1", str(args.media)], text=True)
    requested = intervals(args)
    jobs = list(windows(requested, args.window, args.overlap, args.pad, args.origin,
                        args.origin + timestamp(duration.strip())))
    if not jobs:
        parser.error("No requested intervals intersect this media file")
    if args.out.exists():
        parser.error(f"Choose a new run file: {args.out}")
    qwen = make_qwen(args.qwen_model) if args.qwen_model else None
    transducers = [(name, model, make_transducer(model, name))
                   for name, model in (("typhoon", args.typhoon_model), ("zipformer", args.zipformer_model))
                   if model]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, args.out.open("x", encoding="utf-8") as output:
        for start, end, left, right in jobs:
            pcm = subprocess.check_output([str(args.ffmpeg), "-v", "error", "-nostdin",
                                           "-ss", f"{(left-args.origin)/1000:.3f}", "-i", str(args.media),
                                           "-t", f"{(right-left)/1000:.3f}", "-map", f"0:a:{args.audio_track}",
                                           "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"])
            if not pcm:
                raise ValueError(f"Empty audio at {left} ms")
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            silent = not np.any(samples)
            row = {"target_ms": [start, end], "window_ms": [left, right],
                   "media": str(args.media.resolve()), "audio_track": args.audio_track, "origin_ms": args.origin,
                   "pcm_sha256": hashlib.sha256(pcm).hexdigest(), "samples": len(samples),
                   "digital_silence": silent}
            if qwen:
                candidate = "" if silent else decode_sherpa(qwen, samples, language="Thai").text.strip()
                row.update(qwen_model=args.qwen_model.name, qwen_th=candidate,
                           thai_script_present=bool(re.search(r"[\u0e01-\u0e5b]", candidate)))
            for name, model, recognizer in transducers:
                result = None if silent else decode_sherpa(recognizer, samples)
                row[name + "_model"] = str(model.resolve())
                row[name + "_th"] = result.text.strip() if result else ""
                row[name + "_tokens"] = list(result.tokens) if result else []
                row[name + "_token_ms"] = [left + round(1000 * t) for t in result.timestamps] if result else []
            if args.whisper_cli:
                row["whisper_model"] = args.whisper_model.name
                row["whisper_th"] = "" if silent else whisper_candidate(pcm, args.whisper_cli, args.whisper_model, Path(tmp))
            row["review_flags"] = {key: review_flags(row[key], len(samples))
                                   for key in ("qwen_th", "typhoon_th", "zipformer_th", "whisper_th") if key in row}
            print(json.dumps(row, ensure_ascii=False), file=output, flush=True)
    print(f"{len(jobs)} windows written to {args.out}")


if __name__ == "__main__":
    main()
