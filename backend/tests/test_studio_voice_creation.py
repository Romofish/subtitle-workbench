from contextlib import closing
import io
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import studio_voice_creation as vc


BASE = "/api/studio/voice-creation"
AUTH = {"authorized": "true", "steps": "20"}
needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="FFmpeg / FFprobe required for local decoding")


def recording(seconds=2):
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(random.Random(1).randbytes(round(32000 * seconds)))
    return ("input.wav", data.getvalue(), "audio/wav")


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path / "isolated"))
    monkeypatch.setattr(vc, "RUNTIME", tmp_path)
    monkeypatch.setattr(vc, "PYTHON", Path(sys.executable))
    monkeypatch.setattr(vc, "CLI", tmp_path / "local-test.py")
    monkeypatch.setattr(vc, "_gpu", lambda: ("GPU", 4000, 12000))
    (tmp_path / "ready.json").write_text(json.dumps({"model": "Seed-VC-test"}), encoding="utf-8")
    # A local stand-in verifies the actual CLI interface without generating speech.
    vc.CLI.write_text("""
import os, sys, wave
from pathlib import Path

assert os.environ['HF_HUB_OFFLINE'] == os.environ['TRANSFORMERS_OFFLINE'] == '1'
assert sys.argv[1::2] == ['--source', '--reference', '--output', '--steps']
src, ref, out = map(Path, sys.argv[2:7:2])
assert src.parent == ref.parent == out.parent
assert [src.name, ref.name, out.name] == ['source.wav', 'reference.wav', 'output.wav']
assert sys.argv[8] == '20'
for p in (src, ref):
    with wave.open(str(p), 'rb') as w:
        assert w.getparams()[:3] == (1, 2, 22050)
out.write_bytes(src.read_bytes())
Path(__file__).with_suffix('.tmp').write_text(str(src.parent), encoding='utf-8')
""", encoding="utf-8")
    app = FastAPI()
    app.include_router(vc.router)
    return TestClient(app)


def test_status_model_and_gpu_not_ready(api, tmp_path, monkeypatch):
    monkeypatch.setattr(vc.shutil, "which", lambda name: name)
    response = api.get(BASE + "/status")
    assert response.json() == dict(ready=True, model="Seed-VC-test", gpu="GPU", free_mb=4000,
                                   total_mb=12000, busy=False, reason="")
    assert response.headers["cache-control"] == "no-store"
    for free in (None, 3999):
        monkeypatch.setattr(vc, "_gpu", lambda: ("GPU", free, 12000))
        state = api.get(BASE + "/status").json()
        assert not state["ready"] and "显存" in state["reason"]
        result = api.post(BASE + "/convert", data=AUTH, files={"source": recording(), "reference": recording()})
        assert result.status_code == 503 and not vc._lock.locked()
    (tmp_path / "ready.json").write_text("{}", encoding="utf-8")
    assert "部署" in api.get(BASE + "/status").json()["reason"]
    (tmp_path / "ready.json").unlink()
    assert not api.get(BASE + "/status").json()["ready"]


@pytest.mark.parametrize("fields,source,ref,code", [
    ({"authorized": "false"}, "a.wav", True, 422),
    ({"authorized": ""}, "a.wav", True, 422),
    ({"steps": "21"}, "a.wav", True, 422),
    ({"sample_id": "sample"}, "a.wav", True, 422),
    ({"sample_id": "../not-a-sample"}, "a.wav", False, 422),
    ({"sample_id": "a' OR 1=1"}, "a.wav", False, 422),
    ({"output": "outside.wav"}, "a.wav", True, 422),
    ({}, "a.wav", False, 422),
    ({}, "a.mp4", True, 415),
    ({}, "a.m3u8", True, 415),
])
def test_rejects_unauthorized_ambiguous_and_untrusted_data(api, monkeypatch, fields, source, ref, code):
    monkeypatch.setattr(vc, "_convert", lambda *_: pytest.fail("unvalidated request"))
    files = {"source": (source, b"bytes")}
    if ref:
        files["reference"] = recording()
    assert api.post(BASE + "/convert", data=AUTH | fields, files=files).status_code == code


