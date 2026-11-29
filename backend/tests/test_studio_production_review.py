import copy
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import studio_export as export, studio_review_diff as reviews
from app.main import app, validate_restore
from app.store import create_project, read_project, uid
from app.subtitles import new_segment


def zip_files(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        return {n:source.read(n) for n in source.namelist()}


def tsv(rows):
    return reviews.tsv(rows,["原片起点","原片终点","类别","说话人","受话人","听校泰文","简体中文","置信度","疑点与依据","画面位置","合稿理由"])


def line(start,end,th,zh,*,kind="dialogue",speaker="Miu",grade="A",note="",position="",reason=""):
    return [reviews.timestamp(start,"vtt"),reviews.timestamp(end,"vtt"),kind,speaker,"",th,zh,grade,note,position,reason]


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path/"data"))
    p={"project_id":uid(),"schema_version":1,"name":"审查片","language":"th","created_at":"now","updated_at":"now",
       "document_revision":1,"media":{"sha256":"a"*64,"selected_audio_track":0,"duration_ms":6000,
       "streams":[{"codec_type":"video","width":2560,"height":1440}]},"track":{"source_type":"human_import","language":"th"},
       "segments":[new_segment(0,1500,"ไม่ชอบ"),new_segment(2000,3500,"กลับ"),new_segment(4000,4900,"ถาม","人工手修")],
       "revisions":[],"candidates":[]}
    for s in p["segments"]:
        s.update(speaker="Lena",review_status="reviewed")
    create_project(p)
    monkeypatch.setattr(reviews.studio_drafts,"project_drafts",lambda p:{
        "model":"example-model","values":{p["segments"][0]["segment_id"]: {"zh":"初翻专属"}}, "legacy_values":{}})
    return p


def test_independent_then_three_versions_manual_protection_and_restore(project):
    pid=project["project_id"]
    gem=tsv([line(0,1500,"ไม่ชอบ","精翻专属",note="私有理由"),line(2100,3500,"กลับ","回来"),
             line(4000,4900,"ถาม","问"),line(1000,2000,"ไทย","字卡",kind="screen",position="右上")])
    gid=reviews.import_translation(pid,gem,"Gemini","P1")["result"]["id"]
    independent=zip_files(export.blind_kit(pid,gid).body)
    thai=independent["听校泰文.tsv"].decode("utf-8-sig")
    assert "ไม่ชอบ" in thai and all(word not in thai for word in ["精翻专属","初翻专属","私有理由","字卡"])
    assert "初翻专属" not in "".join(v.decode("utf-8-sig") for v in independent.values())
    codex=tsv([line(0,1500,"ไม่ชอบ","不喜欢"),line(2100,3500,"กลับ","回去"),line(4000,4900,"ถาม","问")])
    cid=reviews.import_translation(pid,codex,"Codex","",role="codex",base_id=gid)["result"]["id"]
    merged=tsv([line(100,1400,"ไม่ชอบ","我不喜欢"),line(2100,2750,"กลับ","回"),line(2750,3400,"บ้าน","家"),
                line(4000,4900,"ถาม","覆盖企图"),line(1000,2000,"ไทย","字卡",kind="screen",position="右上")])
    mid=reviews.import_translation(pid,merged,"Codex","",role="merged",base_id=cid)["result"]["id"]
    p=read_project(pid)
    validate_restore(copy.deepcopy(p))
    report=reviews.report(pid,mid)
    assert sum(len(g["gemini"]) for g in report["groups"])==4
    assert any("negation_mismatch" in g["flags"] for g in report["groups"])
    result=reviews.apply(pid,mid,reviews.Apply(base_revision=p["document_revision"]))
    p=result["project"]
    assert any(s["zh_text"]=="人工手修" and not s["deleted"] for s in p["segments"])
    assert result["result"]["applied"]==4
    first=p["segments"][0]
    assert first["start_ms"]==100 and first["speaker"]=="Lena" and "Miu" in first["review_note"]
    assert not reviews.report(pid,mid)["stale"]
    assert not reviews.report(pid,cid)["stale"]
    payload=zip_files(export.handoff(pid,mid).body)
    assert "右上" in payload["画面字线索.tsv"].decode("utf-8-sig")
    assert set(["初翻.tsv","Gemini精翻.tsv","Codex独译.tsv","合稿建议.tsv"]) <= set(payload)
    broken=copy.deepcopy(p); broken["production_reviews"][1]["links"]["gemini"]="missing"
    with pytest.raises(HTTPException):
        validate_restore(broken)


