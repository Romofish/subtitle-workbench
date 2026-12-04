import json

import httpx
import pytest

from app import studio_qwen_asr as qwen


NATIVE = "dashscope.aliyuncs.com"
WORKSPACE = "test-space.ap-southeast-1.maas.aliyuncs.com"
UPLOAD = "dashscope-file-test.oss-cn-beijing.aliyuncs.com"
RESULT = "dashscope-result-bj.oss-cn-beijing.aliyuncs.com"
POLICY = {
    "policy": "offline-policy", "signature": "offline-signature",
    "upload_dir": "dashscope-instant/offline-dir", "upload_host": f"https://{UPLOAD}",
    "max_file_size_mb": 100, "oss_access_key_id": "offline-account",
    "x_oss_object_acl": "private", "x_oss_forbid_overwrite": "true",
}
TASK = "36a31825-0e1f-418b-a066-c2fedb9245c9"
SIGNED_URL = f"https://{RESULT}/asr.json?Signature=test-result-secret"
RESULT_JSON = {"file_url": "oss://dashscope-instant/offline-dir/temporary.flac", "transcripts": [{
    "channel_id": 0, "sentences": [{"begin_time": 120, "end_time": 700, "text": "สวัสดีค่ะ"}],
}]}


@pytest.fixture
def audio(tmp_path):
    file = tmp_path / "ตัวอย่าง.flac"
    file.write_bytes(b"fLaC-offline-sample")
    return file


def mock_http(monkeypatch, handler):
    original = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(qwen.httpx, "Client", lambda **options: original(transport=transport, **options))
    monkeypatch.setattr(qwen.time, "sleep", lambda _: None)


def run(audio, *, host=NATIVE, stopped=lambda: False, stage=lambda *_: None):
    return qwen.transcribe(audio, f"https://{host}/compatible-mode/v1", "offline-key", stopped=stopped, stage=stage)


def test_private_filetrans_uses_existing_region_and_one_submission(audio, monkeypatch):
    requests, stages, polls = [], [], iter((429, "PENDING", "RUNNING", "SUCCEEDED"))
    object_path = None

    def mocked(request):
        nonlocal object_path
        requests.append((request.method, request.url.host, request.url.path))
        if request.url.host in {UPLOAD, RESULT}:
            assert "authorization" not in request.headers
        else:
            assert request.headers["authorization"] == "Bearer offline-key"
        if request.url.path == "/api/v1/uploads":
            assert request.url.host == "dashscope-intl.aliyuncs.com"
            assert request.url.params == httpx.QueryParams({"action": "getPolicy", "model": qwen.MODEL})
            return httpx.Response(200, json={"data": POLICY})
        if request.url.host == UPLOAD:
            multipart = request.content.decode()
            assert 'name="x-oss-object-acl"\r\n\r\nprivate' in multipart
            assert 'name="success_action_status"\r\n\r\n200' in multipart
            assert "offline-policy" in multipart and "fLaC-offline-sample" in multipart
            assert multipart.rfind('name="key"') < multipart.rfind('name="file"')
            object_path = multipart.split('name="key"\r\n\r\n')[1].splitlines()[0]
            assert object_path.startswith(POLICY["upload_dir"] + "/") and object_path.endswith(".flac")
            return httpx.Response(200)
        if request.url.path.endswith("/transcription"):
            assert request.url.host == WORKSPACE
            assert request.headers["X-DashScope-Async"] == "enable"
            assert request.headers["X-DashScope-OssResourceResolve"] == "enable"
            request_json = json.loads(request.content)
            assert request_json["model"] == qwen.MODEL
            assert request_json["input"] == {"file_urls": [f"oss://{object_path}"]}
            assert request_json["parameters"]["language_hints"] == ["th"]
            assert not json.loads(request_json["parameters"]["special_word_filter"])["system_reserved_filter"]
            return httpx.Response(200, json={"output": {"task_id": TASK, "task_status": "PENDING"}})
        if request.url.path == f"/api/v1/tasks/{TASK}":
            assert request.url.host == WORKSPACE
            status = next(polls)
            if status == 429:
                return httpx.Response(429)
            return httpx.Response(200, json={"output": {"task_status": status, "results": [
                {"subtask_status": "SUCCEEDED", "transcription_url": SIGNED_URL},
            ]}})
        assert str(request.url) == SIGNED_URL
        return httpx.Response(200, json=RESULT_JSON)

    mock_http(monkeypatch, mocked)
    result = run(audio, host=WORKSPACE, stage=lambda label, progress: stages.append((label, progress)))
    assert result == {"transcripts": RESULT_JSON["transcripts"]}
    assert requests.count(("POST", WORKSPACE, "/api/v1/services/audio/asr/transcription")) == 1
    assert [progress for _, progress in stages] == [42, 55, 65, 92]


def test_cancel_during_upload_policy_does_not_upload_or_submit(audio, monkeypatch):
    requests = []

    def mocked(request):
        requests.append(request.url.path)
        return httpx.Response(200, json={"data": POLICY})

    mock_http(monkeypatch, mocked)
    with pytest.raises(InterruptedError):
        run(audio, stopped=lambda: bool(requests))
    assert requests == ["/api/v1/uploads"]


@pytest.mark.parametrize("bad_url", ["http://" + RESULT, "https://leak.example/asr.json", "https://" + RESULT + "@leak.example"])
def test_untrusted_upload_url_is_rejected_before_audio_leaves(audio, monkeypatch, bad_url):
    requests = []

    def mocked(request):
        requests.append(request.url.path)
        return httpx.Response(200, json={"data": {**POLICY, "upload_host": bad_url}})

    mock_http(monkeypatch, mocked)
    with pytest.raises(RuntimeError, match="临时存储地址无效"):
        run(audio)
    assert requests == ["/api/v1/uploads"]


def test_submission_error_is_sanitized_and_is_not_retried(audio, monkeypatch):
    submits = []

    def mocked(request):
        if request.url.path == "/api/v1/uploads":
            return httpx.Response(200, json={"data": POLICY})
        if request.url.host == UPLOAD:
            return httpx.Response(200)
        submits.append(request.url.path)
        return httpx.Response(429, text=f"offline-policy {SIGNED_URL}")

    mock_http(monkeypatch, mocked)
    with pytest.raises(RuntimeError, match="HTTP 429") as error:
        run(audio)
    assert "offline-policy" not in str(error.value) and SIGNED_URL not in str(error.value)
    assert submits == ["/api/v1/services/audio/asr/transcription"]
