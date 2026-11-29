from copy import deepcopy

import pytest
from fastapi import HTTPException

from app import studio_official_refs as refs
from app.main import PatchSegment, Undo, patch_segment, undo
from app.store import create_project, mutate_project, read_project
from app.subtitles import live_segments, new_segment


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    media=tmp_path/"source.wav"
    media.write_bytes(b"test media file")
    a=new_segment(1000,3000,"สวัสดี","手修中文")
    a["speaker"]="Miu"
    b=new_segment(3100,4000,"คน")
    orphan=new_segment(6000,7000,"ตอนจบ")
    thai=dict(track_id="official-th",language="th-TH",source_type="official",media_sha256="a"*64,
              source_note="片方发布页",filename="thai.srt",sha256="b"*64,
              segments=[new_segment(1100,2000,"สวัสดี"),new_segment(2000,3000,"ค่ะ"),orphan])
    en={**thai,"track_id":"en","language":"en","segments":[new_segment(2000,3500,"English gloss")]}
    return create_project(dict(project_id="p",name="test",document_revision=1,updated_at="now",language="th",
        track={"source_type":"local_asr","language":"th"},segments=[a,b],reference_tracks=[thai,en],
        media={"path":str(media),"duration_ms":9000,"status":"available","sha256":"a"*64,"selected_audio_track":1},
        glossary=[],jobs=[],candidates=[],revisions=[]))


def report(p,idx=0):
    return refs.cue_report("p",p["segments"][idx]["segment_id"])


def test_split_alignment_and_no_trust_by_filename(project):
    p=project
    r=report(p)
    thai,en=r["tracks"]
    assert r["audio_available"] and thai["official_thai"] and thai["same_media"]
    assert len(thai["rows"])==2 and any("文字有差异" in x for x in thai["hints"])
    assert en["signature"]=="" and not en["official_thai"] and any("跨过" in x for x in en["hints"])
    empty=report(p,1)["tracks"][0]
    assert not empty["rows"] and empty["nearby"][0]["end_ms"]==3000
    flags=refs.official_review_flags(p,live_segments(p))
    assert flags[p["segments"][1]["segment_id"]]==["official_pending","official_gap"]
    for kind,language,sha in [("platform_regular","th","a"),("platform_auto","th","a"),
                              ("official","th","c"),("auto_translation","th","a"),("official","en","a")]:
        changed=deepcopy(p)
        changed["reference_tracks"]=[{**changed["reference_tracks"][0],"source_type":kind,"language":language,"media_sha256":sha*64}]
        assert not refs.official_review_flags(changed,live_segments(changed))
    assert not refs.official_thai({**p["reference_tracks"][0], "original_source_type": "auto_translation"})


def test_atomic_correction_undo_staleness_and_original_track(project):
    p=project
    cue=p["segments"][0]
    sid=cue["segment_id"]
    args=dict(base_revision=cue["revision"],signature=report(p)["tracks"][0]["signature"],note="回听了句尾")
    saved=refs.save_review("p",sid,"official-th",refs.Review(**args,status="corrected",corrected_thai="สวัสดีค่ะ"))
    changed=saved["project"]
    value=changed["segments"][0]
    assert value["speaker"]=="Miu" and value["zh_text"]=="手修中文" and value["translation_stale"]
    assert value["start_ms"]==1000 and value["end_ms"]==3000 and value["review_status"]=="needs_review"
    assert value["source_text"]=="สวัสดีค่ะ" and value["source_revision"]==2
    assert p["reference_tracks"]==changed["reference_tracks"]
    assert refs.current_decision(changed,value,changed["reference_tracks"][0])["status"]=="corrected"
    assert sid not in refs.official_review_flags(changed,live_segments(changed))
    with pytest.raises(HTTPException) as exc:
        refs.save_review("p",sid,"official-th",refs.Review(**args,status="verified"))
    assert exc.value.status_code==409
    restored=undo("p",Undo(transaction_id=saved["result"]["transaction_id"]))["project"]
    assert restored["segments"][0]["source_text"]=="สวัสดี" and not restored["segments"][0].get("reference_audits")
    args.update(base_revision=restored["segments"][0]["revision"],signature=report(p)["tracks"][0]["signature"])
    saved=refs.save_review("p",sid,"official-th",refs.Review(**args,status="disputed"))["project"]
    assert "official_disputed" in refs.official_review_flags(saved,live_segments(saved))[sid]
    patch_segment("p",sid,PatchSegment(base_revision=saved["segments"][0]["revision"],end_ms=2730))
    stale=read_project("p")
    assert report(stale)["tracks"][0]["stale"]
    assert "official_stale" in refs.official_review_flags(stale,live_segments(stale))[sid]


