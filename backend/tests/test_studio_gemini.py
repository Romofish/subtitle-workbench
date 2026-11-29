import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest
from fastapi import HTTPException

from app import studio_gemini as gemini
from app.subtitles import parse_subtitles


def cue(sid, start, end, text, **values):
    return {"segment_id":sid, "start_ms":start, "end_ms":end, "source_text":text, **values}


def test_scene_boundary_owns_each_turn_and_maps_context():
    source = dict(sha256="original", selected_audio_track=1, duration_ms=8800)
    rows = [cue("question",0,3900,"ถาม",speaker="Lena"),cue("interject",3100,4000,"ค่ะ"),
            cue("answer",4000,8500,"ตอบ",zh_text="人工答复")]
    plan = gemini.Plan(snapshot=gemini.source_snapshot(source, rows), chapters=[
        {"start_ms":0,"title":"提问"}, {"start_ms":4000,"title":"答复","pre_context_ms":3000}])
    parts = gemini.segment_material(plan,source,rows)
    assert [(c["code"], [r["segment_id"] for r in c["cues"] if r["owned"]]) for c in parts] == [
        ("P001",["T0001","T0002"]), ("P002",["T0003"])]
    second = parts[1]
    assert second["clip_start_ms"] == 1000
    subs = parse_subtitles(gemini.thai_subtitles(second["cues"]).encode(),"part.srt")
    assert subs[0]["source_text"] == "ถาม" and subs[0]["start_ms"] == 0
    assert subs[-1]["source_text"] == "ตอบ" and subs[-1]["end_ms"] + second["clip_start_ms"] == 8500
    assert "00:00:03.000 至 00:00:07.800" in gemini.prompt(second)
    plan.chapters[1].start_ms = 3900
    with pytest.raises(HTTPException, match="话轮中间"):
        gemini.validate(plan, source, rows)
    rows[0]["source_text"] = "变更"
    with pytest.raises(HTTPException, match="已更新"):
        gemini.validate(plan, source, rows)


def test_local_suggestion_uses_gaps_and_keeps_silent_sections():
    rows = [cue("one",117000,128000,"สวัสดี"),cue("two",127000,130000,"ค่ะ")]
    result = gemini.suggest(rows,420000)
    source = dict(duration_ms=420000, sha256="original", selected_audio_track=1)
    gemini.validate(gemini.Plan(snapshot=gemini.source_snapshot(source,rows),chapters=result),source,rows)
    assert all(not 117000 < c["start_ms"] < 130000 for c in result)
    assert len(result)>2
    assert len(gemini.suggest([],420000))>2
    with pytest.raises(HTTPException, match="拆分"):
        gemini.suggest([cue("long",0,250000,"ยาว")],250000)


def test_draft_changes_reuse_media_and_different_audio_tracks_do_not(tmp_path,monkeypatch):
    calls = []
    def fake_encode(source,a,b,path):
        calls.append((source["selected_audio_track"],a,b))
        path.write_bytes(bytes([source["selected_audio_track"]]))
    monkeypatch.setattr(gemini,"encode_audio",fake_encode)
    cache = tmp_path/"cache"
    cache.mkdir()
    source = {"sha256":"a","selected_audio_track":1}
    clip = dict(clip_start_ms=0,clip_end_ms=1200)
    gemini.cached_audio(source,clip,tmp_path/"first.flac",cache)
    gemini.cached_audio(source,clip,tmp_path/"retry.flac",cache)
    source["selected_audio_track"] = 2
    gemini.cached_audio(source,clip,tmp_path/"other.flac",cache)
    assert calls == [(1,0,1200),(2,0,1200)]


