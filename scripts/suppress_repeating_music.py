"""Reduce repetitive accompaniment in a source-timed WAV excerpt for local ASR.

Requires NumPy and SciPy. Input may be a whole recording or a source-timed
excerpt. Output is mono PCM16 at 16 kHz with a .wav.json timing sidecar.
"""

import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, istft, resample_poly, sosfilt, stft


RATE = 16000
HOP = 160
FRAME = 640
NEIGHBORS = 19
EXCLUDE_SECONDS = 1.25


def read_context(path, start, end, offset, context):
    # Memory-map long recordings. Packed 24-bit WAV needs SciPy's regular reader.
    try:
        rate, source = wavfile.read(path, mmap=True)
    except ValueError as error:
        if 'mmap' not in str(error).lower():
            raise
        rate, source = wavfile.read(path)
    start, end = start - offset, end - offset
    if not 0 <= start < end <= len(source) / rate + 0.5 / rate:
        raise ValueError('The requested interval extends outside the source WAV.')
    divisor = math.gcd(rate, RATE)
    down, up = rate // divisor, RATE // divisor
    # Start the resampler on its native grid, even when reading only an excerpt.
    first = max(0, math.floor((start - context) * rate / down) * down)
    last = min(len(source), math.ceil((end + context) * rate))
    audio = np.asarray(source[first:last], dtype=np.float32)
    if source.dtype == np.uint8:
        audio = (audio - 128) / 128
    elif source.dtype.kind == 'i':
        audio /= 2 ** (source.dtype.itemsize * 8 - 1)
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    if not np.isfinite(audio).all():
        raise ValueError('Input WAV contains non-finite samples.')
    if up != down:
        audio = resample_poly(audio, up, down)
    lo = round(start * RATE) - first // down * up
    hi = round(end * RATE) - first // down * up
    if hi <= lo:
        raise ValueError('Interval must span at least one 16 kHz output sample.')
    return audio, lo, hi


def suppress(audio, lo, hi, context, strength):
    if len(audio) < FRAME:
        raise ValueError('Too little WAV audio for spectral analysis.')
    _, times, spectrum = stft(audio, fs=RATE, nperseg=FRAME, noverlap=FRAME-HOP)
    magnitude = np.abs(spectrum)
    features = np.log1p(magnitude * 100)
    features /= np.maximum(np.linalg.norm(features, axis=0, keepdims=True), 1e-8)
    # Include transform overlap outside each requested boundary, then crop on the
    # source sample grid after inverse STFT. This keeps timestamps independent of gain.
    selected = np.flatnonzero((times >= lo / RATE - 0.1) & (times <= hi / RATE + 0.1))
    output = spectrum[:, selected].copy()
    kept = 0
    for begin in range(0, len(selected), 128):
        block = selected[begin:begin+128]
        # All frames of a short working clip are available for matching. Bound
        # the comparison for longer clips so memory and work scale with duration.
        if hi - lo <= 10 * RATE:
            refs = np.arange(len(times))
        else:
            refs = np.flatnonzero((times >= times[block[0]] - context) &
                                  (times <= times[block[-1]] + context))
        similarity = features[:, block].T @ features[:, refs]
        near = np.abs(times[block, None] - times[refs]) < EXCLUDE_SECONDS
        similarity[near] = -np.inf
        for i, target in enumerate(block):
            count = min(NEIGHBORS, int(np.count_nonzero(~near[i])))
            if not count:
                kept += 1
                continue
            best = np.argpartition(similarity[i], -count)[-count:]
            background = np.median(magnitude[:, refs[best]], axis=1)
            # Repeated spectral energy is likely accompaniment. A nonzero floor
            # keeps weak speech detectable when background estimates are high.
            mask = np.clip(1 - (background / (magnitude[:, target] + 1e-8)) ** 1.4, .06, 1)
            output[:, begin+i] *= mask ** strength
    if kept == len(selected):
        raise ValueError('The WAV needs more nonadjacent audio for a background estimate.')
    _, recovered = istft(output, fs=RATE, nperseg=FRAME, noverlap=FRAME-HOP)
    left = lo - selected[0] * HOP
    clip = recovered[left:left+hi-lo]
    if len(clip) != hi - lo:
        raise ValueError('Inverse transform did not cover the full interval.')
    filtered = sosfilt(butter(3, [100, 6500], btype='bandpass', fs=RATE, output='sos'), clip)
    gain = min(.97 / max(float(np.max(np.abs(filtered))), 1e-5), 10)
    return np.rint(np.clip(filtered * gain, -.999, .999) * 32767).astype('<i2'), kept


def write_result(output, sidecar, clip, timing, overwrite):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as staging:
        wav = Path(staging) / 'result.wav'
        metadata = Path(staging) / 'timing.json'
        wavfile.write(wav, RATE, clip)
        metadata.write_text(json.dumps(timing, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        reserved = []
        try:
            if not overwrite:
                # Exclusive reservation also protects simultaneous CLI invocations.
                for destination in (output, sidecar):
                    destination.touch(exist_ok=False)
                    reserved.append(destination)
            wav.replace(output)
            metadata.replace(sidecar)
        except OSError:
            for destination in reserved:
                destination.unlink(missing_ok=True)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='Local source WAV')
    parser.add_argument('output', type=Path, help='Filtered working WAV')
    parser.add_argument('--start', type=float, required=True, help='Start on the original video, seconds')
    parser.add_argument('--end', type=float, required=True, help='End on the original video, seconds')
    parser.add_argument('--source-offset', type=float, default=0,
                        help='Original-video time at sample zero of the input WAV, seconds')
    parser.add_argument('--context', type=float, default=14, help='Extra source seconds on either side')
    parser.add_argument('--strength', choices=('mild', 'strong'), default='mild')
    parser.add_argument('--overwrite', action='store_true', help='Replace an existing output WAV and timing sidecar')
    args = parser.parse_args()
    if not all(math.isfinite(x) for x in (args.start, args.end, args.source_offset, args.context)):
        parser.error('Timestamps and context must be finite.')
    if args.context <= 0 or args.source_offset < 0 or args.output.suffix.lower() != '.wav':
        parser.error('Specify positive context, a nonnegative source offset and a .wav output.')
    if args.input.resolve() == args.output.resolve():
        parser.error('Output must have its own path.')
    sidecar = args.output.with_suffix('.wav.json')
    if not args.overwrite and (args.output.exists() or sidecar.exists()):
        parser.error('Output WAV or timing sidecar already exists. Choose a new filename or pass --overwrite.')
    try:
        audio, lo, hi = read_context(args.input, args.start, args.end, args.source_offset, args.context)
        clip, unfiltered = suppress(audio, lo, hi, args.context, {'mild': .8, 'strong': 2}[args.strength])
    except (OSError, ValueError) as error:
        parser.error(str(error))
    output_offset = args.source_offset + round((args.start - args.source_offset) * RATE) / RATE
    timing = dict(source=str(args.input.resolve()), input_offset_s=args.source_offset,
                  source_start_s=round(output_offset, 9), source_end_s=round(output_offset+len(clip)/RATE, 9),
                  samples=len(clip), sample_rate=RATE, context_s=args.context, strength=args.strength,
                  frames_without_nonadjacent_reference=unfiltered)
    try:
        write_result(args.output, sidecar, clip, timing, args.overwrite)
    except OSError as error:
        parser.error(str(error))
    print(f'{args.output} ({len(clip)} samples at {RATE} Hz), timing in {sidecar}')


if __name__ == '__main__':
    main()