def test_orphan_requires_audio_and_explicit_text(project):
    page=refs.unmatched("p",0)
    assert page["total"]==1 and page["rows"][0]["source_text"]=="ตอนจบ"
    args=dict(base_revision=page["revision"],index=2,start_ms=6050,end_ms=6950,thai="ตอนจบ",note="已回听结尾")
    saved=refs.add_missing("p","official-th",refs.MissingTurn(**args))
    new=saved["project"]["segments"][-1]
    assert new["source_text"]=="ตอนจบ" and (new["start_ms"],new["end_ms"])==(6050,6950)
    assert not new["zh_text"] and not new["speaker"] and refs.unmatched("p",0)["total"]==0
    with pytest.raises(HTTPException) as exc:
        refs.add_missing("p","official-th",refs.MissingTurn(**args))
    assert exc.value.status_code==409
    undone=undo("p",Undo(transaction_id=saved["result"]["transaction_id"]))["project"]
    assert len(live_segments(undone))==2 and refs.unmatched("p",0)["total"]==1
    from pathlib import Path
    Path(project["media"]["path"]).unlink()
    args["base_revision"]=undone["document_revision"]
    with pytest.raises(HTTPException,match="原声音轨"):
        refs.add_missing("p","official-th",refs.MissingTurn(**args))


def test_original_thai_start_and_audio_binding(project):
    def change(p):
        cue = p["segments"][0]
        track = p["reference_tracks"][0]
        p["track"].update(source_type="official", reference_track_id=track["track_id"])
        track["segments"] = [
            {"start_ms": 1000, "end_ms": 3000, "text": cue["source_text"]},
            {"text": "旧版无时码字幕"},
        ]
    p = mutate_project("p", "human", "fixture", change)["project"]
    cue = p["segments"][0]
    track = report(p)["tracks"][0]
    assert track["rows"][0]["source_text"] == cue["source_text"]
    assert not track["decision"] and any("仍需听原声" in hint for hint in track["hints"])
    assert refs.official_review_flags(p, live_segments(p))[cue["segment_id"]] == ["official_pending"]
    saved = refs.save_review("p", cue["segment_id"], track["track_id"], refs.Review(
        base_revision=cue["revision"], signature=track["signature"], status="verified",
    ))["project"]
    record = saved["segments"][0]["reference_audits"][track["track_id"]]
    refs.validate_reference_audits(saved["segments"][0])
    with pytest.raises(HTTPException):
        refs.validate_reference_audits({"reference_audits": {"bad": {**record, "signature": ""}}})
    changed = mutate_project("p", "human", "fixture", lambda d: d["media"].update(linked_stat=[1, 1]))["project"]
    assert not report(changed)["audio_available"] and report(changed)["tracks"][0]["stale"]
    assert "official_stale" in refs.official_review_flags(changed, live_segments(changed))[cue["segment_id"]]
    with pytest.raises(HTTPException, match="同版原片"):
        refs.save_review("p", cue["segment_id"], track["track_id"], refs.Review(
            base_revision=changed["segments"][0]["revision"], signature=track["signature"], status="verified",
        ))
