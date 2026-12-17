import io
import json
from pathlib import Path
import sys
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import studio_voices as voices
from app.store import create_project, read_project

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import evaluate_voice_holdout as holdout


def project(pid, media_sha, **changes):
    cue = dict(segment_id="cue", revision=1, start_ms=0, end_ms=3000, speaker="Lumi",
               review_status="reviewed", overlap=False, unclear=False) | changes
    return create_project(dict(project_id=pid, name=pid, updated_at="now",
        media=dict(filename="节目.mp4", sha256=media_sha, selected_audio_track=1), segments=[cue]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(voices, "current_model", lambda: "model-v1")
    monkeypatch.setattr(voices, "sample_and_vector", lambda *args: (b"\x01\x00"*48000, [0.6,0.8]))
    app = FastAPI()
    app.include_router(voices.router)
    return TestClient(app)


def endpoint(pid, action):
    return f"/api/studio/projects/{pid}/segments/cue/voice-{action}"


def test_upgrade_and_edit_tone_preserve_old_audio_and_labels(client):
    # Older releases created this table without the tone column.
    from contextlib import closing
    with closing(voices.library()) as conn, conn:
        conn.execute("ALTER TABLE studio_voice_samples DROP COLUMN tone")
        conn.execute("INSERT INTO studio_voice_samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     ("old", "Lena", "Alin", "old-film", "old.mp4", "oldsha", 1,
                      0, 3000, "oldmodel", "[1,0]", b"oldpcm", "2026"))
    url = "/api/studio/voice-samples"
    old, = client.get(url).json()
    assert old["tone"] == "" and old["cue_speaker"] == "Alin"
    assert client.patch(url + "/old", json={"tone": "  轻声  "}).json() == {"id": "old", "tone": "轻声"}
    assert client.patch(url + "/old", json={"tone": "x"*61}).status_code == 422
    assert client.patch(url + "/old", json={"tone": "", "performer": "Miu"}).status_code == 422
    assert client.patch(url + "/none", json={"tone": ""}).status_code == 404
    assert client.get(url).json() == [old | {"tone": "轻声"}]
    assert client.get(url + "/old/audio").content.endswith(b"oldpcm")


def test_read_only_voice_audit_handles_overlap_and_stale_pages(client, monkeypatch, tmp_path):
    from app import studio_voice_engine as engine
    from app.subtitles import new_segment

    def add(pid, name):
        project(pid, pid, speaker=name)
        return client.post(endpoint(pid, "sample"), json=dict(
            performer=name, revision=1, confirmed_clean_single=True, tone="  反问  ")).json()["id"]

    lena = add("a", "Lena")
    add("b", "Miu")
    add("same", "Ann")
    path = tmp_path / "source.mkv"
    path.touch()
    def cue(start, end, name="", **changes):
        return new_segment(start, end, "声纹检查") | dict(speaker=name) | changes

    cues = [cue(0, 3000, "Miu", review_status="reviewed"), cue(3000, 5500),
            cue(6000, 12000, "Lena"), cue(7500, 8500), cue(9000, 11500), cue(12000, 12500),
            cue(13000, 16000, "lena"), cue(16000, 19000), cue(19000, 22000, unclear=True),
            cue(100, 400, kind="screen"), cue(0, 3100, deleted=True), cue(3000, 5300, kind="song")]
    original = create_project(dict(project_id="test", name="test", updated_at="now", document_revision=1,
        media=dict(sha256="same", selected_audio_track=1, path=str(path)), segments=cues))
    url = "/api/studio/projects/test/voice-audit"
    def compare(media, spans, refs):
        assert sorted(r["performer"] for r in refs) == ["Lena", "Miu"]
        assert all(r["tone"] == "反问" for r in refs)
        return [dict(candidate="Lena" if a != 16000 else None, sample_id=lena if a != 16000 else None,
                     reason="", scores=[]) for a, b in spans]
    monkeypatch.setattr(engine, "compare", compare)
    monkeypatch.setattr(voices, "AUDIT_PAGE_SIZE", 3)
    first = client.post(url, json={}).json()
    assert first["total"] == 9 and first["next_offset"] == 3
    assert [r["status"] for r in first["rows"]] == ["conflict", "suggestion", "timing"]
    assert first["rows"][0]["sample_tone"] == "反问"
    assert "pcm" not in json.dumps(first) and "vector" not in json.dumps(first)
    nested = f"/api/studio/projects/test/segments/{cues[2]['segment_id']}/voice-match"
    assert client.post(nested, json={"revision": 1}).json()["candidate"] is None
    cursor = dict(document_revision=1, library_revision=first["library_revision"], offset=3)
    second = client.post(url, json=cursor).json()
    assert all(r["status"] == "timing" and not r["candidate"] for r in second["rows"])
    last = client.post(url, json=cursor | {"offset": 6}).json()
    assert not last["next_offset"]
    assert [r["status"] for r in last["rows"]] == ["match", "unknown", "timing"]
    assert client.post(url, json={"offset": 3}).status_code == 422
    assert client.post(url, json=cursor | {"document_revision": 2}).status_code == 409
    client.delete(f"/api/studio/voice-samples/{lena}").raise_for_status()
    assert client.post(url, json=cursor).status_code == 409
    assert client.post(url, json={}).status_code == 422
    assert read_project("test") == original


def test_library_and_suggestion_keep_documents_and_actual_voice_separate(client):
    original = project("a", "video-1")
    project("duplicate-media", "video-1")
    new = project("b", "video-2", speaker="", review_status="unreviewed")
    body = dict(revision=1, performer="Miu", confirmed_clean_single=True)
    result = client.post(endpoint("a","sample"), json=body)
    assert result.status_code == 200
    sid = result.json()["id"]
    assert client.post(endpoint("a","sample"), json=body).json()["id"] == sid
    assert client.post(endpoint("a","sample"), json=body | {"performer":"Lena"}).status_code == 409
    rows = client.get("/api/studio/voice-samples").json()
    assert [(r["performer"],r["cue_speaker"]) for r in rows] == [("Miu","Lumi")]
    assert "pcm" not in rows[0] and "vector" not in rows[0]
    assert client.post(endpoint("duplicate-media","match"),json={"revision":1}).json()["candidate"] is None
    match = client.post(endpoint("b","match"),json={"revision":1}).json()
    assert match["candidate"] == "Miu" and match["sample_id"] == sid
    media = client.get(f"/api/studio/voice-samples/{sid}/audio")
    with wave.open(io.BytesIO(media.content)) as wav:
        assert (wav.getframerate(),wav.getnframes()) == (16000,48000)
    assert read_project("a") == original and read_project("b") == new
    assert client.delete(f"/api/studio/voice-samples/{sid}").status_code == 204
    assert client.get(f"/api/studio/voice-samples/{sid}/audio").status_code == 404
    assert client.post(endpoint("b","match"),json={"revision":1}).json()["candidate"] is None


@pytest.mark.parametrize("changes,body_changes", [
    ({"kind":"song"},{}), ({"kind":"screen"},{}),
    ({"overlap":True},{}), ({"unclear":True},{}), ({"review_status":"needs_review"},{}),
    ({"speaker":"未确认"},{}), ({"end_ms":1200},{}), ({"voice_evidence":{"stem":"A"}},{}),
    ({"voice_evidence":{"candidates":["speaker_1","speaker_2"]}},{}),
    ({},{"performer":"speaker_01"}), ({},{"performer":"画外工作人员"}), ({},{"performer":"Lumi"}),
    ({},{"confirmed_clean_single":False}),
])
def test_register_requires_a_reviewed_clear_person(client,changes,body_changes):
    project("a", "video-1", **changes)
    body = dict(revision=1, performer="Lena", confirmed_clean_single=True) | body_changes
    assert client.post(endpoint("a","sample"),json=body).status_code == 422
    assert not client.get("/api/studio/voice-samples").json()


def test_ambiguous_or_unknown_sounds_remain_unconfirmed():
    def voice(name, vector):
        return {"performer":name, "id":name, "vector":json.dumps(vector)}
    lena = voice("Lena",[1,0])
    assert voices.match([0,1],[lena])["candidate"] is None
    assert voices.match([1,0],[lena,voice("Ann",[.98,.198997])])["candidate"] is None


def test_holdout_requires_whole_unseen_recording_and_explicit_labels(client):
    project("a", "video-1")
    unseen = project("b", "video-2")
    gold = holdout.make_template(unseen)
    with pytest.raises(ValueError,match="人工核实"):
        holdout.run(unseen,gold)
    gold["confirmed_held_out"] = True
    report = holdout.run(unseen,gold)
    assert report["labeled"] == 0 and report["metrics"]["coverage"] == holdout.rate(0,0)
    with pytest.raises(ValueError,match="整片话轮"):
        holdout.run(unseen,gold | {"rows":[]})
    gold["rows"][0]["performer"] = "Miu"
    assert holdout.run(unseen,gold)["status"] == "尚无同模型登记样本"
    client.post(endpoint("b","sample"), json=dict(revision=1, performer="Miu", confirmed_clean_single=True)).raise_for_status()
    with pytest.raises(ValueError,match="参与了声音样本登记"):
        holdout.run(unseen,gold)


def test_holdout_distinguishes_abstentions_from_wrong_suggestions():
    pairs = [("Miu", "Miu"), ("Ann", "Miu"), ("Lena", None), (None, None)]
    results = [dict(performer=name,candidate=guess) for name,guess in pairs]
    assert holdout.metrics(results, {"miu","lena"}) == dict(
        coverage=holdout.rate(2,4),correct_among_suggested=holdout.rate(1,2),
        false_accept_among_strangers=holdout.rate(1,2))


def test_same_media_excludes_overlapping_reference_and_batch_is_reversible(client):
    from app.main import Undo, undo
    project("ref","same")
    client.post(endpoint("ref","sample"),json=dict(revision=1,performer="Miu",confirmed_clean_single=True)).raise_for_status()
    project("overlaps","same", start_ms=2500,end_ms=4900)
    assert client.post(endpoint("overlaps","match"),json={"revision":1,"include_same_media":True}).json()["candidate"] is None
    def row(sid,start,speaker="",status="unreviewed"):
        return dict(segment_id=sid, revision=1,source_revision=1, start_ms=start,end_ms=start+2500,
            speaker=speaker,source_text="สวัสดี",zh_text="", review_status=status, voice_evidence={"candidates":["speaker_00"]})
    source=create_project(dict(project_id="batch",name="batch",document_revision=1,updated_at="now",candidates=[],revisions=[],
        media=dict(sha256="same",selected_audio_track=1,duration_ms=30000),
        segments=[row("early",0,"Miu","reviewed"),row("later",4000),row("existing",8000,"工作人员"),row("saved",12000,"Lena","reviewed")]))
    path="/api/studio/projects/batch/"
    assert client.post(path+"voice-match-clusters",json={}).json()["clusters"][0]["candidate"] is None
    review=client.post(path+"voice-match-clusters",json={"include_same_media":True}).json()
    c=review["clusters"][0]
    assert c["candidate"]=="Miu" and c["unassigned_cues"]==1 and "early" not in c["representative_cue_ids"]
    body={"cluster_id":c["cluster_id"],"base_document_revision":review["document_revision"],"speaker":"Miu"}
    applied=client.post(path+"apply-cluster-speaker",json=body).json()
    assert applied["result"]["applied"]==1
    assert client.post(path+"apply-cluster-speaker",json=body).status_code==409
    result=applied["project"]["segments"]
    assert [(r["speaker"],r["review_status"]) for r in result]==[("Miu","reviewed"),("Miu","needs_review"),("工作人员","unreviewed"),("Lena","reviewed")]
    restored=undo("batch",Undo(transaction_id=applied["result"]["transaction_id"]))["project"]
    assert [r["speaker"] for r in restored["segments"]]==[r["speaker"] for r in source["segments"]]


def test_draft_speakers_batch_preserves_reviewed_manual_and_ambiguous_cues(client, monkeypatch):
    from app.main import Undo, undo
    from app.subtitles import new_segment

    def row(sid, group=None, **changes):
        index = len(cues)
        start, end = 4000 * index, 4000 * index + 2800
        evidence = dict(candidates=[group], start_ms=start, end_ms=end) if group else None
        cues.append(new_segment(start, end, "สวัสดี") | dict(segment_id=sid, voice_evidence=evidence) | changes)

    cues = []
    row("known", "speaker_00", speaker="Miu", review_status="reviewed")
    row("same", "speaker_00", speaker="miu", review_status="reviewed")
    row("fill", "speaker_00")
    row("manual", "speaker_00", speaker="保留手填")
    row("reviewed", "speaker_00", review_status="reviewed")
    row("unclear", "speaker_00", unclear=True)
    row("overlap", "speaker_00", overlap=True)
    row("stale", "speaker_00", timing_changed=True)
    row("unknown")
    row("named", "spk_01", speaker="Lena", review_status="reviewed")
    row("other", "spk_01", speaker="Staff", review_status="reviewed")
    row("conflict", "spk_01")
    row("anonymous", "SPEAKER_02")
    row("screen", "SPEAKER_02", kind="screen")
    # Preview relies on this project's evidence. It works even without the optional voice model.
    monkeypatch.setattr(voices, "current_model", lambda: pytest.fail("unexpected embedding inference"))
    original = create_project(dict(project_id="drafts", name="drafts", document_revision=1, updated_at="now",
                                   media=None, candidates=[], revisions=[], segments=cues))
    path = "/api/studio/projects/drafts/draft-speakers"
    preview = client.get(path).json()
    assert preview["unresolved_cues"] == 5
    groups = {group["cluster_id"]: group for group in preview["groups"]}
    assert groups["speaker_00"]["suggestion"] == "Miu"
    assert groups["speaker_00"]["draft_cue_ids"] == ["fill"]
    assert groups["spk_01"]["basis"] == "conflicting" and not groups["spk_01"]["draft_cue_ids"]
    assert groups["SPEAKER_02"]["suggestion"] is None
    assert groups["SPEAKER_02"]["draft_cue_ids"] == ["anonymous"]

    body = dict(base_document_revision=preview["document_revision"], assignments=[
        dict(cluster_id="speaker_00", speaker="Miu"), dict(cluster_id="SPEAKER_02", speaker="主持人")])
    conflicting = body | dict(assignments=body["assignments"] + [dict(cluster_id="spk_01", speaker="Lena")])
    assert client.post(path, json=conflicting).status_code == 409
    assert client.post(path, json=body | dict(assignments=[body["assignments"][0]] * 2)).status_code == 422
    assert client.post(path, json=body | dict(assignments=[dict(cluster_id="SPEAKER_02", speaker="SPEAKER_02")])).status_code == 422
    assert read_project("drafts") == original

    applied = client.post(path, json=body)
    assert applied.status_code == 200, applied.text
    data = applied.json()
    assert data["result"]["applied"] == 2
    rows = {cue["segment_id"]: cue for cue in data["project"]["segments"]}
    assert (rows["fill"]["speaker"], rows["anonymous"]["speaker"]) == ("Miu", "主持人")
    assert rows["fill"]["review_status"] == rows["anonymous"]["review_status"] == "needs_review"
    assert all(rows[sid]["speaker"] == "" for sid in ("unclear", "overlap", "unknown", "stale", "conflict", "screen", "reviewed"))
    assert rows["manual"]["speaker"] == "保留手填" and rows["known"]["review_status"] == "reviewed"
    assert client.post(path, json=body).status_code == 409
    restored = undo("drafts", Undo(transaction_id=data["result"]["transaction_id"]))["project"]
    assert [cue["speaker"] for cue in restored["segments"]] == [cue["speaker"] for cue in original["segments"]]


def test_draft_speakers_withhold_evidence_from_a_different_audio_track(client):
    from app.subtitles import new_segment

    source = new_segment(0, 2800, "สวัสดี") | dict(voice_evidence={"candidates":["speaker_00"]})
    create_project(dict(project_id="other-track", name="other track", document_revision=1, updated_at="now",
                        media=dict(sha256="original", selected_audio_track=2),
                        track=dict(asr=dict(media_sha256="original", audio_track=1)), segments=[source]))
    response = client.get("/api/studio/projects/other-track/draft-speakers")
    assert response.json() == {"document_revision":1, "groups":[], "unresolved_cues":1}