def test_size_repeated_parts_and_concurrent_call(api, monkeypatch):
    monkeypatch.setattr(vc, "FILE_LIMIT", 128)
    source = ("source.wav", b"1" * 128)
    assert api.post(BASE + "/convert", data=AUTH, files={
        "source": source, "reference": ("clip.wav", b"1" * 129),
    }).status_code == 413
    assert api.post(BASE + "/convert", data=AUTH, files={
        "source": ("large.wav", b"1" * 70000), "reference": source,
    }).status_code == 413
    duplicate = [("source", source), ("source", source)]
    assert api.post(BASE + "/convert", data=AUTH, files=duplicate).status_code == 422
    with vc._lock:
        assert api.get(BASE + "/status").json()["busy"]
        busy = api.post(BASE + "/convert", data=AUTH, files={"source": source, "reference": source})
        assert busy.status_code == 409


@needs_ffmpeg
@pytest.mark.parametrize("stored", [True, False])
def test_converts_with_local_reference_or_upload_and_cleans_workdir(api, stored):
    _, raw, _ = recording(1)
    files = {"source": ("../../outside.wav", raw, "audio/wav")}
    fields = AUTH.copy()
    if stored:
        fields["sample_id"] = "known"
        pcm = random.Random(2).randbytes(64000)
        with closing(vc.studio_voices.library()) as con, con:
            con.execute("""INSERT INTO studio_voice_samples
                (id,performer,cue_speaker,project_id,source_name,media_sha,track,start_ms,end_ms,
                 model,vector,pcm,created) VALUES ('known','demo','demo','a','x','sha',1,0,2000,
                 'test','[]',?,'today')""", (pcm,))
    else:
        files["reference"] = recording()
    response = api.post(BASE + "/convert", data=fields, files=files)
    assert response.status_code == 200, response.text[:128]
    assert response.headers["content-type"] == "audio/wav"
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    with wave.open(io.BytesIO(response.content)) as wav:
        assert wav.getparams()[:4] == (1, 2, 22050, 22050)
    assert not Path(vc.CLI.with_suffix(".tmp").read_text(encoding="utf-8")).exists()
    assert not vc._lock.locked()
    if stored:
        with closing(vc.studio_voices.library()) as con:
            assert con.execute("SELECT pcm FROM studio_voice_samples").fetchone()[0] == pcm


@needs_ffmpeg
def test_duration_rejection_and_unknown_sample(api):
    for source, ref in [(recording(.9), recording()), (recording(), recording(1.9)),
                        (recording(30.1), recording()), (recording(), recording(30.1)),
                        (("a.wav", b"invalid"), recording())]:
        result = api.post(BASE + "/convert", data=AUTH, files={"source": source, "reference": ref})
        assert result.status_code == 422 and not vc._lock.locked()
    missing = api.post(BASE + "/convert", data=AUTH | {"sample_id": "gone"}, files={"source": recording()})
    assert missing.status_code == 404


@needs_ffmpeg
@pytest.mark.parametrize("scenario,code", [("timeout", 504), ("bad_wav", 500), ("failure", 503)])
def test_failed_inference_cleans_and_releases_lock(api, monkeypatch, scenario, code):
    orig_run = subprocess.run
    paths = []

    def run(command, **kwargs):
        if command[0] != str(vc.PYTHON):
            return orig_run(command, **kwargs)
        output = Path(command[command.index("--output") + 1])
        paths.append(output.parent)
        output.write_bytes(b"invalid")
        assert kwargs["timeout"] == 240
        if scenario == "timeout":
            raise subprocess.TimeoutExpired(command, 240)
        if scenario == "failure":
            raise subprocess.CalledProcessError(1, command, stderr=b"sensitive")

    monkeypatch.setattr(vc.subprocess, "run", run)
    result = api.post(BASE + "/convert", data=AUTH, files={"source": recording(), "reference": recording()})
    assert result.status_code == code and "sensitive" not in result.text
    assert paths and not paths[0].exists() and not vc._lock.locked()
