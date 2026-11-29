"""Install pinned Thai recognition models for thai_audio_windows.py."""

import argparse
import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path


REVISION = "787f2fc8dc9b1842f0e1d13f4d8ba38c8a220733"
TYPHOON_FILES = {
    "encoder.int8.onnx": "98fc2356b7c8b472c93d0e24cd2ed38c1170e26d64abbfb469f0fedc23079bd7",
    "decoder.int8.onnx": "b32cc819a1c888a228c3f26164e094483fc2c3f1db35c67b3469cf5eb72cc397",
    "joiner.int8.onnx": "4ad2b398fb5f2a0bbf33e2e93b1b0248bc87cae18f551972fe94dbe4e549e885",
    "tokens.txt": "233bcf07eb4127b89138f779d532459fdeb9896b81376083e1670dc9f1e61357",
}
MODELS = {
    "typhoon": ("juti-ai/typhoon-asr-realtime-onnx", REVISION, "typhoon-asr-th-int8", TYPHOON_FILES),
    "thonburian": (
        "Freitag621/thonburian-whisper-large-v3-ggml", "fec3efe23a1aa5344f652ba72a358820b63d879e",
        "thonburian-th-large-v3",
        {"thonburian-large-v3-q5_0.bin": "8c79d51a0d6263c8a297e45ab88f6086dcca24850c7b2d81f3cda5f97fd07aab"},
    ),
}
MODEL_ROOT = Path(__file__).resolve().parents[1] / ".workbench-data/models"
QWEN06_RELEASE = "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"
QWEN06_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{QWEN06_RELEASE}.tar.bz2"
QWEN06_FILES = {
    "conv_frontend.onnx": "d22dc4423e0940e49884e903d2ea2f7e5567c14fc1aed97e4e26d6b8f208ef9e",
    "decoder.int8.onnx": "4f6885be5959ae26af3089d38ee7972c5fafbeeb1cf8d5e76eab6d8b61ca5771",
    "encoder.int8.onnx": "60748d3e6744a57c9c91e1b17424a6c2990567e8adceb0783940c03ed98fa9d9",
    "tokenizer/merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "tokenizer/tokenizer_config.json": "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c",
    "tokenizer/vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
}


def checksum(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def install(destination, local_source, repo, revision, files):
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        for name, expected in files.items():
            target = destination / name
            if target.exists():
                if checksum(target) != expected:
                    raise ValueError(f"Unexpected contents in {target}. Choose a new --dest.")
                continue
            partial = Path(temp) / name
            partial.parent.mkdir(parents=True, exist_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            if local_source:
                shutil.copyfile(local_source / name, partial)
            else:
                url = f"https://huggingface.co/{repo}/resolve/{revision}/{name}"
                with urllib.request.urlopen(url, timeout=120) as source:
                    with partial.open("wb") as output:
                        shutil.copyfileobj(source, output)
            if checksum(partial) != expected:
                raise ValueError(f"SHA-256 mismatch for {name}")
            partial.replace(target)
    print(f"Verified {len(files)} files in {destination.resolve()}")


def restore_qwen06(destination, local_source=None):
    if local_source or all((destination / name).is_file() for name in QWEN06_FILES):
        install(destination, local_source or destination, "", "", QWEN06_FILES)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        stage = Path(work)
        with urllib.request.urlopen(QWEN06_URL, timeout=120) as response, tarfile.open(fileobj=response, mode="r|bz2") as archive:
            for member in archive:
                prefix = QWEN06_RELEASE + "/"
                name = member.name.removeprefix("./")
                if not name.startswith(prefix) or name[len(prefix):] not in QWEN06_FILES or not member.isfile():
                    continue
                target = stage / name[len(prefix):]
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out)
        install(destination, stage, "", "", QWEN06_FILES)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=[*MODELS, "qwen06-legacy"], default="typhoon")
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--from-dir", type=Path, help="Install from an existing copy without a download")
    args = parser.parse_args()
    if args.model == "qwen06-legacy":
        root = Path(__file__).resolve().parents[1]
        restore_qwen06(args.dest or root/"output/speaker-diarization/qwen3-asr-0.6b-int8", args.from_dir)
    else:
        repo, revision, folder, files = MODELS[args.model]
        install(args.dest or MODEL_ROOT / folder, args.from_dir, repo, revision, files)
