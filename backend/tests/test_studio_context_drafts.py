from contextlib import closing, contextmanager
import json

import httpx
import pytest
from fastapi import HTTPException

from app import studio_drafts, studio_knowledge, studio_mt
from app.store import connect, create_project, read_project


def project(tmp_path, monkeypatch, language="th"):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    rows = [dict(segment_id=str(i), source_text=text, start_ms=i * 1000, end_ms=i * 1000 + 850,
                 speaker=name, zh_text="手写初稿", manual_zh=True, review_status="reviewed")
            for i, (text, name) in enumerate([("ลูมี่", "Lena"), ("พี่น่า", "Miu"), ("พี่น่า", "Lena")])]
    return create_project(dict(project_id="p", name="test", document_revision=1, updated_at="now",
                               track={"source_type":"human_import","language":language}, segments=rows,
                               glossary=[dict(source="พี่น่า",target="P’Na",note="称呼")]))


def test_contextual_reuse_and_legacy_glosses(tmp_path, monkeypatch):
    p = project(tmp_path, monkeypatch)
    with closing(connect()) as conn, conn:
        studio_drafts.tables(conn)
        conn.execute("INSERT INTO studio_glosses VALUES (?,?,?,?)", ("p",studio_mt.MODEL["local"],"พี่น่า","旧译"))
    assert studio_drafts.drafts("p")["legacy_values"]["2"]["zh"] == "旧译"
    calls = []
    @contextmanager
    def translator(provider):
        def run(text, context):
            calls.append((text, context))
            return "<s001>Lena的初译</s001>\n<s002>Miu的初译</s002>\n<s003>Lena的初译</s003>"
        yield run
    monkeypatch.setattr(studio_mt, "translator", translator)
    monkeypatch.setattr(studio_mt, "status", lambda: {"qwen_plus":True})
    studio_drafts.start("p", studio_drafts.Choose(provider="qwen_plus"))
    studio_drafts.run_one()
    assert studio_drafts.project_drafts(p)["values"]["1"]["zh"] == "Miu的初译"
    assert studio_drafts.project_drafts(p)["values"]["2"]["zh"] == "Lena的初译"
    assert len(calls) == 1
    text, ctx = calls[0]
    assert text == "<s001>ลูมี่</s001>\n<s002>พี่น่า</s002>\n<s003>พี่น่า</s003>"
    assert any(term["target"] == "P’Na" for term in ctx["terms"])
    assert "Miu → ? = s002" in ctx["batch_guide"] and "Lena → ? = s001, s003" in ctx["batch_guide"]
    assert read_project("p")["segments"][1]["zh_text"] == "手写初稿"
    p["glossary"].append(dict(source="เฉพาะ", target="无关词"))
    assert len(studio_drafts.project_drafts(p)["values"]) == 3
    p["segments"][1]["speaker"] = "嘉宾"
    assert "1" not in studio_drafts.project_drafts(p)["values"]
    assert studio_drafts.project_drafts(p, "local")["legacy_values"]["1"]["zh"] == "旧译"
    p["glossary"][0]["target"] = "新称呼"
    assert "2" not in studio_drafts.project_drafts(p)["values"]


def test_knowledge_uses_project_terms_and_existing_documents(tmp_path, monkeypatch):
    p = project(tmp_path, monkeypatch)
    matched = studio_knowledge.relevant_knowledge(p, "พี่น่า")
    assert matched[0]["kind"] == "term"
    assert any(x["kind"] == "background" and x["origin"].startswith("docs/knowledge/") for x in matched)
    assert any(x["section"] == "Miu 小传" for x in studio_knowledge.search_knowledge(p,"Miu 小传"))
    assert not studio_knowledge.search_knowledge(p,"unknown-field-9z9z")


def test_draft_mapping_handles_escaped_and_reordered_tags_without_guessing():
    lines = [studio_drafts.DraftLine(i, str(i), "", {}, "", 0) for i in [5, 22, 104, 111, 150]]
    response = ("译文如下\n```xml\n"
                "［Ｓ１０４］小心。［／Ｓ１０４］\n"
                "<s111>这句缺失结尾\n"
                "&lt;S 005&gt;等一下。&lt;/S 005&gt;\n"
                "<s022>第一次出现</s022>\n<s022>重复的编号\n"
                "<s150>结尾编号写错</s151>\n```")
    assert studio_drafts.matched_drafts(response, lines) == {104: "小心。", 5: "等一下。"}
    assert studio_drafts.matched_drafts("<s004>出发了</s004><s005>好</s005>", lines) == {}


