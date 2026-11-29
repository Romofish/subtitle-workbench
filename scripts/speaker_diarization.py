"""Generate speaker-turn candidates from a 16 kHz mono PCM WAV."""

import argparse
import csv
import math
from pathlib import Path
import sys
import wave


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("--segmentation-model", type=Path, required=True)
    parser.add_argument("--embedding-model", type=Path, required=True)
    parser.add_argument("--rttm", type=Path, help="Write turn candidates in RTTM format")
    parser.add_argument("--speakers", type=int, default=-1,
                        help="Known speaker count. Omit to estimate the count.")
    parser.add_argument("--offset", type=float, default=0.0,
                        help="Start time of the WAV clip in the source video, in seconds.")
    args = parser.parse_args()
    if args.speakers != -1 and args.speakers < 1:
        parser.error("--speakers must be positive")
    if not math.isfinite(args.offset) or args.offset < 0:
        parser.error("--offset must be a finite non-negative number")
    for path in (args.wav, args.segmentation_model, args.embedding_model):
        if not path.is_file():
            parser.error(f"File not found: {path}")

    try:
        import numpy as np
        import sherpa_onnx
    except ImportError as error:
        parser.exit(1, f"Install the numpy and sherpa-onnx Python packages: {error}\n")

    with wave.open(str(args.wav), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            parser.error("Input must be 16 kHz mono 16-bit PCM WAV")
        audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float32)
    audio /= 32768.0

    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(args.segmentation_model)),
            num_threads=4,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(args.embedding_model), num_threads=4,
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=args.speakers, threshold=0.5,
        ),
    )
    if not config.validate():
        parser.exit(1, "Invalid speaker diarization model configuration.\n")

    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    if len(audio) == 0:
        parser.error("Input WAV has no audio samples")
    turns = diarizer.process(audio).sort_by_start_time()
    if args.rttm:
        with args.rttm.open("w", encoding="utf-8") as handle:
            for turn in turns:
                handle.write(f"SPEAKER local 1 {turn.start + args.offset:.3f} {turn.end-turn.start:.3f} "
                             f"<NA> <NA> speaker_{turn.speaker:02d} <NA> <NA>\n")
        return
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(("start_seconds", "end_seconds", "speaker"))
    for turn in turns:
        writer.writerow((
            f"{turn.start + args.offset:.3f}",
            f"{turn.end + args.offset:.3f}",
            f"speaker_{turn.speaker:02d}",
        ))


if __name__ == "__main__":
    main()
