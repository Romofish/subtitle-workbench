"""Original captions remain traceable and fallible across manual and API handoffs."""
import csv
import hashlib
import io
import json
from pathlib import Path

from fastapi import HTTPException
import httpx
import pytest

from app import studio_gemini as handoff, studio_gemini_api as api, studio_gemini_v4 as v4
from app import studio_review_diff as reviews
from app.subtitles import new_segment


@pytest.fixture
def episode(tmp_path, monkeypatch):
    media_path = tmp_path / "media.wav"
    media_path.write_bytes(b"fixture")
    sha = hashlib.sha256(media_path.read_bytes()).hexdigest()
    media = dict(sha256=sha, path=str(media_path), selected_audio_track=0, duration_ms=6000,
                 streams=[{"codec_type": "audio"}])
    originals = [new_segment(400, 1200, "แมว | 中文：private-zh"),
                 new_segment(2500, 3700, "ข้าม"), {"start_ms":4500, "end_ms":5200, "text":"ลีน่า: หมา [เสียงหัวเราะ]"}]
    track = dict(track_id="private-ref", source_type="official", language="th", sha256="a"*64,
                 filename="private-credit.srt", source_note="private-source-note", media_sha256=sha,
                 segments=originals)
    project = dict(project_id="ep", media=media, language="th", document_revision=1,
                   segments=[new_segment(500, 1300, "หมู"), new_segment(4400, 5300, "เสือ")],
                   track={k:v for k,v in track.items() if k != "segments"}, reference_tracks=[track])
    for index, (source_type, language, edition) in enumerate([
        ("official", "en", sha), ("official", "zh", sha), ("platform_regular", "th", sha),
        ("platform_auto", "th", sha), ("official", "th", "x")]):
        project["reference_tracks"].append({**track, "source_type":source_type, "language":language,
                                           "sha256":str(index)*64, "media_sha256":edition,
                                           "segments":[new_segment(400, 1200, "กระต่าย")]})
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(handoff, "read_project", lambda _:project)
    monkeypatch.setattr(handoff, "package_root", lambda _:tmp_path / "packages")
    monkeypatch.setattr(handoff, "encode_audio", lambda _,start,end,target:target.write_bytes(f"{start}-{end}".encode()))
    monkeypatch.setattr(api, "read_project", lambda _:project)
    monkeypatch.setattr(reviews, "read_project", lambda _:project)
    cuts = [dict(start_ms=a, title="private-title", pre_context_ms=300, post_context_ms=300) for a in [0, 3000]]
    plan = handoff.ExportRequest(snapshot=handoff.source_snapshot(media,project["segments"]), chapters=cuts,
                                 options=v4.Options(include_official_thai=True))
    return project, plan