def test_export_multiple_canvas_and_preserve_authored_effects_and_bookmarks(project):
    for i,s in enumerate(project["segments"]):
        s["zh_text"]=f"台词{i}"
    project["segments"][0]["special_review_note"]="核对问句"
    raw=export.station_kit(project,0,0,False)
    fs=zip_files(raw)
    ass_name=next(k for k in fs if k.endswith(".ass")); srt_name=next(k for k in fs if k.endswith(".srt"))
    a,b=fs[ass_name],fs[srt_name]
    assert "PlayResX: 2560" in a.decode("utf-8-sig")
    prefix=b"Dialogue: 8,0:00:00.15,0:00:01.00,OnScreenText,FX,0,0,0,,"
    effect=prefix+br"{\an5\move(40,50,45,60)\clip(0,0,192,110)\t(0,250,\fscx120)}FX"
    authored=a+effect+b"\r\n"
    bookmark=json.dumps({"bookmarks":[{"idx":3,"ms":150,"txt":"已核裂字"}],"forced":[]}).encode()
    fs=zip_files(export.station_kit(project,1920,1080,True,authored,b,ass_bookmarks=bookmark))
    assert fs[ass_name]==authored and fs[srt_name]==b
    assert {r["txt"] for r in json.loads(fs[ass_name+".SE.bookmarks"].decode("utf-8-sig"))["bookmarks"]}=={"已核裂字","核对问句"}
    assert json.loads(fs["manifest.json"])["ass_playres"]==[2560,1440]
    assert "B站投稿选项.md" in fs
    project["segments"][0]["zh_text"]="新建议"
    project["segments"][1]["zh_text"]="第二处改"
    changed=authored.replace("台词1".encode(),"手修第二处".encode())
    fs=zip_files(export.station_kit(project,1920,1080,True,changed,b,baseline_ass=a,baseline_srt=b,
                                     merge_times="00:00:00.000 00:00:02.000"))
    assert "新建议".encode() in fs[ass_name] and effect in fs[ass_name] and "手修第二处".encode() in fs[ass_name]
    assert "定向" in next(k for k in fs if "定向" in k)
    with pytest.raises(HTTPException,match="画幅"):
        export.station_kit(project,1080,1920,True,authored,b)
    tall=zip_files(export.station_kit(project,1080,1920,True))
    assert "PlayResY: 1920" in tall[ass_name].decode("utf-8-sig")


