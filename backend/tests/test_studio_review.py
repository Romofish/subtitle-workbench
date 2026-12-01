from contextlib import contextmanager
import json
import os
import re

import httpx
import pytest

from app import studio_compare, studio_drafts, studio_mt
from app.store import create_project, read_project


def test_glosses_survive_failure_and_never_confirm_speakers(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    rows = [{"segment_id":str(i), "source_text":source, "zh_text":"人工译文", "speaker":"",
             "review_status":"needs_review"} for i,source in enumerate(["สวัสดี","ขอบคุณ","ครับ","ครับ"," จ",""])]
    original = create_project({"project_id":"p","name":"test","updated_at":"now","track":{"asr":{"studio":{"v":1}}},
                               "segments":rows, "document_revision":4})
    calls = []
    input_records = re.compile(r"<(s[0-9]+)>(.+?)</\1>|\[(s[0-9]+)\](.+?)\[/\3\]", re.DOTALL)
    @contextmanager
    def translator(provider):
        assert provider == "qwen_plus"
        def translate(source, context):
            lines = [(xml or bracket, xml_text or bracket_text)
                     for xml, xml_text, bracket, bracket_text in input_records.findall(source)]
            calls.append(([tag for tag, _ in lines], context.get("batch_guide")))
            if len(calls) == 1:
                raise studio_mt.TranslationLimit("over limit")
            if len(calls) == 3:
                return "<s003>这句保留</s003>\n<s004>两条同号</s004>\n<s004>不能采用</s004>"
            if len(calls) == 4:
                assert source.startswith("[s004]")
                return "这次没有编号"
            if len(calls) == 5:
                assert source == "ครับ"
                return "ครับ"
            return "\n".join(f"<{tag}>初译{thai}</{tag}>" for tag, thai in lines)
        yield translate

    monkeypatch.setattr(studio_mt, "status", lambda: {"qwen_plus":True,"qwen":False})
    monkeypatch.setattr(studio_mt, "translator", translator)
    studio_drafts.start("p",studio_drafts.Choose(provider="qwen_plus"))
    assert studio_drafts.run_one()
    partial = studio_drafts.drafts("p")
    assert partial["state"] == "partial" and partial["total"] == 5
    assert partial["fragments"] == {"4":" จ"}
    assert set(partial["values"]) == {"0","1","2"}
    assert partial["values"]["2"]["zh"] == "这句保留"
    assert partial["remaining_numbers"] == [4]
    assert "s003" in calls[-2][1] and "Read-only Thai turns" in calls[-2][1]
    studio_drafts.start("p",studio_drafts.Choose(provider="qwen_plus"))
    assert studio_drafts.run_one()
    assert [tags for tags, _ in calls] == [
        ["s001","s002","s003","s004"], ["s001","s002"], ["s003","s004"], ["s004"], [], ["s004"]]
    assert studio_drafts.drafts("p")["state"] == "completed"
    assert read_project("p") == original
    original["segments"][0]["source_text"] = "ฟังใหม่"
    monkeypatch.setattr(studio_drafts, "studio_project", lambda _:original)
    assert "0" not in studio_drafts.drafts("p")["values"]


def test_qwen_sends_only_thai_and_hides_credentials(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_API_KEY","unused-test-key")
    real_client = httpx.Client
    responses = [200,401]
    def respond(request):
        assert request.headers["Authorization"] == "Bearer unused-test-key"
        assert request.url.host == "dashscope.aliyuncs.com"
        assert json.loads(request.content) == {"model":"qwen-mt-flash","messages":[{"role":"user","content":"สวัสดี"}],
                                              "translation_options":{"source_lang":"th","target_lang":"zh"}}
        return httpx.Response(responses.pop(0),json={"choices":[{"message":{"content":"你好"},"finish_reason":"stop"}]})
    monkeypatch.setattr(studio_mt.httpx,"Client",lambda **opts: real_client(transport=httpx.MockTransport(respond),**opts))
    with studio_mt.translator("qwen") as translate:
        assert translate("สวัสดี") == "你好"
        with pytest.raises(RuntimeError,match="地域") as err:
            translate("สวัสดี")
        assert "unused-test-key" not in str(err.value)
    assert "unused-test-key" not in str(studio_mt.status())


@pytest.mark.skipif(os.name!="nt",reason="Windows user credential store")
def test_windows_key_roundtrip(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    studio_mt.store_credentials("singapore","", "offline-test-key")
    assert "offline-test-key" not in (tmp_path/".studio-qwen.json").read_text()
    saved,_ = studio_mt.credentials()
    import base64
    assert studio_mt.dpapi(base64.b64decode(saved["secret"]),False) == b"offline-test-key"
    assert studio_mt.status()["qwen"] and "secret" not in studio_mt.status()


def test_comparison_keys_distinguish_source_boundaries_and_two_stems(tmp_path,monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR",str(tmp_path))
    source = tmp_path/"source.wav"
    source.touch()
    folder = tmp_path/"projects/p/voices/1000-3000"
    folder.mkdir(parents=True)
    for stem in ("A","B"):
        (folder/(stem+".wav")).touch()
    ev = {"start_ms":1000,"end_ms":3000,"stem":"A"}
    cue = {"segment_id":"s","start_ms":1000,"end_ms":3000,"voice_evidence":ev}
    p = {"project_id":"p","segments":[cue],"media":{"sha256":"x","selected_audio_track":0,"path":str(source)}}
    def key(track):
        return studio_compare.comparison_input(p,"s",track)[0]
    keys = {key("original"),key("stem")}
    ev["stem"] = "B"
    keys.add(key("stem"))
    cue["end_ms"] += 100
    keys.add(key("original"))
    assert len(keys) == 4
    from fastapi import HTTPException
    with pytest.raises(HTTPException,match="边界"):
        key("stem")
