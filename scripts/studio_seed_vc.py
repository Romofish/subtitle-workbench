"""Studio's offline, one-shot speech conversion worker. No server or model downloads."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from install_studio_seed_vc import ENGINE, WEIGHTS, FILES


def convert(source, reference, output, steps):
    started = time.monotonic()
    # The pinned upstream module sets a relative Hugging Face cache on import.
    # Keep it inside the private runtime regardless of the launch directory.
    os.chdir(ENGINE)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      MPLBACKEND="Agg", NUMBA_CACHE_DIR=str(ENGINE / "numba"),
                      MPLCONFIGDIR=str(ENGINE / "matplotlib"), TORCH_FORCE_WEIGHTS_ONLY_LOAD="1")
    sys.path.insert(0, str(ENGINE))
    import torch
    import soundfile as sf
    import yaml
    if not torch.cuda.is_available() or torch.cuda.mem_get_info()[0] < 4000 * 1024**2:
        raise RuntimeError("Seed-VC needs a CUDA device with at least 4000 MiB free")
    import inference
    import numpy as np

    for path, minimum in [(source, 1), (reference, 2)]:
        audio = sf.info(path)
        if audio.samplerate != 22050 or audio.channels != 1 or not minimum <= audio.duration <= 30:
            raise ValueError("Expected a short mono 22050 Hz spoken recording")
    locations = {name: WEIGHTS / repo / name for repo, _, name, _, _ in FILES}
    for repo, _, name, size, _ in FILES:
        if (WEIGHTS / repo / name).stat().st_size != size:
            raise RuntimeError(f"Missing or incomplete local model {name}")
    model = locations["DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth"]
    config = yaml.safe_load(locations["config_dit_mel_seed_uvit_whisper_small_wavenet.yml"].read_text(encoding="utf-8"))
    params = config["model_params"]
    params["speech_tokenizer"]["name"] = str(WEIGHTS / "openai/whisper-small")
    params["vocoder"]["name"] = str(WEIGHTS / "nvidia/bigvgan_v2_22khz_80band_256x")

    def local_asset(repo_id, model_filename, config_filename=None):
        if (repo_id, model_filename, config_filename) != ("funasr/campplus", "campplus_cn_common.bin", None):
            raise ValueError("Unexpected remote asset requested")
        return str(locations[model_filename])

    inference.load_custom_model_from_hf = local_asset
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    torch.cuda.reset_peak_memory_stats()
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        settings = Path(folder) / "speech.yml"
        settings.write_text(yaml.safe_dump(config), encoding="utf-8")
        args = argparse.Namespace(checkpoint=str(model), config=str(settings), source=str(source),
                                  target=str(reference), output=folder, diffusion_steps=steps,
                                  length_adjust=1.0, inference_cfg_rate=0.7, f0_condition=False,
                                  auto_f0_adjust=False, semi_tone_shift=0, fp16=True)
        inference.main(args)
        converted, = Path(folder).glob("*.wav")
        wave, rate = sf.read(converted, dtype="float32")
        if (rate != 22050 or wave.ndim != 1 or not np.isfinite(wave).all()
                or abs(len(wave) - sf.info(source).frames) > rate * .3 or np.max(np.abs(wave)) < .001):
            raise ValueError("Invalid conversion output")
        sf.write(output, wave, rate, subtype="PCM_16")
    print(json.dumps(dict(seconds=round(len(wave) / rate, 3), wall_s=round(time.monotonic() - started, 2),
                          peak_mib=round(torch.cuda.max_memory_allocated()/2**20),
                          reserved_mib=round(torch.cuda.max_memory_reserved()/2**20))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "reference", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--steps", type=int, choices=(10, 20, 30), default=10)
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix.lower() != ".wav":
        parser.error("Specify a new WAV file")
    convert(args.source.resolve(), args.reference.resolve(), args.output.resolve(), args.steps)