def test_special_pack_after_merge_and_tamper_check(project,monkeypatch,tmp_path):
    from app import studio_gemini_v4 as av
    pid=project["project_id"]
    movie=tmp_path/"movie.mp4"; movie.write_bytes(b"original")
    from app.store import mutate_project
    mutate_project(pid,"test","source",lambda p:p["media"].update(path=str(movie)))
    data=tsv([line(0,1500,"ไม่ชอบ","不喜欢")])
    gid=reviews.import_translation(pid,data,"G","P1")["result"]["id"]
    cid=reviews.import_translation(pid,data,"C","",role="codex",base_id=gid)["result"]["id"]
    monkeypatch.setattr(export.studio_gemini,"encode_audio",lambda src,s,e,p:p.write_bytes(b"audio"))
    monkeypatch.setattr(export.studio,"encode",lambda args,p:p.write_bytes(b"slow"))
    monkeypatch.setattr(av,"encode_video",lambda src,s,e,p:p.write_bytes(b"movie"))
    monkeypatch.setattr(av,"frame_png",lambda src,t:b"png")
    monkeypatch.setattr(export,"special_root",lambda pid:tmp_path/"packs")
    pack=export.make_special(pid,export.SpecialPack(segment_ids=[project["segments"][0]["segment_id"]],base_id=cid))
    inputs=export.special_api_inputs(pid,pack["package_id"])
    assert len(inputs)==1 and {p.suffix for p in inputs[0]["files"]}=={".flac",".wav",".mp4",".png"}
    sid=reviews.import_translation(pid,data,"G",pack["package_id"],role="special")["result"]["id"]
    assert reviews.report(pid,sid)["role"]=="special"
    with pytest.raises(HTTPException,match="区间"):
        reviews.import_translation(pid,tsv([line(5000,5400,"ไทย","越界")]),"G",pack["package_id"],role="special")
    inputs[0]["files"][0].write_bytes(b"untrusted replacement")
    with pytest.raises(HTTPException,match="改变"):
        export.special_api_inputs(pid,pack["package_id"])
    # Restoration retains question, original segment ID, file inventory and
    # review linkage, without copying the private original recordings.
    p=read_project(pid)
    req=p["production_special_requests"][0]
    assert req["items"][0]["sid"]==project["segments"][0]["segment_id"] and req["hashes"]
    p["project_id"]=uid()
    validate_restore(p)
    create_project(p)
    restored=reviews.import_translation(p["project_id"],data,"G2",pack["package_id"],role="special")
    v=reviews.review(restored["project"],restored["result"]["id"])
    assert v["links"]==req["links"] and v["package_id"]==req["id"]


def test_production_http_routes(project):
    client=TestClient(app)
    base=f"/api/studio/projects/{project['project_id']}"
    r=client.post(base+"/gemini/import-review",files={"file":("gem.tsv", tsv([line(0,1000,"ถาม","问")]))})
    assert r.status_code==200,r.text
    rid=r.json()["result"]["id"]
    assert client.get(base+"/gemini/reviews").json()[0]["id"]==rid
    assert client.get(base+"/gemini/reviews/"+rid+"/independent-kit").status_code==200
    assert client.post(base+"/screen-observations",json={"start_ms":3000,"end_ms":3500,"position":"杯身左下","original":"ไทย"}).status_code==200
    assert client.get(base+"/screen-observations").json()[0]["original"]=="ไทย"
    response=client.get(base+"/export-station-kit?width=1920&height=1080&include_draft_zh=true")
    assert response.status_code==200,response.text
    fs=zip_files(response.content)
    assert "初翻专属" in fs[next(k for k in fs if k.endswith(".ass"))].decode("utf-8-sig")