def test_official_is_separate_and_segment_scoped_for_both_paths(episode):
    project, plan = episode
    result = handoff.export("ep", plan)
    folder = Path(result["path"])
    manifest = json.loads((folder / "manifest.json").read_bytes())
    assert manifest["official_track_sha256"] == ["a"*64]
    joined = "".join(p.read_text(encoding="utf-8-sig") for p in folder.rglob("*") if p.is_file())
    assert "private" not in joined and "กระต่าย" not in joined
    chapters = api.inputs("ep", result["package_id"], "full")
    for number, expected_refs in enumerate([["แมว","ข้าม"],["ข้าม","ลีน่า: หมา [เสียงหัวเราะ]"]], 1):
        code = f"P{number:03}"
        path = folder / code / f"{code}.official-th.tsv"
        inputs = chapters[number-1]
        assert path in inputs["files"] and inputs["hashes"][str(path)] == manifest["files"][path.relative_to(folder).as_posix()]
        assert all(p.parent == folder/code for p in inputs["files"])
        assert "底稿来自官方泰文" in inputs["prompt"] and "先听原声" in inputs["prompt"] and "疑点与依据" in inputs["prompt"]
        rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")), delimiter="\t"))[1:]
        assert [r[-1] for r in rows] == expected_refs
        cross = next(r for r in rows if r[-1]=="ข้าม")
        assert cross[:4] == ["a"*16,"2","00:00:02.500","00:00:03.700"]
        assert cross[4:6] == (["00:00:02.500","00:00:03.300"] if number==1 else ["00:00:00.000","00:00:01.000"])
        draft = (folder / code / f"{code}.srt").read_text(encoding="utf-8")
        assert not any(t in draft for t in expected_refs)
    job = api.prepare("ep",api.Send(package_id=result["package_id"]))
    assert job["official_thai_snapshot"] == manifest["official_thai_snapshot"]
    project["reference_tracks"][1]["segments"][0]["source_text"] = "มด"
    assert api.inputs("ep",result["package_id"],"full")
    project["reference_tracks"][0]["segments"][0]["source_text"] = "หมี"
    for call in [lambda:api.inputs("ep",result["package_id"],"full"),
                 lambda:api.accept_part("ep",job["job_id"],"P001",b"","return.tsv","original",""),
                 lambda:reviews.import_translation("ep",b"","Gemini",result["package_id"],
                                                   expected_official_snapshot=manifest["official_thai_snapshot"])]:
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 409 and "官方泰文" in error.value.detail
    assert result["package_id"] != handoff.export("ep",plan)["package_id"]


def test_unverified_attachments_and_legacy_packages(episode):
    project, plan = episode
    project["reference_tracks"].pop(0)
    project["track"] = {"language":"th","source_type":"local_asr"}
    result = handoff.export("ep",plan)
    assert not any(n.endswith(".official-th.tsv") for n in result["files"])
    chapters = api.inputs("ep", result["package_id"], "full")
    assert all("官方" not in part["prompt"] for part in chapters)
    result = handoff.export("ep",plan.model_copy(update={"options":v4.Options()}))
    folder = Path(result["path"])
    assert json.loads((folder / "manifest.json").read_bytes())["format_version"] == 3
    assert "整片时间线" in (folder / v4.FULL_FILM_PROMPT_FILE).read_text(encoding="utf-8-sig")
    assert all(len(part["files"])==2 for part in api.inputs("ep",result["package_id"],"full"))


def test_working_subtitle_origin_uses_edition_of_linked_immutable_track(episode):
    project, plan = episode
    project["track"].pop("media_sha256")
    official = project["reference_tracks"][0]
    project["track"]["reference_track_id"] = official["track_id"]
    result = handoff.export("ep",plan)
    assert "底稿来自官方泰文" in api.inputs("ep",result["package_id"],"full")[0]["prompt"]
    official["media_sha256"] = "b"*64
    for binding in ("b"*64, ""):
        official["media_sha256"] = binding
        with pytest.raises(HTTPException, match="同版原片"):
            handoff.export("ep",plan)


def test_revoking_working_official_blocks_planning_old_job_and_new_export(episode):
    project, plan = episode
    official = project["reference_tracks"][0]
    project["track"].update(reference_track_id=official["track_id"], official_draft_origin=True)
    # Even if the separate official evidence was unchecked, its working copy must stay bound.
    plan.options = v4.Options(include_addressee=True)
    result = handoff.export("ep", plan)
    job = api.prepare("ep", api.Send(package_id=result["package_id"]))
    official["source_type"] = project["track"]["source_type"] = "platform_regular"
    for call in [lambda:handoff.planning_material("ep"), lambda:handoff.export("ep",plan),
                 lambda:api.inputs("ep",result["package_id"],"full"),
                 lambda:api.accept_part("ep",job["job_id"],"P001",b"","return.tsv","original",""),
                 lambda:reviews.import_translation("ep",b"","Gemini",result["package_id"],expected_official_draft=True)]:
        with pytest.raises(HTTPException, match="同版原片") as error:
            call()
        assert error.value.status_code == 409
    project["track"] = {"source_type":"human_import","language":"th"}
    assert handoff.planning_material("ep")["turns"][0]["th"] == "หมู"
    assert "底稿来自官方" not in api.inputs("ep", handoff.export("ep",plan)["package_id"],"full")[0]["prompt"]


