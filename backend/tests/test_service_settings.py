import json

import httpx
from fastapi.testclient import TestClient

from app import studio_gemini_api, studio_mt
from app.main import app


def test_default_models_and_gemini_key_check(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(studio_gemini_api, "dotenv_values", lambda _: {})
    calls = []

    def lookup(url, *, headers, timeout):
        calls.append((url, headers, timeout))
        return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})

    monkeypatch.setattr(studio_gemini_api.httpx, "get", lookup)
    with TestClient(app) as client:
        settings = client.get("/api/studio/gemini/settings").json()
        assert settings["model"] == "gemini-4-hydrogen"
        assert not settings["configured"]
        assert client.post("/api/studio/gemini/settings/test").status_code == 422
        monkeypatch.setenv("GEMINI_API_KEY", "offline-gemini-key")
        settings = client.put("/api/studio/gemini/settings", json={"model": "gemini-4-neon"}).json()
        assert settings["configured"] and settings["model"] == "gemini-4-neon"
        assert "offline-gemini-key" not in json.dumps(settings)
        assert calls == []
        result = client.post("/api/studio/gemini/settings/test")
        assert result.status_code == 200
        assert result.json()["model"] == "gemini-4-neon"
        assert calls[0][0].endswith("/models/gemini-4-neon")


def test_qwen_model_preference_and_explicit_test(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "offline-qwen-key")
    calls = []

    def respond(request):
        calls.append((request.url.host, json.loads(request.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好"}, "finish_reason": "stop"}]})

    client_factory = httpx.Client
    with TestClient(app) as client:
        monkeypatch.setattr(studio_mt.httpx, "Client", lambda **options: client_factory(transport=httpx.MockTransport(respond), **options))
        settings = client.get("/api/studio/draft-settings").json()
        assert settings["model"] == "qwen-mt-plus" and settings["region"] == "beijing"
        assert {model["id"] for model in settings["models"]} >= {"qwen-mt-plus", "qwen-mt-flash", "qwen-mt-lite"}
        result = client.put("/api/studio/draft-settings", json={"model": "qwen-mt-lite", "region": "singapore"})
        assert result.status_code == 200 and result.json()["provider"] == "qwen_lite"
        assert calls == []
        result = client.post("/api/studio/draft-settings/test")
        assert result.status_code == 200 and result.json()["model"] == "qwen-mt-lite"
        assert calls == [("dashscope-intl.aliyuncs.com", {
            "model": "qwen-mt-lite", "messages": [{"role": "user", "content": "สวัสดี"}],
            "translation_options": {"source_lang": "th", "target_lang": "zh"},
        })]