def test_se_legacy_bookmarks_match_time_before_index_and_document_shared_starts(project):
    target=[dict(start_ms=ms,end_ms=ms+700) for ms in (450,500,1000)]
    old=json.dumps({"bookmarks":[{"idx":2,"txt":"旧版只存行号"}]}).encode()
    assert export.manual_marks(old,target)=={"bookmarks":[{"idx":2,"ms":1000,"txt":"旧版只存行号"}],"forced":[]}
    modern={"bookmarks":[{"idx":2,"ms":485,"txt":"近似"},{"idx":0,"ms":500,"txt":"精确"}],
            "forced":[{"idx":2,"ms":500}]}
    result=export.manual_marks(json.dumps(modern).encode(),target)
    assert [(m["idx"],m["ms"]) for m in result["bookmarks"]]==[(0,450),(1,500)]
    assert result["forced"]==[{"idx":1,"ms":500}]
    project["segments"][0]["zh_text"]="对白"
    base=zip_files(export.station_kit(project,1920,1080,True))
    ass_name=next(k for k in base if k.endswith(".ass"))
    authored=base[ass_name]+b"Dialogue: 8,0:00:00.00,0:00:01.00,OnScreenText,FX,0,0,0,,FX\n"
    marks=json.dumps({"bookmarks":[{"idx":2,"ms":0,"txt":"裂字下层"}]}).encode()
    package=zip_files(export.station_kit(project,1920,1080,True,authored,ass_bookmarks=marks))
    mapping=package["工作稿/SE书签定位.tsv"].decode("utf-8-sig")
    assert "第 1 行 Lena" in mapping and "第 3 行 OnScreenText FX" in mapping and "裂字下层" in mapping
    saved=json.loads(package[ass_name+".SE.bookmarks"].decode("utf-8-sig"))
    assert saved["bookmarks"][0]["idx"]==0 and saved["bookmarks"][0]["ms"]==0
    # A compact native SE file already pointing to the correct rows survives a second export verbatim.
    native=json.dumps(saved, ensure_ascii=False, separators=(",",":")).encode("utf-8")
    second=zip_files(export.station_kit(project,1920,1080,True,authored,ass_bookmarks=native))
    assert second[ass_name+".SE.bookmarks"]==native


def test_episode_manual_source_and_legacy_headers(project,tmp_path,monkeypatch):
    legacy=reviews.tsv([["s01","00:00:00.100","00:00:01.000","ไทย","泰文","旧疑点"]],
                       ["分节","原片起点","原片终点","原话","简体中文","疑点"])
    row=reviews.parse_rows(legacy,"旧稿.tsv")[0]
    assert row["th"]=="ไทย" and row["note"]=="旧疑点"
    scene=reviews.tsv([["后期花字","00:00:00.100","00:00:01.000","ไทย","泰文","右上","避开台标"]],
                      ["类型","原片起点","原片终点","原字","简体中文","画面位置","排版建议"])
    row=reviews.parse_rows(scene,"花字.tsv")[0]
    assert (row["kind"],row["position"],row["note"])==("screen","右上","避开台标")
    p=project
    authored=zip_files(export.station_kit(p,2560,1440,True))
    movie=tmp_path/"source.mp4"; movie.write_bytes(b"test")
    p["media"]["path"]=str(movie)
    folder=tmp_path/"中文字幕制作"/"字幕校对";folder.mkdir(parents=True)
    manual=next(v for k,v in authored.items() if k.endswith(".ass")).replace("人工手修".encode(),"已在SE改过".encode())
    (folder/"本期.ass").write_bytes(manual)
    monkeypatch.setattr(export.studio_gemini,"package_root",lambda _:folder.parent/"工作稿"/"Gemini")
    result=zip_files(export.station_kit(p,1920,1080,True))
    assert next(v for k,v in result.items() if k.endswith(".ass"))==manual
    assert "已在SE改过".encode() in next(v for k,v in result.items() if k.endswith(".srt"))
    assert (folder/"本期.ass").read_bytes()==manual