@pytest.mark.parametrize(("origin","description"), [("platform_regular","出处待核的平台普通字幕"), ("platform_auto","平台自动识别")])
def test_platform_thai_as_working_track_is_explicitly_labelled(episode, origin, description):
    project, plan = episode
    project["reference_tracks"].clear()
    project["track"] = {"language":"th","source_type":origin}
    result = handoff.export("ep",plan)
    part = api.inputs("ep", result["package_id"], "full")[0]
    assert description in part["prompt"] and "官方" not in part["prompt"]
    assert not any(p.name.endswith(".official-th.tsv") for p in part["files"])
    project["track"]["source_type"] = "auto_translation"
    with pytest.raises(HTTPException, match="平台自动翻译"):
        handoff.export("ep",plan)


def test_api_sends_pending_chapter_with_read_only_context_then_imports_shared_return(episode, monkeypatch):
    project, plan = episode
    result = handoff.export("ep",plan)
    package_id = result["package_id"]
    job = api.prepare("ep", api.Send(package_id=package_id))
    manual = "1\n00:00:04,500 --> 00:00:05,200\n手动参考\n".encode()
    assert api.accept_part("ep",job["job_id"],"P002",manual,"P002.srt","original","")["completed"]==1
    captured = []
    def reply(request):
        parts = json.loads(request.content)["contents"][0]["parts"]
        captured.append([part["text"] for part in parts if "text" in part])
        row = dict(zip(api.FIELDS,["00:00:00,400","00:00:01,200","dialogue","","","หมู","",
                                   "猪","A","官方轨 aaaaaaaaaaaaaaaa 原条 1 写作 แมว，原声听到 หมู",""],strict=True))
        text = json.dumps({"rows":[row]},ensure_ascii=False)
        return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":text}]}}]})
    client = httpx.Client(transport=httpx.MockTransport(reply))
    monkeypatch.setattr(api.httpx,"Client",lambda **_:client)
    monkeypatch.setattr(api,"media_ref",lambda *args:{"fileData":{"mimeType":"audio/flac","fileUri":"fixture"}})
    monkeypatch.setattr(api,"credential",lambda:"fixture")
    versions = []
    monkeypatch.setattr(reviews,"mutate_project",lambda pid,who,action,change,**kwargs:{"result":change(project)})
    project["production_reviews"] = versions
    job = api.load_job("ep",job["job_id"])
    job["model"] = "gemini-fixture"
    api.persist("ep",job)
    api.work("ep",job["job_id"])
    state = api.job_detail("ep",job["job_id"])
    assert state["status"] == "complete", state["error"]
    assert [p["mode"] for p in state["parts"]] == ["api","manual"]
    assert len(captured) == 1
    evidence = next(part for part in captured[0] if part.startswith("P001/P001.official-th.tsv\n"))
    assert "แมว" in evidence and "ข้าม" in evidence and "หมา" not in evidence
    prompt, *attachments = captured[0]
    assert "P002" in prompt and "เสือ" in prompt and "上下文时间线" in prompt
    assert all("P002" not in item for item in attachments)
    assert all(not any(word in text for word in ("private","กระต่าย","手动参考","หมา")) for text in captured[0])
    assert "官方轨" in versions[0]["rows"][0]["note"] and versions[0]["rows"][1]["zh"]=="手动参考"
    assert versions[0]["official_thai_snapshot"] == job["official_thai_snapshot"]
    blind = reviews.independent("ep",state["review_id"]).body.decode("utf-8-sig")
    assert "หมู" in blind and not any(text in blind for text in ("แมว","官方轨","猪","手动参考"))