def test_codex_proposal_can_snap_without_splitting_overlapping_question(tmp_path):
    rows = [cue("a",59000,65000,"ถาม"),cue("b",61000,68000,"ตอบ")]
    source = dict(sha256="test",selected_audio_track=0,duration_ms=130000)
    p=gemini.Plan(snapshot=gemini.source_snapshot(source,rows),chapters=[
        {"start_ms":0,"title":"第一段"},{"start_ms":62000,"title":"第二段"}])
    adjusted=gemini.snap_proposal(p,source,rows)
    assert adjusted.chapters[1].start_ms == 59000
    rows[0].update(start_ms=40000,end_ms=90000)
    with pytest.raises(HTTPException,match="8 秒"):
        gemini.snap_proposal(p,source,rows)


def test_locate_original_episode_verifies_file_contents(tmp_path, monkeypatch):
    data=tmp_path/"data"
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(data))
    library=tmp_path/"archive"
    monkeypatch.setattr(gemini,"archive_roots",lambda:[library])
    media=data/"copy"/"uploaded.mp4"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"original")
    sha=hashlib.sha256(media.read_bytes()).hexdigest()
    for folder, raw in [("correct",b"original"),("wrong",b"changed!")]:
        episode=library/folder
        episode.mkdir(parents=True)
        (episode/"program.mp4").write_bytes(raw)
    project={"media":{"path":str(media),"filename":"program.mp4","sha256":sha}}
    assert gemini.episode_directory(project)==library/"correct"
    (library/"wrong"/"program.mp4").write_bytes(b"original")
    assert gemini.episode_directory(project) is None


def test_no_thai_evidence_stops_before_encoding(tmp_path,monkeypatch):
    original=tmp_path/"recording.mp4";original.touch()
    source=dict(path=str(original),sha256="source",selected_audio_track=1,duration_ms=30000)
    row=cue("a",0,1000,"?")
    p=gemini.Plan(snapshot=gemini.source_snapshot(source,[row]),chapters=[{"start_ms":0,"title":"片头"}])
    monkeypatch.setattr(gemini,"read_project",lambda _:{"media":source,"segments":[row],"language":"th"})
    with pytest.raises(HTTPException,match="泰文话轮"):
        gemini.export("abc",p)


