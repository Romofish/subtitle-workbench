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


def test_gemini_supplements_only_missing_drafts_with_exact_schema(tmp_path, monkeypatch):
    from app import studio_gemini_api, studio_review_diff

    p = project(tmp_path, monkeypatch)
    existing, *_ = studio_drafts.draft_script(p)
    with closing(connect()) as conn:
        studio_drafts.tables(conn)
        studio_drafts.write_turn(conn, "p", "qwen_plus", existing.sid, existing.signature, "保留的千问稿")
    monkeypatch.setattr(studio_gemini_api, "settings", lambda: {"configured": True, "model": "gemini-test"})
    monkeypatch.setattr(studio_gemini_api, "credential", lambda: "test")
    requests = []

    def generate_json(client, model, key, parts, schema, **kwargs):
        requests.append((model, key, parts, schema, kwargs))
        return '{"s003":"后一句","s002":"前一句"}'

    monkeypatch.setattr(studio_gemini_api, "generate_json", generate_json)
    queued = studio_drafts.start("p", studio_drafts.Choose(provider="qwen_plus", mode="gemini"))
    assert queued["state"] == "queued" and queued["running_model"] == "gemini-test"
    assert studio_drafts.run_one()
    model, key, parts, schema, _ = requests[0]
    assert len(requests) == 1 and (model, key) == ("gemini-test", "test")
    assert schema["required"] == ["s002", "s003"] and schema["additionalProperties"] is False
    payload = json.loads(parts[0]["text"])
    assert [row["id"] for row in payload["turns"]] == ["s001", "s002", "s003"]
    assert "保留的千问稿" not in parts[0]["text"]
    result = studio_drafts.drafts("p")
    assert result["state"] == "completed"
    assert result["values"]["0"]["zh"] == "保留的千问稿"
    assert result["values"]["1"]["zh"] == "前一句" and result["values"]["1"]["model"] == "gemini-test"
    assert result["values"]["2"]["zh"] == "后一句"
    snapshot = studio_review_diff.initial_snapshot(p)
    assert snapshot["model"] == "qwen-mt-plus / gemini-test"
    assert snapshot["rows"][1]["draft_model"] == "gemini-test"
    assert [row["zh_text"] for row in read_project("p")["segments"]] == ["手写初稿"] * 3


def test_local_supplement_reuses_exact_historical_signature_only(tmp_path, monkeypatch):
    p = project(tmp_path, monkeypatch)
    first, second, third = studio_drafts.draft_script(p)
    with closing(connect()) as conn:
        studio_drafts.tables(conn)
        studio_drafts.write_turn(conn, "p", "qwen_plus", first.sid, first.signature, "保留千问译文")
        studio_drafts.write_turn(conn, "p", "local", second.sid, second.signature, "本地译文")
        studio_drafts.write_turn(conn, "p", "local", third.sid, "old-signature", "过时本地译文")
    assert studio_drafts.drafts("p", "qwen_plus")["local_available"] == 1
    response = studio_drafts.start("p", studio_drafts.Choose(provider="qwen_plus", mode="local"))
    assert response["state"] == "partial"
    assert response["values"]["0"]["zh"] == "保留千问译文"
    assert response["values"]["1"]["model"] == studio_mt.model_id("local")
    assert response["values"]["1"]["zh"] == "本地译文" and "2" not in response["values"]
    portable = studio_drafts.portable_drafts("p")
    studio_drafts.validate_archive(portable)
    with closing(connect()) as conn, conn:
        studio_drafts.restore_drafts(conn, "restored", portable)
        assert studio_drafts.exact_drafts(studio_drafts.supplements(conn, "restored", "qwen_plus")) == {
            (second.sid, second.signature): (studio_mt.model_id("local"), "本地译文")}


def test_gemini_duplicate_or_unknown_cue_is_rejected(tmp_path, monkeypatch):
    from app import studio_draft_gemini

    p = project(tmp_path, monkeypatch)
    targets = studio_drafts.draft_script(p)[:1]
    for raw in ('{"s001":"一句","s001":"两次"}', '{"s002":"编号错了"}', '["译文"]'):
        with pytest.raises(HTTPException, match="编号"):
            studio_draft_gemini.read_drafts(raw, targets)
    assert studio_draft_gemini.read_drafts(json.dumps({"s001": targets[0].text}), targets) == []


