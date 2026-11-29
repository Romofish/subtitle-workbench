"""Encode one local 16 kHz mono signed-16 PCM clip from stdin for Studio."""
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


def main():
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=sys.argv[1], num_threads=2)
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
    if len(sys.argv) == 2:
        try:
            result = encode(extractor, sys.stdin.buffer.read())
        except ValueError:
            result = None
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
                try:
                    result.append(encode(extractor, pcm))
                except ValueError:
                    result.append(None)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