def test_codex_typesetting_resume_silent_scenes_external_ass_and_proof(project,tmp_path,monkeypatch):
    import shutil
    import subprocess
    from app import studio_typesetting as layout
    from app.store import mutate_project
    pid=project["project_id"]
    video=tmp_path/"original.mp4"
    real=bool(shutil.which("ffmpeg"))
    if real:
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=blue:s=320x180:r=12:d=7",
                        "-c:v","libx264","-pix_fmt","yuv420p",str(video)],check=True)
    else:
        video.write_bytes(b"fixture")
        monkeypatch.setattr(layout,"frame_png",lambda src,ms:b"test png")
    mutate_project(pid,"test","link",lambda p:p["media"].update(path=str(video)))
    gem=tsv([line(0,1000,"ไทย","这是一句"),line(2200,2700,"ชื่อ","名称",kind="screen",position="右上")])
    gid=reviews.import_translation(pid,gem,"G","")["result"]["id"]
    cid=reviews.import_translation(pid,gem,"C","",role="codex",base_id=gid)["result"]["id"]
    mid=reviews.import_translation(pid,gem,"C","",role="merged",base_id=cid)["result"]["id"]
    calls=[]
    def mock(prompt,material,schema,images):
        times=material["frame_times_ms"]
        assert len(images)==len(times) and all(path.is_file() for path in images)
        calls.append(times.copy())
        out=[]
        def event(a,b,zh):
            return dict(start_ms=a,end_ms=b,kind="screen",original="ไทย",zh=zh,x=730,y=200,anchor=8,font_percent=5.3,
                        color="#FFCCEE",bold=True,effect="pop",note="")
        if material["hints"]:
            r=material["hints"][0]
            out.append(event(r["start_ms"],r["end_ms"],"原字\n名称"))
        if any(t>=5000 for t in times):
            t=next(t for t in times if t>=5000)
            out.append(event(t,min(t+100,material["end_ms"]),"无对白标题"))
        return {"events":out}
    monkeypatch.setattr(layout.studio_codex_cli,"run_json",mock)
    options={"width":640,"height":360,"step_ms":1000}
    client=TestClient(app)
    endpoint=f"/api/studio/projects/{pid}/gemini/reviews/{mid}/layout-"
    plan=client.post(endpoint+"plan",json=options)
    assert plan.status_code==200,plan.text
    total=plan.json()["total"]
    assert total>1 and not calls
    for index in range(total):
        result=client.post(endpoint+"advance",json=options)
        assert result.status_code==200,result.text
        assert result.json()["done"]==index+1
    lid=result.json()["layout_id"]
    assert client.post(endpoint+"advance",json=options).json()["layout_id"]==lid and len(calls)==total
    base=f"/api/studio/projects/{pid}/production-layouts/{lid}"
    ass=client.get(base+"/ass").content
    assert "无对白标题".encode() in ass and b"\\pos(467,72)" in ass and b"\\t(" in ass and b"\\N" in ass
    doc=json.loads(client.get(base+"/document").content)
    assert doc["frames_ms"]==[t for batch in calls for t in batch]
    assert any("起止待核" in row["note"] for row in doc["events"])
    kit=zip_files(client.get(f"/api/studio/projects/{pid}/export-station-kit?layout_id={lid}&use_episode_edits=false").content)
    assert next(v for k,v in kit.items() if k.endswith(".ass"))==ass
    assert json.loads(kit["manifest.json"])["used_layout"]==lid
    if real:
        proof=client.get(base+"/preview?ms=2200")
        assert proof.status_code==200,proof.text[:200] if proof.status_code!=200 else ""
        assert b"ftyp" in proof.content[:32] and len(proof.content)>1600
    # Imported complex layouts remain byte for byte identical across save / export.
    authored=ass.replace(b"\\pos(467,72)",br"\move(461,70,467,72)\clip(0,0,630,208)")
    imported=client.post(f"/api/studio/projects/{pid}/gemini/reviews/{mid}/import-layout",files={"file":("外部.ass",authored)})
    assert imported.status_code==200,imported.text
    saved_id=imported.json()["layout_id"]
    assert client.get(f"/api/studio/projects/{pid}/production-layouts/{saved_id}/ass").content==authored
    validate_restore(read_project(pid))