def test_folder_and_zip_only_deliver_audio_thai_and_confirmed_speakers(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path/"data"))
    original = tmp_path/"母带.mp4"
    original.write_bytes(b"source bytes")
    source = dict(path=str(original), filename="剧透文件名.mp4", sha256=hashlib.sha256(original.read_bytes()).hexdigest(),
                  selected_audio_track=1, duration_ms=11000)
    rows = [
        cue("隐藏编号",0,2000,"ถาม",speaker="Lena",review_status="needs_review",zh_text="私有初译"),
        cue("two",2000,4000,"ตอบ",speaker="Miu",review_status="reviewed",addressee="私人受话人",
            review_note="校对意见",voice_evidence={"candidates":["声音候选"]}),
        cue("three",4000,5500,"〔未辨出可靠台词〕",speaker="未确认",review_status="reviewed"),
        cue("four",5500,6000,"[หัวเราะ / คุยซ้อน]",speaker="匿名编号",review_status="unreviewed"),
        cue("five",6500,8200,"ข่าว",kind="screen",speaker="台花人名",review_status="reviewed"),
    ]
    project = dict(name="剧透标题", language="th", media=source, segments=rows, glossary=[
        {"source":"ถาม","target":"剧透词条"}])
    monkeypatch.setattr(gemini, "read_project", lambda pid: project)
    monkeypatch.setattr(gemini, "package_root", lambda _: tmp_path/"package")
    calls = []
    def encode(source, start, end, target):
        calls.append((start,end))
        target.write_bytes(b"mock lossless audio")
    monkeypatch.setattr(gemini, "encode_audio", encode)
    plan = gemini.Plan(snapshot=gemini.source_snapshot(source,rows), chapters=[
        {"start_ms":0,"title":"剧透场景"}, {"start_ms":4000,"title":"译文段名"}])
    result = gemini.export("episode", plan)
    folder = Path(result["path"])
    assert result["thai_count"] == 2 and result["confirmed_speaker_count"] == 1
    assert len(calls) == 2 and result["cue_count"] == 5
    assert {p.suffix for p in folder.rglob("*") if p.is_file()} == {".flac",".srt",".txt",".tsv",".json"}
    combined = "\n".join(p.read_text(encoding="utf-8-sig") for p in folder.rglob("*")
                         if p.is_file() and p.suffix != ".flac")
    for private in ("Lena","隐藏编号","私有初译","私人受话人","校对意见","剧透","译文段名","声音候选",
                    "匿名编号","台花人名","未辨出可靠台词","คุยซ้อน","ข่าว"):
        assert private not in combined
    srt = (folder/"P001"/"P001.srt").read_text(encoding="utf-8")
    assert "[Miu] ตอบ" in srt and "ถาม" in srt
    rows[0]["zh_text"] = "另一版中文"
    plan.chapters[0].title = "修改了中文标题"
    assert gemini.export("episode", plan)["package_id"] == result["package_id"]
    assert len(calls) == 2

    (folder/"误放的人工稿.srt").write_text("不应进 ZIP")
    clean_copy = gemini.export("episode", plan)
    assert clean_copy["package_id"] != result["package_id"]
    assert not (Path(clean_copy["path"])/"误放的人工稿.srt").exists()
    assert (folder/"误放的人工稿.srt").is_file()
    assert gemini.export("episode", plan)["package_id"] == clean_copy["package_id"]
    assert len(calls) == 2
    response = gemini.download("episode",result["package_id"])
    try:
        with zipfile.ZipFile(response.path) as archive:
            assert len(archive.namelist()) == 10
            assert "整片时间线" in archive.read("整片精翻提示词.txt").decode("utf-8-sig")
            assert "误放的人工稿.srt" not in archive.namelist()
    finally:
        shutil.rmtree(Path(response.path).parent)
    (folder/"P001"/"P001.srt").write_text("译者工作稿", encoding="utf-8")
    with pytest.raises(HTTPException) as changed:
        gemini.download("episode", result["package_id"])
    assert changed.value.status_code == 409
    manifest_path = folder/"manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    manifest["format_version"] -= 1
    manifest_path.write_text(json.dumps(manifest),encoding="utf8")
    with pytest.raises(HTTPException) as legacy:
        gemini.download("episode",result["package_id"])
    assert legacy.value.status_code == 409


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
@pytest.mark.parametrize("container_start", [0, 2])
def test_selected_delayed_track_matches_source_timeline_and_has_no_metadata(tmp_path, container_start):
    original = tmp_path/"fixture.mka"
    subprocess.run([
        "ffmpeg","-v","error","-f","lavfi","-i","sine=frequency=800:sample_rate=32000:duration=3",
        "-itsoffset","0.5","-f","lavfi","-i","sine=frequency=540:sample_rate=32000:duration=2.2",
        "-map","0:a","-map","1:a","-c:a","flac","-metadata","title=spoiler-title",
        "-metadata:s:a:1","title=spoiler-identity","-output_ts_offset",str(container_start),str(original)
    ],check=True)
    golden = subprocess.check_output([
        "ffmpeg","-v","error","-copyts","-start_at_zero","-i",str(original),"-map","0:1","-vn",
        "-af","aresample=32000:async=1:first_pts=0,apad,atrim=end_sample=96000",
        "-ac","2","-f","s16le","-"
    ])
    for start, end in [(0,1000),(831,2889),(2810,2980)]:
        target = tmp_path/f"{start}.flac"
        gemini.encode_audio({"path":str(original),"selected_audio_track":1},start,end,target)
        raw = subprocess.check_output(["ffmpeg","-v","error","-i",str(target),"-f","s16le","-"])
        assert raw == golden[start*128:end*128]
        assert b"spoiler" not in target.read_bytes()
