"""Regression checks for the audiovisual delivery and resumable Developer API path."""
import hashlib
import os
import json
from pathlib import Path
import shutil
import subprocess

import httpx
import pytest
from fastapi import HTTPException

from app import studio_gemini as handoff, studio_gemini_api as api, studio_gemini_v4 as v4
from app import studio_scene_planner as planner, studio_review_diff
from app.store import connect
from app.subtitles import timestamp


def thai(start, end, kind="dialogue"):
    values = [timestamp(start, "srt"), timestamp(end, "srt"), kind, "Miu", "Lena", "สวัสดี", "", "你好", "A", "", ""]
    return json.dumps({"rows":[dict(zip(api.FIELDS,values,strict=True))]}, ensure_ascii=False)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg required")
def test_v4_av_package_and_frame_with_local_voice_reference(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path/"data"))
    source_file = tmp_path/"spoiler.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=4",
                    "-itsoffset", "0.48", "-f", "lavfi", "-i", "sine=frequency=540:duration=3.5",
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-c:a", "flac",
                    "-metadata", "title=private-container-title", str(source_file)],check=True)
    source = dict(v4.media.probe(source_file), path=str(source_file), selected_audio_track=1,
                  sha256=hashlib.sha256(source_file.read_bytes()).hexdigest())
    rows = [dict(segment_id="private1",start_ms=0,end_ms=1500,source_text="สวัสดี",speaker="Miu",addressee="Lena",
                 review_status="reviewed",zh_text="private-draft", overlap=True,kind="dialogue"),
            dict(segment_id="private2",start_ms=2000,end_ms=3000,source_text="ฮัลโหล",speaker="SPEAKER_00",
                 addressee="private-person",review_status="unreviewed",risk_flags=["missing_translation"])]
    project = dict(project_id="ep", media=source, language="th", segments=rows,
                   screen_observations=[dict(start_ms=132,end_ms=456,original="ชานม",position="private-position")])
    monkeypatch.setattr(handoff,"read_project",lambda _:project)
    monkeypatch.setattr(handoff,"package_root",lambda _:tmp_path/"packs")
    monkeypatch.setattr(planner,"read_project",lambda _:project)
    monkeypatch.setattr(api,"read_project",lambda _:project)
    monkeypatch.setattr(v4.studio_knowledge,"handoff_context",lambda _:{"glossary":[{"source":"ลีน่า","target":"Lena"}]})
    cfg=v4.Options(include_video=True,include_vocals=True,include_overlaps=True,include_knowledge=True,
                   include_alt_asr=True,include_addressee=True,voice_sample_ids=["example"])
    work=tmp_path/"data"/"projects"/"ep"
    evidence=work/"voices"/"1000-1800"
    evidence.mkdir(parents=True)
    subprocess.run(["ffmpeg","-v","error","-i",str(source_file),"-map","0:a:0",str(work/"vocals.flac")],check=True)
    subprocess.run(["ffmpeg","-v","error","-i",str(work/"vocals.flac"),"-t","0.8",str(evidence/"A.wav")],check=True)
    with v4.studio_voices.library() as con:
        con.execute("""INSERT INTO studio_voice_samples
                    (id,performer,cue_speaker,project_id,source_name,media_sha,track,start_ms,end_ms,model,vector,pcm,created)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("example","Miu","Miu","ep","secret-voice-source",source["sha256"],1,0,2000,"internal-model","secret-vector",bytes(64000),"2026"))
    with connect() as con:
        con.execute("CREATE TABLE studio_comparisons(pid,clip,engine,thai,pcm_sha)")
        key=hashlib.sha256(json.dumps([source["sha256"],1,0,1500,"original"]).encode()).hexdigest()
        con.execute("INSERT INTO studio_comparisons VALUES(?,?,?,?,?)",("ep",key,"typhoon","สวัสดี | 中文：private-gloss","0"))
    plan=handoff.ExportRequest(snapshot=handoff.source_snapshot(source,rows),chapters=[{"start_ms":0,"title":"private-title"}],options=cfg)
    result=handoff.export("ep",plan)
    folder=Path(result["path"])
    assert result["package_id"]==handoff.export("ep",plan)["package_id"]
    assert set(result["files"]) >= {"P001/P001.mp4","P001/P001.flac","P001/P001.vocals.flac","P001/overlaps/1000-1800/A.wav",
                                   "voice_refs/V01.flac","context/effective_glossary.tsv","整片精翻提示词.txt"}
    manifest=json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
    cues=json.loads((folder/"P001/P001_cues.json").read_text(encoding="utf-8"))
    assert cues["cues"][0]["alt_asr"][0]["th"]=="สวัสดี" and cues["cues"][0]["flags"]==["overlap"]
    assert cues["screen_observations"][0]["thai"]=="ชานม"
    assert "[Miu → Lena]" in (folder/"P001/P001.srt").read_text(encoding="utf-8")
    assert "[Miu]" not in (folder/"P001/P001.srt").read_text(encoding="utf-8")
    for p in folder.rglob("*"):
        if p.is_file():
            for secret in (b"private",b"secret-vector",b"SPEAKER_00",b"internal-model",b"missing_translation"):
                assert secret not in p.read_bytes()
    details=v4.media.probe(folder/"P001/P001.mp4")
    assert details["streams"][0]["height"]==480 and abs(details["duration_ms"]-source["duration_ms"])<=100
    assert max(abs(float(s["start_time"])) for s in details["streams"])<=.05
    assert planner.frame("ep",1200).body.startswith(b"\x89PNG")
    visual={"safe_starts":[0,2000],"screen_evidence":cues["screen_observations"]}
    boards=tmp_path/"boards"
    boards.mkdir()
    planner.attach_visuals(source,rows,visual,boards)
    assert visual["visual_frames_ms"] and Path(visual["_image_paths"][0]).stat().st_size>100
    assert "silent_intervals_ms" in visual and "scene_changes_ms" in visual
    assert v4.verify(folder,manifest,result["package_id"],True)
    inputs=api.inputs("ep",result["package_id"],"full")[0]
    assert set(p.name for p in inputs["files"]) >= {"P001.mp4","P001.srt","V01.flac","A.wav"}
    (folder/"P001/P001.mp4").write_bytes(b"changed")
    assert v4.verify(folder,manifest,result["package_id"],False) is None


def test_api_upload_poll_generate_delete(tmp_path,monkeypatch):
    asset=tmp_path/"P001.mp4"
    asset.write_bytes(b"synthetic-video")
    calls=[]
    def handler(req):
        calls.append(req)
        path=req.url.path
        if path=="/upload/v1beta/files":
            return httpx.Response(200,headers={"X-Goog-Upload-URL": api.BASE+"/session/abc"})
        if path=="/session/abc":
            assert not req.headers.get("x-goog-api-key")
            assert req.content==asset.read_bytes()
            return httpx.Response(200,json={"file":{"name":"files/abc","state":"PROCESSING"}})
        assert req.headers["x-goog-api-key"]=="test"
        if req.method=="DELETE":
            return httpx.Response(200,json={})
        if path=="/v1beta/files/abc":
            return httpx.Response(200,json={"state":"ACTIVE","uri":api.BASE+"/v1beta/files/abc"})
        content=json.loads(req.content)["contents"][0]["parts"]
        assert content[-1]["fileData"]["mimeType"]=="video/mp4"
        assert json.loads(req.content)["generationConfig"]["responseJsonSchema"]["properties"]["rows"]["items"]["required"]==api.FIELDS
        return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"thought":True,"text":"thinking"},{"text":thai(0,900)}]}}]})
    client=httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(api.httpx,"Client",lambda **_:client)
    monkeypatch.setattr(api.time,"sleep",lambda _:None)
    part={"code":"P001","prompt":"泰文","files":[asset],"hashes":{str(asset):v4.file_hash(asset)}}
    assert api.run_part(part,"gemini-test","test")==thai(0,900)
    assert calls[-1].method=="DELETE"


def test_resume_after_rate_limit_keeps_finished_chunks_and_imports_once(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY","test")
    chunks=[{"code":"P001","start_ms":0,"end_ms":1000,"files":[]},
            {"code":"P002","start_ms":1000,"end_ms":2000,"files":[]}]
    monkeypatch.setattr(api,"inputs",lambda *args:chunks)
    calls=[]
    imports=[]
    def generate(part,*args):
        calls.append(part["code"])
        if len(calls)==1:
            raise api.GenerationLimit()
        if len(calls)==3:
            raise HTTPException(502,"限流")
        return thai(part["start_ms"],part["end_ms"])
    monkeypatch.setattr(api,"run_part",generate)
    monkeypatch.setattr(studio_review_diff,"import_translation",lambda pid,raw,*a,**kw: imports.append(raw) or {"result":{"id":"r"}})
    job={"job_id":"j","session":api.session,"status":"running","total":2,"outputs":{},"role":"full","codes":["P001","P002"],"model":"gemini-test","package_id":"p"}
    api.persist("ep",job)
    api.work("ep","j")
    assert api.job_detail("ep","j")["completed"]==1 and not imports
    api.work("ep","j")
    assert calls==["P001–P002","P001","P002","P002"] and len(imports)==1
    assert api.job_detail("ep","j")["review_id"]=="r" and len(imports[0].decode("utf-8-sig").splitlines())==3
    old=api.load_job("ep","j")
    old.update(session="last-process",status="running")
    assert api.public(old)["status"]=="paused"
    with pytest.raises(HTTPException):
        api.receive(thai(0,1800),chunks[1])


def test_full_film_request_reuses_shared_context_and_assigns_by_original_time(tmp_path):
    shared = tmp_path/"terms.tsv"
    shared.write_text("Thai terms", encoding="utf-8")
    chapters = [
        {"code": "P001", "start_ms": 0, "end_ms": 1000, "files": [shared], "has_thai": True,
         "episode_note": "本期场景", "cues": [{"start_ms": 10, "source_text": "สวัสดี"}]},
        {"code": "P002", "start_ms": 1000, "end_ms": 2000, "files": [shared], "has_thai": True},
    ]
    assert api.plan_batches(chapters, {}, "full") == [chapters]
    request = api.request_for(chapters, chapters, "full")
    assert request["files"] == [shared] and "本期场景" in request["prompt"]
    assert api.plan_batches(chapters, {"P001"}, "full") == [[chapters[1]]]
    resumed = api.request_for(chapters, [chapters[1]], "full")
    assert "P001" in resumed["prompt"] and "สวัสดี" in resumed["prompt"]
    rows = json.loads(thai(1000, 1900))["rows"] + json.loads(thai(0, 900))["rows"]
    saved = api.receive_batch(json.dumps({"rows": rows}), chapters)
    assert "00:00:00,900" in saved["P001"] and "00:00:01,900" in saved["P002"]
    rows[0]["原片起点"] = "00:00:00,950"
    with pytest.raises(HTTPException):
        api.receive_batch(json.dumps({"rows": rows}), chapters)


@pytest.mark.skipif(os.name!="nt",reason="Windows DPAPI")
def test_key_is_encrypted_and_status_is_redacted(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    api.set_settings(api.Settings(api_key="synthetic-test-secret",model="gemini-test"))
    assert api.credential()=="synthetic-test-secret"
    assert b"synthetic-test-secret" not in (tmp_path/".studio-gemini.json").read_bytes()
    settings = api.settings()
    assert settings["configured"] and settings["model"] == "gemini-test" and settings["can_store_key"]
    assert "synthetic-test-secret" not in str(settings)


def test_structured_rows_require_original_evidence_and_screen_position():
    with pytest.raises(HTTPException):
        api.receive(thai(0,500,kind="screen"),{"has_thai":True})
    with pytest.raises(HTTPException):
        api.receive('{"rows":[]}',{"has_thai":True})
    output=json.loads(thai(0,500))
    output["rows"][0]["置信度"]="D"
    with pytest.raises(HTTPException):
        api.receive(json.dumps(output),{})


@pytest.mark.parametrize("second_via_api",[False,True])
def test_manual_and_api_share_one_run_skip_finished_parts(tmp_path,monkeypatch,second_via_api):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    source={"media":{"sha256":"source","selected_audio_track":1},"segments":[]}
    monkeypatch.setattr(api,"read_project",lambda _:source)
    chunks=[{"code":"P001","start_ms":0,"end_ms":2000,"clip_start_ms":0,"prompt":"1","files":[],"has_thai":True},
            {"code":"P002","start_ms":2000,"end_ms":3600,"clip_start_ms":1500,"prompt":"2","files":[],"has_thai":True}]
    monkeypatch.setattr(api,"inputs",lambda *_:chunks)
    app=FastAPI()
    app.include_router(api.router)
    client=TestClient(app)
    base="/api/studio/projects/ep/gemini/api"
    body={"package_id":"a"*24}
    receipts=[]
    monkeypatch.setattr(studio_review_diff,"import_translation",lambda pid,raw,*a,**kw: receipts.append(raw) or {"result":{"id":"version"}})
    monkeypatch.setattr(api,"credential",lambda:pytest.fail("manual import attempted to read remote credential"))
    job=client.post(base+"/jobs/manual",json=body).json()
    url=base+"/jobs/"+job["job_id"]
    assert client.post(base+"/jobs/manual",json=body).json()["job_id"]==job["job_id"]
    local=b"1\n00:00:00,500 --> 00:00:01,200\nhello\n"
    r=client.post(url+"/parts/P001",files={"file":("P001.srt",local)},data={"timebase":"original"})
    assert r.status_code==200 and r.json()["completed"]==1
    assert client.post(url+"/assemble").status_code==409
    assert client.post(url+"/parts/P002",files={"file":("P002.srt",local)},data={"timebase":"original"}).status_code==422
    assert client.post(base+"/preview",json=body).json()["parts"][0]["code"]=="P002"
    if second_via_api:
        monkeypatch.setattr(api,"credential",lambda:"test")
        calls=[]
        def generate(part,*_):
            calls.append(part["code"])
            return thai(part["start_ms"],part["end_ms"])
        monkeypatch.setattr(api,"run_part",generate)
        row=api.load_job("ep",job["job_id"]);row["model"]="gemini-test";api.persist("ep",row)
        api.work("ep",job["job_id"])
        assert calls==["P002"]
    else:
        r=client.post(url+"/parts/P002",files={"file":("P002.srt",local)},data={"timebase":"local"})
        assert r.status_code==200 and r.json()["completed"]==2
        assert "00:00:02,000" in client.get(url+"/parts/P002").text
        assert client.post(url+"/assemble").json()["review_id"]=="version"
    assert client.get(url).json()["parts"][0]["mode"]=="manual"
    assert client.post(url+"/assemble").json()["status"]=="complete" and len(receipts)==1
    assert client.get(url+"/tsv").content==receipts[0]

