import httpx
from fastapi.testclient import TestClient

from app import studio_kb_ai, studio_kb_sync, studio_mt
from app.main import app


def prepare(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(studio_mt, "api_credentials", lambda: ("https://dashscope.aliyuncs.com/compatible-mode/v1", "offline-test-key"))
    monkeypatch.setattr(studio_kb_sync, "get_book", lambda: {"revision": 4, "entries": [
        {"id": "songkran", "source": "สงกรานต์", "target": "", "aliases": ["宋干节"]},
    ]})


def response():
    return httpx.Response(200, json={"status": "completed", "output": [
        {"type": "web_search_call", "action": {"sources": [
            {"title": "公开出处", "url": "https://example.org/songkran"},
            {"title": "恶意链接", "url": "javascript:alert(1)"},
        ]}},
        {"type": "message", "content": [{"type": "output_text", "text":
            '{"doc":"thai-chinese","kind":"lore","source":"宋干节","target":"","body":"四月的传统节日。",'
            '"transcript":"录音文字","research":"可查国家节日资料。"}'}]},
    ]})


def test_text_draft_with_web_does_not_write_kb(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs["json"]))
        return response()

    monkeypatch.setattr(studio_kb_ai.httpx, "post", post)
    monkeypatch.setattr(studio_kb_sync, "write", lambda *_: (_ for _ in ()).throw(AssertionError("draft wrote to the knowledge base")))
    with TestClient(app) as client:
        result = client.post("/api/studio/kb/ai/draft", data={"text": "介绍宋干节", "search_web": "true"})
    assert result.status_code == 200, result.text
    assert result.json()["entry"]["kind"] == "lore"
    assert result.json()["revision"] == 4
    assert result.json()["related"][0]["id"] == "songkran"
    assert result.json()["sources"] == [{"label": "公开出处", "url": "https://example.org/songkran"}]
    assert result.json()["transcript"] == ""
    assert result.json()["research"]
    endpoint, request = calls[0]
    assert endpoint.endswith("/responses") and request["model"] == studio_kb_ai.MODEL
    assert request["tools"] == [{"type": "web_search"}] and request["store"] is False
    assert request["input"][1]["content"] == [{"type": "input_text", "text": "介绍宋干节"}]


def test_audio_only_draft_leaves_search_disabled(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch)
    encoded = {"type": "input_audio", "format": "mp3", "data": "data:audio/mp3;base64,AAA="}
    monkeypatch.setattr(studio_kb_ai, "audio_part", lambda *_: encoded)
    calls = []

    def post(url, **kwargs):
        request = kwargs["json"]
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "录音文字"}]},
            ]})
        return response()

    monkeypatch.setattr(studio_kb_ai.httpx, "post", post)
    with TestClient(app) as client:
        assert client.post("/api/studio/kb/ai/draft").status_code == 422
        result = client.post("/api/studio/kb/ai/draft", files={"audio": ("note.wav", b"fake test sample")})
    assert result.status_code == 200, result.text
    assert result.json()["transcript"] == "录音文字"
    assert result.json()["sources"] == [] and result.json()["research"] == ""
    assert len(calls) == 2 and all("tools" not in call for call in calls)
    assert calls[0]["input"][0]["content"][-1] == encoded
    assert calls[1]["input"][1]["content"] == [{"type": "input_text", "text": "\n\n录音转写：\n录音文字"}]