def test_draft_stays_visible_after_confirming_speaker(tmp_path, monkeypatch):
    from app import studio_gemini_api, studio_review_diff

    p = project(tmp_path, monkeypatch)
    for cue in p["segments"]:
        cue.update(speaker="", review_status="unreviewed", zh_text="", manual_zh=False)
    monkeypatch.setattr(studio_drafts, "studio_project", lambda pid: p)
    monkeypatch.setattr(studio_gemini_api, "settings", lambda: {"configured": True, "model": "gemini-test"})
    monkeypatch.setattr(studio_gemini_api, "credential", lambda: "test")
    monkeypatch.setattr(studio_gemini_api, "generate_json",
                        lambda *args, **kwargs: '{"s001":"Lumi","s002":"P’Na","s003":"P’Na"}')

    studio_drafts.start("p", studio_drafts.Choose(provider="qwen_plus", mode="gemini"))
    assert studio_drafts.run_one()
    assert len(studio_drafts.drafts("p")["values"]) == 3
    p["segments"][1].update(speaker="Miu", review_status="reviewed")
    result = studio_drafts.drafts("p")
    assert {sid: row["zh"] for sid, row in result["legacy_values"].items()} == {"0":"Lumi", "1":"P’Na", "2":"P’Na"}
    assert not result["values"] and result["remaining_numbers"] == [1, 2, 3]
    assert studio_review_diff.initial_snapshot(p)["rows"][1]["draft_model"] == "gemini-test"

    p["segments"][1]["source_text"] = "ขอบคุณ"
    p["segments"][2]["start_ms"] += 100
    result = studio_drafts.drafts("p")
    assert set(result["legacy_values"]) == {"0"}


def test_gemini_bounds_batches_recovers_bad_numbers_and_keeps_valid_neighbours(monkeypatch):
    from app import studio_draft_gemini, studio_gemini_api

    context = {"terms": [], "examples": [], "background": []}
    script = [studio_drafts.DraftLine(i, str(i), "สวัสดี" * 9, context, str(i), i // 24)
              for i in range(1, 80)]
    monkeypatch.setattr(studio_gemini_api, "credential", lambda: "test")
    calls = {}

    def generate(client, model, key, parts, schema, **kwargs):
        tags = schema["required"]
        turns = json.loads(parts[0]["text"])["turns"]
        assert 1 <= len(tags) <= studio_draft_gemini.TARGET_LIMIT
        assert [row["id"] for row in turns if row.get("target")] == tags
        calls[tuple(tags)] = len(turns)
        if tags[0] == "s001" and len(tags) == 23:
            raise studio_gemini_api.GenerationLimit()
        if tags[0] == "s001" and len(tags) == 11:
            return '{"s001":"错误的重号","s001":"错误的重号"}'
        return json.dumps({tag: "" if tag == "s003" else f"译文 {tag}" for tag in reversed(tags)})

    monkeypatch.setattr(studio_gemini_api, "generate_json", generate)
    completed = [row for group in studio_draft_gemini.translate_groups(
        {}, script, script, "gemini-test", lambda: False, studio_drafts.scene_cut) for row in group]
    assert sorted(int(sid) for sid, _, _ in completed) == [line.number for line in script if line.number != 3]
    assert calls[tuple(f"s{i:03}" for i in range(1, 12))] < calls[tuple(f"s{i:03}" for i in range(1, 24))]
    assert ("s003",) not in calls
    assert ("79", "79", "译文 s079") in completed


def test_qwen_binds_single_plain_reply_only_after_number_recovery_fails():
    context = {"terms": [], "examples": [], "background": [], "before": "ขอบคุณ"}
    script = [studio_drafts.DraftLine(i, str(i), "สวัสดี", context, str(i), 0) for i in (2, 8)]
    calls = []

    def translate(text, context):
        calls.append(text)
        if studio_drafts.CUE_MARKER.search(text):
            return "没有可靠编号的多句回稿"
        if context is not None:
            raise studio_mt.TranslationLimit("过长")
        return "你好"

    batch, = studio_drafts.planned_targets({}, script, script)
    assert list(studio_drafts.translate_batch({}, script, batch, translate, lambda: False)) == [
        [("2", "2", "你好")], [("8", "8", "你好")]]
    assert calls.count("สวัสดี") == 4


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
