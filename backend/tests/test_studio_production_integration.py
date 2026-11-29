"""Regression cases for project portability, blind inputs and paired monthly scores."""
import io
import json
import zipfile
from contextlib import closing

from fastapi.testclient import TestClient
from fastapi import HTTPException
import pytest

from app import studio_codex_review as codex, studio_drafts, studio_monthly, studio_mt, studio_review_diff
from app.main import app
from app.store import connect, read_project


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    return TestClient(app)


def subtitle_project(client):
    response = client.post("/api/projects/import",data={"language":"th","source_type":"human_import"},
        files={"subtitle":("a.srt","1\n00:00:00,000 --> 00:00:01,000\nสวัสดีค่ะ\n".encode())})
    assert response.status_code==201
    return response.json()


def test_source_only_then_three_drafts(isolated, monkeypatch):
    p=subtitle_project(isolated)
    pid=p["project_id"]
    source=p["segments"][0]
    with closing(connect()) as conn,conn:
        studio_drafts.tables(conn)
        conn.execute("INSERT INTO studio_draft_choices VALUES (?,?)",(pid,"qwen"))
        sig=studio_drafts.turn_input(p,[source],0)[2]
        studio_drafts.write_turn(conn,pid,"qwen",source["segment_id"],sig,"初稿隔离标识")
    sheet="原片起点\t原片终点\t原话\t简体中文\t疑点\n00:00:00.000\t00:00:01.000\tสวัสดีค่ะ\t主译隔离标识\t秘密审阅注释"
    rid=studio_review_diff.import_translation(pid,sheet.encode(),"Gemini","test")["result"]["id"]
    calls=[]
    def answer(prompt, material, schema, images):
        calls.append(material)
        if schema == codex.MERGE_SCHEMA:
            return {"rows":[dict(group_ids=[0],zh="您好",grade="A",note="",reason="问候",th="สวัสดีค่ะ",
                                 start_ms=0,end_ms=1000,kind="dialogue")]}
        return {"rows":[dict(id=0,zh="您好",grade="A",note="",reason="问候")]}
    monkeypatch.setattr(codex.studio_codex_cli,"run_json",answer)
    third=codex.advance(pid,rid,True)["result_id"]
    logged=json.dumps(calls[0],ensure_ascii=False)
    assert "สวัสดีค่ะ" in logged and not any(s in logged for s in ("初稿隔离标识","主译隔离标识","秘密审阅注释"))
    assert codex.advance(pid,rid,True)["result_id"]==third and len(calls)==1
    merged=codex.advance(pid,third,True)["result_id"]
    exposed=json.dumps(calls[1],ensure_ascii=False)
    assert "初稿隔离标识" in exposed and "主译隔离标识" in exposed
    package=isolated.get(f"/api/projects/{pid}/backup").content
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        doc=json.loads(archive.read("project.json"))
        assert len(doc["production_reviews"])==3
        assert set(doc["studio_draft_archive"])==set(studio_drafts.ARCHIVE_COLUMNS)
    reply=isolated.post("/api/projects/restore",files={"file":("project.zip",package)})
    assert reply.status_code==201,reply.text
    restored=reply.json()
    assert studio_drafts.project_drafts(restored)["values"][source["segment_id"]]["zh"]=="初稿隔离标识"
    assert studio_review_diff.review(restored,merged)["rows"][0]["zh"]=="您好"


def test_retired_model_never_queued_or_resumed(isolated):
    p=subtitle_project(isolated)
    pid=p["project_id"]
    assert isolated.post(f"/api/studio/projects/{pid}/drafts",json={"provider":"local"}).status_code==422
    with closing(connect()) as conn,conn:
        studio_drafts.tables(conn)
        conn.execute("INSERT INTO studio_gloss_jobs VALUES (?,?,?,?,NULL)",(pid,"local","running","today"))
        conn.execute("INSERT INTO studio_glosses VALUES (?,?,?,?)",(pid,studio_mt.MODEL["local"],"สวัสดีค่ะ","你好"))
    studio_drafts.recover()
    historical=studio_drafts.project_drafts(read_project(pid))
    assert historical["state"]=="retired" and historical["legacy_values"]
    assert not studio_drafts.run_one()
    assert isolated.put(f"/api/studio/projects/{pid}/draft-choice",json={"provider":"off"}).status_code==200
    assert studio_drafts.project_drafts(read_project(pid))["provider"]=="off"


