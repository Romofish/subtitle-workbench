"""Install verified Windows GPU binaries and open weights for the local audio studio."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1] / ".runtime" / "studio-audio"
CLI = "nemo-speech-0.3.0-windows-x86_64-vulkan"
WHISPER = "typhoon-whisper-large-v3-ct2"
WHISPER_URL = "https://huggingface.co/chadpisit/typhoon-whisper-large-v3-ct2/resolve/2cc9efdb2364d38842689a9283b51c2385f6ad37/"
WHISPER_FILES = {
    "config.json": "f62e5f82f7f90c4040d559b44aa5733711531c14953cc47a50148d5e185a5b82",
    "preprocessor_config.json": "654cf18d3e163b948ceaf9766da56ce0b52de265d58673cf61c9376f126bd499",
    "tokenizer.json": "5c1bf30c9e716e1477bedef846b01be0013daecb89e9e3ef7ab89b23c178df1b",
    "vocabulary.json": "697ee5a65726e46b4d294d1a243d98e1878f5d81caba17891b1c5ebab7a912a9",
    "model.bin": "b3b0e163740de02569a4d39f0a5c804e9e42f403552ba37c1a073e8890f9d75a",
}
QWEN17_URL = "https://huggingface.co/thieunv-asilla/sherpa-onnx-qwen3-asr-1.7B-int8/resolve/69eb686fd94a4a865bb5340a3d6ac0d7f1fec0d5/"
QWEN17_FILES = {
    "conv_frontend.onnx": "3cb27a9fe94d95c938e476f2012b21aba2ec0bfceef33b0e58acd208946bafdd",
    "encoder.int8.onnx": "a5deedae034ece715de8ed204378d8c77f889af3a60c2566581135e84cced7cd",
    "decoder.int8.onnx": "c43c853fa6e97d08365cb8a5502b360b595cd43c00dc60e4d8ca7cc18cad460b",
    "tokenizer/merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "tokenizer/tokenizer_config.json": "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c",
    "tokenizer/vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
}

FILES = (
    (CLI + ".zip", "https://github.com/NVIDIA/NeMo-Speech.cpp/releases/download/v0.3.0/" + CLI + ".zip",
     "72b3b8b41bfe2be0320eff4e9d310594e4f99deefcde4a157799a039656963ce"),
    ("Nemotron-3-Diarization.q8_0.gguf", "https://huggingface.co/nvidia/Nemotron-3-Diarization/resolve/52a432672732425e4c19765b9fec9b5810e6f4ba/Nemotron-3-Diarization.q8_0.gguf",
     "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1"),
    ("mossformer2_ss_16k.onnx", "https://huggingface.co/iazShadow/mossformer2-ss-16k-onnx/resolve/291614c7539242b840e9662f18f8b2d551255461/mossformer2_ss_16k.onnx",
     "4eee2e8b4bbff1f2af598755a9743b177f5852743abf3b7c0e807948df59e7ff"),
)


def verify(path, expected):
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
            raise ValueError(f"SHA-256 mismatch: {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-models", action="store_true", help="Install the 1.7B ASR comparison model")
    parser.add_argument("--setup-python", action="store_true", help="Create the isolated Windows Python 3.11 inference environment")
    args = parser.parse_args()
    if args.setup_python:
        if sys.version_info[:2] != (3, 11) or os.name != "nt":
            parser.error("Use Windows Python 3.11 for --setup-python")
        env = ROOT.parent / "studio-python"
        python = env / "Scripts/python.exe"
        if not python.is_file():
            subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
        # faster-whisper declares the CPU ONNX package. Its API is also supplied by the GPU build.
        pip = [str(python), "-m", "pip", "install"]
        subprocess.run([*pip, "numpy==2.4.6", "sherpa-onnx==2.0.3", "onnxruntime-gpu==1.22.0",
                        "ctranslate2==4.9.1", "huggingface-hub==2.5.0", "tokenizers==0.23.3",
                        "av==18.1.1", "tqdm==4.70.1"], check=True)
        subprocess.run([*pip, "--no-deps", "faster-whisper==1.2.1"], check=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as staging:
        models = [(f"{WHISPER}/{name}", WHISPER_URL + name, digest) for name, digest in WHISPER_FILES.items()]
        if args.review_models:
            models.extend((f"qwen3-asr-1.7b-int8/{name}", QWEN17_URL + name, digest) for name, digest in QWEN17_FILES.items())
        for name, url, expected in (*FILES, *models):
            target = ROOT / name
            if not target.exists():
                print(f"Downloading {name}", flush=True)
                partial = Path(staging) / target.name
                target.parent.mkdir(parents=True, exist_ok=True)
                if os.name == "nt":
                    subprocess.run(["curl.exe", "--fail", "--location", "--retry", "3",
                                    "--silent", "--show-error", "--output", str(partial), url], check=True)
                else:
                    with urllib.request.urlopen(url, timeout=120) as source, partial.open("xb") as dest:
                        shutil.copyfileobj(source, dest, 1024 * 1024)
                verify(partial, expected)
                partial.replace(target)
            else:
                verify(target, expected)
            component = "nemo"
            if name.endswith(".zip") and not (ROOT / component).exists():
                folder = Path(staging) / component
                with zipfile.ZipFile(target) as archive:
                    archive.extractall(folder)
                binary = "nemo-speech.exe"
                if len(list(folder.rglob(binary))) != 1:
                    raise ValueError(f"Unexpected {component} runtime archive layout")
                folder.rename(ROOT / component)
            print(f"Verified {name}", flush=True)


if __name__ == "__main__":
    main()
