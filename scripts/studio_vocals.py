"""Prepare a sample-aligned vocal reference with an installed local BS-RoFormer."""
import argparse
from pathlib import Path
import tempfile
import wave


MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    from audio_separator.separator import Separator
    with tempfile.TemporaryDirectory(dir=args.output.parent) as scratch:
        folder = Path(scratch)
        separator = Separator(model_file_dir=str(args.models), output_dir=str(folder), output_format="WAV",
                              output_single_stem="Vocals", use_autocast=True)
        separator.load_model(MODEL)
        with wave.open(str(args.source), "rb") as source, wave.open(str(args.output), "wb") as out:
            rate = source.getframerate()
            if (rate, source.getnchannels(), source.getsampwidth()) != (44100, 2, 2):
                raise ValueError("Expected 44.1 kHz stereo PCM16")
            out.setparams(source.getparams())
            duration = source.getnframes()
            for start in range(0, duration, rate * 120):
                end = min(duration, start + rate * 120)
                left, right = max(0, start-rate*2), min(duration, end+rate*2)
                source.setpos(left)
                piece = folder / "original.wav"
                with wave.open(str(piece), "wb") as clip:
                    clip.setparams(source.getparams())
                    clip.writeframes(source.readframes(right-left))
                files = separator.separate(str(piece))
                if len(files) != 1:
                    raise ValueError("Expected one vocal stem")
                # Some audio-separator backends return float WAV. SoundFile normalizes it to PCM16.
                import soundfile as sf
                with sf.SoundFile(folder / files[0]) as stem:
                    if stem.samplerate != rate or stem.channels != 2 or len(stem) < end-left:
                        raise ValueError("Separated track duration or format mismatch")
                    stem.seek(start-left)
                    out.writeframes(stem.read(end-start, dtype="int16").tobytes())
                (folder / files[0]).unlink()
                print(f"vocals {end}/{duration}", flush=True)


if __name__ == "__main__":
    main()