def test_codex_merge_can_split_and_join_against_source_times():
    groups=[dict(id=0,start_ms=0,end_ms=2000,versions={"gemini":[{"kind":"dialogue","start_ms":0,"end_ms":2000}]}),
            dict(id=1,start_ms=2000,end_ms=3000,versions={"initial":[{"kind":"dialogue","start_ms":2000,"end_ms":3000}]})]
    first=dict(group_ids=[0],start_ms=0,end_ms=750,kind="dialogue",zh="你好",grade="A",reason="说话人开始发言")
    joined=dict(group_ids=[0,1],start_ms=750,end_ms=3000,kind="dialogue",zh="今天来啦",grade="B",reason="连续发言")
    assert [r["zh"] for r in codex.merge_result(groups,[first,joined])]==["你好","今天来啦"]
    with pytest.raises(HTTPException,match="未处理"):
        codex.merge_result(groups,[first])
    with pytest.raises(HTTPException,match="时码"):
        codex.merge_result(groups,[first,{**joined,"end_ms":3300}])


def test_partial_legacy_thai_stays_a_question(isolated, monkeypatch):
    pid=subtitle_project(isolated)["project_id"]
    sheet=studio_review_diff.tsv([["00:00:00.000","00:00:00.500","สวัสดี","你好"],
                                  ["00:00:00.500","00:00:01.000","","旧中文猜词"]],
                                 ["原片起点","原片终点","听校泰文","中文"])
    rid=studio_review_diff.import_translation(pid,sheet,"历史回稿","")["result"]["id"]
    monkeypatch.setattr(codex.studio_codex_cli,"run_json",lambda *args: {"rows":[
        dict(id=n,zh="候选",grade="A",note="",reason="测试") for n in (0,1)]})
    third=codex.advance(pid,rid,True)["result_id"]
    p=read_project(pid)
    v=studio_review_diff.review(p,third)
    assert v["rows"][1]["zh"]=="" and v["rows"][1]["grade"]=="D"
    assert any("missing_thai" in g["flags"] for g in studio_review_diff.comparison(p,v)["groups"])


def test_monthly_same_inputs_blind_then_scored(isolated):
    samples=[dict(id=k,genre=k,sha256="a"*64,track=1,start_ms=i*3000,end_ms=i*3000+2000,
                  thai="ขอบคุณ",chinese="谢谢",speaker="Lena" if i<2 else "",enrolled=i<2)
             for i,k in enumerate(("interview","event","bgm"))]
    outputs={s["id"]:{"thai":s["thai"],"speaker":"Lena","chinese":s["chinese"]} for s in samples}
    systems=[{"version":v,"outputs":outputs} for v in ("baseline v1","candidate v2")]
    systems[1]["mt_model"]="qwen-mt-test-version"
    data=dict(month="2026-11",samples=samples,systems=systems)
    path="/api/studio/model-watch/monthly"
    trial=isolated.post(path,json=data).json()
    assert trial["id"]==isolated.post(path,json=data).json()["id"]
    assert all("version" not in v for v in trial["systems"].values())
    verdict={k:{s["id"]:[] for s in samples} for k in trial["systems"]}
    result=isolated.post(path+"/"+trial["id"]+"/score",json={"reason":"保留待长片复测","marks":verdict}).json()
    assert {s["version"] for s in result["systems"].values()}=={"baseline v1","candidate v2"}
    assert all(s["totals"]["edits"]==0 and s["totals"]["false_identifications"]==1 for s in result["systems"].values())
    winner=next(k for k,v in result["systems"].items() if v["version"]=="candidate v2")
    assert not studio_mt.enabled("qwen-mt-test-version")
    assert isolated.post(path+"/"+trial["id"]+"/adopt/"+winner).json()["adopted_model"]=="qwen-mt-test-version"
    assert "qwen-mt-test-version" in isolated.get("/api/studio/draft-models").json()
    pid=subtitle_project(isolated)["project_id"]
    choice=isolated.put(f"/api/studio/projects/{pid}/draft-choice",json={"provider":"qwen-mt-test-version"})
    assert choice.json()["model"]=="qwen-mt-test-version"