def test_short_card_sampling_and_original_text_clearance(project,monkeypatch,tmp_path):
    from app import studio_typesetting as layout, studio_scene_planner
    from app.store import mutate_project
    pid=project["project_id"]
    f=tmp_path/"short.mov"; f.write_bytes(b"stub")
    def target(p):
        p["media"]["path"]=str(f)
        p["media"]["streams"].append({"codec_type":"audio","index":0})
    mutate_project(pid,"test","relink",target)
    response=tsv([line(0,1500,"ไทย","你好")])
    base=reviews.import_translation(pid,response,"G","")["result"]["id"]
    codex=reviews.import_translation(pid,response,"C","",role="codex",base_id=base)["result"]["id"]
    merged=reviews.import_translation(pid,response,"C","",role="merged",base_id=codex)["result"]["id"]
    p=read_project(pid)
    monkeypatch.setattr(studio_scene_planner,"scene_hints",lambda _:
        {"scene_changes_ms":[1000,1200],"silent_intervals_ms":[[3500,3700]]})
    _,_,batches,_=layout.material(p,reviews.review(p,merged),layout.Options(step_ms=5000))
    assert {1100,3600} <= {t for b in batches for t in b["frame_times_ms"]}
    e=dict(start_ms=1020,end_ms=1180,kind="screen",original="ABC",zh="字卡",x=500,y=275,anchor=5,
           font_percent=5.5,color="#FFCCEE",bold=True,effect="static",note="",source_box=[400,240,600,320])
    checked=layout.checked_response({"events":[e]},dict(hints=[],start_ms=900,end_ms=1300,frame_times_ms=[1100]),6000,(640,360))
    assert checked[0]["y"]<e["source_box"][1] and checked[0]["source_box"]==e["source_box"]


def test_special_reply_only_changes_target_in_simultaneous_speech(project):
    from app.store import mutate_project
    pid=project["project_id"]
    sid=project["segments"][0]["segment_id"]
    def overlap(p):
        neighbour=p["segments"][1]
        neighbour.update(start_ms=200,end_ms=1300,zh_text="旁人的独立回答",speaker="Miu")
        p["segments"][0]["special_review"]=True
        p["segments"][0]["special_review_note"]="问第一个人的否定"
    mutate_project(pid,"test","overlap",overlap)
    data=tsv([line(0,1500,"ไม่ชอบ","不喜欢",speaker="Lena"),line(200,1300,"กลับ","旁人的独立回答")])
    gid=reviews.import_translation(pid,data,"G","")["result"]["id"]
    cid=reviews.import_translation(pid,data,"C","",role="codex",base_id=gid)["result"]["id"]
    sid2=project["segments"][1]["segment_id"]
    p=read_project(pid)
    pack={"id":"R-fake","snapshot":reviews.source_signature(p),"links":{"gemini":gid,"codex":cid},"hashes":{},
          "items":[{"sid":sid,"code":"R001","start_ms":0,"end_ms":1500,"clip_start_ms":0,"clip_end_ms":4500,
                    "files":[],"question":"问第一个人的否定"}]}
    mutate_project(pid,"test","frozen",lambda p:p.setdefault("production_special_requests",[]).append(pack))
    reply=tsv([line(0,1400,"ไม่ชอบ","不太喜欢",speaker="Lena")])
    receipt=reviews.import_translation(pid,reply,"G",pack["id"],role="special")
    r=reviews.apply(pid,receipt["result"]["id"],reviews.Apply(base_revision=receipt["project"]["document_revision"]))
    assert r["result"]["applied"]==1
    live={s["segment_id"]:s for s in r["project"]["segments"] if not s["deleted"]}
    assert live[sid]["zh_text"]=="不太喜欢" and live[sid2]["zh_text"]=="旁人的独立回答"
    # A full merged suggestion can miss the other simultaneous person too.
    # The editor keeps that original even when no explicit special ID applies.
    merged=reviews.import_translation(pid,reply,"C", "",role="merged",base_id=cid)
    r=reviews.apply(pid,merged["result"]["id"],reviews.Apply(base_revision=merged["project"]["document_revision"]))
    live={s["segment_id"]:s for s in r["project"]["segments"] if not s["deleted"]}
    assert sid2 in live and live[sid2]["zh_text"]=="旁人的独立回答"
    assert any("未覆盖" in entry["reason"] for entry in r["result"]["skipped"])
