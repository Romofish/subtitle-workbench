"""Encode local 16 kHz mono signed-16 PCM for Studio."""
import json
import sys

import numpy as np
import sherpa_onnx


def encode(extractor, pcm):
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if samples.size < 16000 or np.max(np.abs(samples)) < .002:
        raise ValueError("No usable speech sample")
    stream = extractor.create_stream()
    stream.accept_waveform(sample_rate=16000, waveform=samples)
    stream.input_finished()
    if not extractor.is_ready(stream):
        raise ValueError("Not enough audio")
    vector = np.asarray(extractor.compute(stream))
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("Unusable embedding")
    return (vector / norm).tolist()


def load_extractor(path):
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=path, num_threads=2)
    return sherpa_onnx.SpeakerEmbeddingExtractor(config)


def read_clips(source, lengths):
    for size in lengths:
        pcm = source.read(size)
        if len(pcm) != size:
            raise ValueError("Truncated PCM clip")
        yield pcm


def optional_vector(extractor, pcm):
    try:
        return encode(extractor, pcm)
    except ValueError:
        return None


def dual_batch(track, models, source):
    # One JSON header, then packed reference PCM. No enrollment clips on disk.
    header = json.loads(source.readline())
    extractors = [load_extractor(path) for path in models]

    def pair(pcm):
        try:
            return [encode(extractor, pcm) for extractor in extractors]
        except ValueError:
            return None

    references = [pair(pcm) for pcm in read_clips(source, header["lengths"])]
    queries = []
    with open(track, "rb") as handle:
        for start, end in header["spans"]:
            size = (end - start) * 32
            handle.seek(start * 32)
            pcm = handle.read(size)
            queries.append(pair(pcm) if len(pcm) == size else None)
    return [references, queries]


def main():
    if sys.argv[1] == "--pcm-batch":
        extractor = load_extractor(sys.argv[2])
        source = sys.stdin.buffer
        clips = read_clips(source, json.loads(source.readline()))
        print(json.dumps([optional_vector(extractor, clip) for clip in clips], allow_nan=False))
        return
    if sys.argv[1] == "--dual":
        result = dual_batch(sys.argv[2], sys.argv[3:5], sys.stdin.buffer)
        print(json.dumps(result, allow_nan=False))
        return
    extractor = load_extractor(sys.argv[1])
    if len(sys.argv) == 2:
        result = optional_vector(extractor, sys.stdin.buffer.read())
    else:
        # Held-out evaluation shares the model and the aligned track across all cues.
        result = []
        with open(sys.argv[2], "rb") as handle:
            for start, end in json.load(sys.stdin):
                size = (end - start) * 32
                handle.seek(start * 32)
                pcm = handle.read(size)
                if len(pcm) != size:
                    raise ValueError("Truncated aligned track")
                result.append(optional_vector(extractor, pcm))
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
