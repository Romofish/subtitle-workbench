import json
from math import sqrt
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from app import studio_voice_engine as engine


X, Y, Z = [1, 0, 0], [0, 1, 0], [0, 0, 1]
REFS = [
    {"id": "a", "performer": "Lena", "pcm": b"clip-A"},
    {"id": "b", "performer": "Miu", "pcm": b"clip-B"},
]


def test_comparison_uses_one_batch_and_keeps_order_and_privacy(tmp_path, monkeypatch):
    runtime = engine.studio_audio
    monkeypatch.setattr(runtime, "SHERPA", tmp_path)
    monkeypatch.setattr(runtime, "PYTHON", tmp_path / "python.exe")
    monkeypatch.setattr(runtime, "EMBEDDING", tmp_path / "first.onnx")
    for file in (runtime.PYTHON, runtime.EMBEDDING, tmp_path / "nemo_en_titanet_small.onnx"):
        file.touch()
    monkeypatch.setattr(engine.studio_voices, "aligned_pcm", lambda _: tmp_path / "mock.pcm")
    calls = []

    def run(cmd, *, input, **kwargs):
        calls.append(cmd)
        assert "--dual" in cmd and "Lena" not in str(cmd)
        header, data = input.split(b"\n", 1)
        assert json.loads(header) == {"lengths": [6, 6], "spans": [[0, 3200], [4000, 6100]]}
        assert data == b"clip-Aclip-B"
        return SimpleNamespace(stdout=json.dumps([[[X, X], [Y, Y]], [[Y, Y], None]]))

    monkeypatch.setattr(engine.subprocess, "run", run)
    result = engine.compare({}, [(0, 3200), (3600, 3900), (4000, 6100)], REFS)
    assert len(calls) == 1
    assert [r["candidate"] for r in result] == ["Miu", None, None]
    assert [r["sample_id"] for r in result] == ["b", None, None]
    assert [s["model"] for s in result[0]["scores"]] == ["ERes2Net", "TitaNet-small"]
    assert all(s["score"] == s["margin"] == 1 for s in result[0]["scores"])
    assert result[1]["reason"] != result[2]["reason"]
    assert all(set(r) == {"candidate", "sample_id", "reason", "scores"} for r in result)
    assert "clip-" not in json.dumps(result)


def test_unknown_disagreement_and_close_calls_abstain(monkeypatch):
    def near(value):
        return [value, 0, sqrt(1 - value**2)]

    almost_tied = [.72, .69, sqrt(1 - .72**2 - .69**2)]
    pairs = [[X, Y], [X, near(.59999)], [near(.49999), X], [X, almost_tied], [almost_tied, X],
             [Z, Z], [near(.5), near(.6)]]
    monkeypatch.setattr(engine, "_encode_batch", lambda *_: ([[X, X], [Y, Y]], pairs))
    decisions = engine.compare({}, [(0, 3000)] * len(pairs), REFS)
    assert all(not r["candidate"] and not r["sample_id"] and r["reason"] for r in decisions[:-1])
    assert [s["name"] for s in decisions[0]["scores"]] == ["Lena", "Miu"]
    assert decisions[-1]["candidate"] == "Lena"


def test_center_is_normalized_and_audition_uses_nearest_reference(monkeypatch):
    refs = REFS + [dict(id="c", performer=" lena ", pcm=b"clip-C")]
    pairs = [[X, X], [Y, Y], [Z, Z]]
    monkeypatch.setattr(engine, "_encode_batch", lambda *_: (pairs, [[Z, Z]]))
    result, = engine.compare({}, [(0, 3000)], refs)
    assert result["candidate"] == "Lena" and result["sample_id"] == "c"
    assert result["scores"][0]["score"] == pytest.approx(1 / sqrt(2), abs=.0001)


def test_invalid_same_media_or_single_person_pool_never_prompts(monkeypatch):
    monkeypatch.setattr(engine, "_encode_batch", lambda *_: pytest.fail("unexpected encoding"))
    refs = [REFS[0], REFS[0] | {"performer": " lena "}, REFS[1] | {"media_sha": "same"},
            REFS[1] | {"performer": "speaker_01"}, REFS[1] | {"performer": "画外音"}]
    assert engine.compare({}, [], REFS) == []
    result, = engine.compare({"sha256": "same"}, [(0, 3000)], refs)
    assert not result["candidate"] and not result["scores"]
    monkeypatch.setattr(engine, "_encode_batch", lambda *_: ([[X, X], None], [[X, X]]))
    assert engine.compare({}, [(0, 3000)], REFS) == [result]


def test_missing_model_reports_local_setup_error_and_bad_scores_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.studio_audio, "PYTHON", tmp_path / "python.exe")
    monkeypatch.setattr(engine.studio_audio, "EMBEDDING", tmp_path / "first.onnx")
    monkeypatch.setattr(engine.studio_audio, "SHERPA", tmp_path)
    engine.studio_audio.PYTHON.touch()
    engine.studio_audio.EMBEDDING.touch()
    with pytest.raises(HTTPException) as missing:
        engine.compare({}, [(0, 3000)], REFS)
    assert missing.value.status_code == 503 and "TitaNet-small" in missing.value.detail
    monkeypatch.setattr(engine, "_encode_batch", lambda *_: ([[X, X], [Y, Y]], [[[float("nan"), 0, 0], X]]))
    with pytest.raises(HTTPException) as malformed:
        engine.compare({}, [(0, 3000)], REFS)
    assert malformed.value.status_code == 503
