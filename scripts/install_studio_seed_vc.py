"""Fetch only pinned, digest-checked weights for local Seed-VC speech conversion."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / ".runtime/seed-vc"
ENV = ROOT / ".runtime/seed-vc-python"
PYTHON = ENV / "Scripts/python.exe"
COMMIT = "51383efd921027683c89e5348211d93ff12ac2a8"
WEIGHTS = ENGINE / "local_models"
FILES = (
    ("funasr/campplus", "e4b6ede7ce16997aff4ae69fbca1f0175e2afede",
     "campplus_cn_common.bin", 28036335, "3388cf5fd3493c9ac9c69851d8e7a8badcfb4f3dc631020c4961371646d5ada8"),
    ("Plachta/Seed-VC", "257283f9f41585055e8f858fba4fd044e5caed6e",
     "DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth", 440312082, "8ec8841b20bb46df9f7e8e570a6946a4b87b940133c7f0e778487ff33841f720"),
    ("Plachta/Seed-VC", "257283f9f41585055e8f858fba4fd044e5caed6e",
     "config_dit_mel_seed_uvit_whisper_small_wavenet.yml", 2289, "fddb287b1ac6039bbfe71448a64c79a837a1ecd8"),
    ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d",
     "config.json", 1967, "113bb3efe3a7396f2ea629eef12637bd8085238d"),
    ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d",
     "model.safetensors", 966995080, "1d7734884874f1a1513ed9aa760a4f8e97aaa02fd6d93a3a85d27b2ae9ca596b"),
    ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d",
     "preprocessor_config.json", 184990, "c2048dfa9fd94a052e62e908d2c4dfb18534b4d2"),
    ("nvidia/bigvgan_v2_22khz_80band_256x", "633ff708ed5b74903e86ff1298cf4a98e921c513",
     "bigvgan_generator.pt", 449228171, "e95ba25972d3de0628d99cd156e9315a9c018899bf739988959ebe3544080ced"),
    ("nvidia/bigvgan_v2_22khz_80band_256x", "633ff708ed5b74903e86ff1298cf4a98e921c513",
     "config.json", 1405, "635bd8975629bd6d4b51c409986944a281cfe7be"),
)


def verified(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        if len(digest) == 40:
            # Hugging Face reports Git object IDs for the small text configs.
            return hashlib.sha1(f"blob {size}\0".encode() + stream.read()).hexdigest() == digest
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(entry):
    repo, revision, filename, size, digest = entry
    target = WEIGHTS / repo / filename
    if verified(target, size, digest):
        print("Verified", filename, flush=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(target.suffix + ".part")
    if pending.exists() and pending.stat().st_size >= size:
        pending.unlink()
    url = f"https://huggingface.co/{repo}/resolve/{revision}/{filename}"
    print("Fetching", filename, flush=True)
    result = subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                             "--retry", "3", "--connect-timeout", "20", "--max-time", "1000",
                             "--continue-at", "-", "--output", str(pending), url])
    if result.returncode or not verified(pending, size, digest):
        raise RuntimeError(f"Incomplete download or hash mismatch for {filename}")
    pending.replace(target)
    print("Verified", filename, flush=True)


def prepare_regulator():
    """Keep optional DAC training dependencies outside the speech inference path."""
    regulator = ENGINE / "modules/length_regulator.py"
    code = regulator.read_text(encoding="utf-8")
    statement = "from dac.nn.quantize import VectorQuantize"
    if "\n" + statement + "\n" in code:
        target = "            if vector_quantize:\n"
        if code.count(target) != 1:
            raise RuntimeError("Unexpected Seed-VC length regulator")
        code = code.replace("\n" + statement + "\n", "\n")
        regulator.write_text(code.replace(target, target + "                " + statement + "\n"), encoding="utf-8")


def setup_python():
    """Reuse the installed CUDA stack without changing the separator environment."""
    tools = os.environ.get("WORKBENCH_TOOLS_DIR") or Path(os.environ["LOCALAPPDATA"]) / "Programs/SubtitleWorkbench"
    shared = Path(tools).resolve() / "vocal-separator/venv"
    packages = shared / "Lib/site-packages"
    if not (packages / "torch/__init__.py").is_file():
        raise RuntimeError("Install the Windows vocal separator with CUDA before Seed-VC")
    if not PYTHON.is_file():
        subprocess.run([str(shared / "Scripts/python.exe"), "-m", "venv", str(ENV)], check=True)
    subprocess.run([str(PYTHON), "-c", "import sys; assert sys.version_info[:2] == (3, 11)"], check=True)
    (ENV / "Lib/site-packages/shared_cuda.pth").write_text(str(packages) + "\n", encoding="utf-8")
    subprocess.run([str(PYTHON), "-m", "pip", "install", "--only-binary=:all:",
                    "munch==4.0.0", "transformers==4.46.3", "huggingface-hub==0.36.0",
                    "accelerate==1.5.2", "safetensors==0.6.2", "matplotlib==3.10.6"], check=True)
    subprocess.run([str(PYTHON), "-B", "-c",
                    "import torch, torchaudio, transformers; assert torch.cuda.is_available()"], check=True)


def smoke_test(source, reference):
    """Only mark the runtime ready after the offline worker returns real PCM."""
    with tempfile.TemporaryDirectory(dir=ENV) as directory:
        output = Path(directory) / "test.wav"
        subprocess.run([str(PYTHON), "-X", "utf8", str(ROOT / "scripts/studio_seed_vc.py"),
                        "--source", str(source.resolve()), "--reference", str(reference.resolve()),
                        "--output", str(output), "--steps", "10"], check=True, timeout=240)
        with wave.open(str(output), "rb") as audio:
            frames = audio.getnframes()
            pcm = audio.readframes(frames)
            if audio.getparams()[:3] != (1, 2, 22050) or len(pcm) != frames * 2 or not any(pcm):
                raise RuntimeError("Invalid offline smoke test output")
        marker = Path(directory) / "ready.json"
        marker.write_text(json.dumps({"model": "Seed-VC v1 · 98M · FP16", "revision": COMMIT,
                                      "tested_seconds": round(frames / 22050, 3)}), encoding="utf-8")
        marker.replace(ENGINE / "ready.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Only check local files")
    parser.add_argument("--setup-python", action="store_true", help="Prepare the Windows inference environment")
    parser.add_argument("--smoke", nargs=2, type=Path, metavar=("SOURCE", "REFERENCE"),
                        help="Test with two authorized spoken WAVs (mono, 22050 Hz) and enable Studio")
    args = parser.parse_args()
    if args.verify and (args.setup_python or args.smoke):
        parser.error("--verify is read-only")
    if args.setup_python:
        setup_python()
    if not ENGINE.exists() and not args.verify:
        subprocess.run(["git", "clone", "--no-checkout", "https://github.com/Plachtaa/seed-vc.git",
                        str(ENGINE)], check=True)
        subprocess.run(["git", "-C", str(ENGINE), "checkout", "--detach", COMMIT], check=True)
    head = subprocess.check_output(["git", "-C", str(ENGINE), "rev-parse", "HEAD"], text=True).strip()
    if head != COMMIT:
        raise RuntimeError("Seed-VC checkout differs from the supported revision")
    if not args.verify:
        prepare_regulator()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, FILES))
    for repo, _, filename, size, digest in FILES:
        if not verified(WEIGHTS / repo / filename, size, digest):
            raise RuntimeError(f"Check local file {filename}")
    print("All Seed-VC speech weights verified.")
    if args.smoke:
        smoke_test(*args.smoke)


if __name__ == "__main__":
    main()