def test_long_reply_with_repeated_ids_recovers_in_contextual_groups():
    ctx = {"terms": [], "examples": [], "background": []}
    script = [studio_drafts.DraftLine(i, str(i), f"สวัสดี {i}", ctx, str(i), 0) for i in range(1, 11)]
    pending = script[2:]
    project = {"name": "整片"}
    calls = []

    def translate(source, context):
        tags = [mark["xml_id"] or mark["bracket_id"] for mark in studio_drafts.CUE_MARKER.finditer(source)
                if not (mark["xml_close"] or mark["bracket_close"])]
        calls.append(tags)
        if len(calls) == 1:
            return "<s003>回稿重复</s003>" * 10
        assert "s001 สวัสดี 1" in context["batch_guide"]
        opposite = "s010" if len(calls) == 2 else "s003"
        assert opposite + " สวัสดี" in context["batch_guide"]
        return "\n".join(f"[s{tag}]译文 {int(tag)}[/s{tag}]" for tag in reversed(tags))

    batch, = studio_drafts.planned_targets(project, script, pending)
    parsed = list(studio_drafts.translate_batch(project, script, batch, translate, lambda: False))
    assert [len(g) for g in calls] == [8, 4, 4]
    assert [item for group in parsed for item in group] == [
        (line.sid, line.signature, f"译文 {line.number}") for line in pending]


def test_imported_english_is_not_a_draft_source(tmp_path, monkeypatch):
    p = project(tmp_path,monkeypatch,"en")
    with pytest.raises(HTTPException):
        studio_drafts.studio_project("p")
    p["language"] = "th"
    monkeypatch.setattr(studio_drafts, "read_project", lambda pid: p)
    with pytest.raises(HTTPException):
        studio_drafts.studio_project("p")


def test_episode_spelling_overrides_only_matching_global_term():
    text = "น้องลูมี่"
    global_rows = studio_knowledge.relevant_knowledge({}, text)
    assert [r["target"] for r in global_rows if r["kind"] == "term"] == ["Lumi"]
    override = {"glossary": [{"source": "ลูมี่", "target": "小露米"}]}
    rows = studio_knowledge.relevant_knowledge(override, text)
    assert [r["target"] for r in rows if r["kind"] == "term"] == ["小露米"]


def test_confirmed_scene_ends_translation_context(tmp_path, monkeypatch):
    from app.studio_gemini import source_snapshot
    p = project(tmp_path,monkeypatch)
    turns = studio_drafts.live_turns(p)
    p["media"] = {"sha256":"sample","selected_audio_track":0,"duration_ms":3500}
    p["gemini_plan"] = dict(snapshot=source_snapshot(p["media"],turns),
                            chapters=[{"start_ms":0},{"start_ms":2000}])
    _, ctx, _ = studio_drafts.turn_input(p,turns,1)
    assert ctx["before"] == "ลูมี่" and not ctx["after"]
    assert not studio_drafts.turn_input(p,turns,2)[1]["before"]
    p["gemini_plan"]["snapshot"] = "outdated"
    assert studio_drafts.turn_input(p,turns,1)[1]["after"] == "พี่น่า"


def test_plus_keeps_source_only_in_message(tmp_path, monkeypatch):
    p = project(tmp_path,monkeypatch)
    p["segments"][1]["addressee"] = "Lena"
    text, context, _ = studio_drafts.turn_input(p, studio_drafts.live_turns(p), 1)
    original_client = httpx.Client
    def respond(request):
        payload = json.loads(request.content)
        assert payload["model"] == "qwen-mt-plus"
        assert payload["messages"] == [{"role":"user","content":text}]
        options = payload["translation_options"]
        assert options["terms"] == [{"source":"พี่น่า","target":"P’Na"}]
        assert "ลูมี่" in options["domains"]
        assert '"addressee": "Lena"' in options["domains"]
        assert {"source":"ลูมี่","target":"手写初稿"} in options["tm_list"]
        return httpx.Response(200,json={"choices":[{"message":{"content":"你好"},"finish_reason":"stop"}]})
    monkeypatch.setenv("DASHSCOPE_API_KEY","test-key")
    monkeypatch.setattr(studio_mt.httpx,"Client",lambda **opts:original_client(transport=httpx.MockTransport(respond),**opts))
    with studio_mt.translator("qwen_plus") as translate:
        assert translate(text,context) == "你好"


def test_addressee_invalidates_draft_and_text_provider_fingerprint(tmp_path,monkeypatch):
    from app.ai import request_item
    p = project(tmp_path,monkeypatch)
    turns = studio_drafts.live_turns(p)
    for i, row in enumerate(turns):
        row.update(source_revision=1, revision=1)
    before = studio_drafts.turn_input(p,turns,1)[2]
    previous = request_item(p, "1")["fingerprint"]
    turns[1]["addressee"] = "主持人"
    _, ctx, signature = studio_drafts.turn_input(p,turns,1)
    assert ctx["speaker"] == "Miu" and ctx["addressee"] == "主持人" and signature != before
    assert studio_drafts.turn_input(p,turns,2)[1]["before_addressee"] == "主持人"
    request = request_item(p, "1")
    assert request["addressee"] == "主持人" and request["fingerprint"] != previous
