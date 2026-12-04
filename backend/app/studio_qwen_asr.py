"""Transcribe a local FLAC with DashScope Filetrans and its private temporary storage."""
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

MODEL = "qwen-audio-3.1-asr-flash-filetrans"
LEGACY_HOSTS = {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"}
WORKSPACE_HOST = re.compile(r"[a-z0-9-]+\.(cn-beijing|ap-southeast-1)\.maas\.aliyuncs\.com")
OSS_HOST = re.compile(r"(?:[a-z0-9-]+\.)?oss-[a-z0-9-]+\.aliyuncs\.com")
TASK_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
POLL_INTERVAL = 3
POLL_TIMEOUT = 30 * 60
POLL_RETRIES = 3
POLL_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def api_bases(base):
    parsed = urlsplit(base)
    host = parsed.hostname or ""
    workspace = WORKSPACE_HOST.fullmatch(host)
    if (parsed.scheme != "https" or parsed.netloc.lower() != host or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") not in ("/api/v1", "/compatible-mode/v1")
            or (host not in LEGACY_HOSTS and not workspace)):
        raise RuntimeError("百炼听写的地域或业务空间地址无效，请检查「服务与设置」。")
    # The documented temporary-upload endpoint uses the regional DashScope host.
    upload_host = host
    if workspace:
        upload_host = ("dashscope-intl.aliyuncs.com" if workspace[1] == "ap-southeast-1"
                       else "dashscope.aliyuncs.com")
    return f"https://{host}/api/v1", f"https://{upload_host}/api/v1"


def oss_url(value):
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
            if (parsed.scheme == "https" and parsed.netloc == parsed.hostname and not parsed.fragment
                    and OSS_HOST.fullmatch(parsed.hostname or "")):
                return value
        except ValueError:
            pass
    raise RuntimeError("百炼返回的临时存储地址无效。")


def check_stop(stopped):
    if stopped():
        raise InterruptedError("百炼听写已取消。")


def checked(response, operation):
    if response.is_success:
        return response
    hint = {
        400: "请核对模型的可用地域和音频规格。",
        401: "请核对百炼 API Key 和地域。",
        403: "请核对百炼业务空间权限或模型权限。",
        404: "请核对百炼模型和服务入口是否可用。",
        413: "音频超过接口可接受大小。",
        429: "请核对百炼账户额度和限流。",
    }.get(response.status_code, "请查看百炼服务状态。")
    raise RuntimeError(f"百炼{operation}失败（HTTP {response.status_code}）。{hint}")


def as_object(response, operation):
    try:
        payload = checked(response, operation).json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise RuntimeError(f"百炼{operation}返回的数据格式无效。")
    return payload


def upload(client, audio, base, headers, stopped):
    policy_headers = {**headers, "Content-Type": "application/json"}
    policy = as_object(client.get(f"{base}/uploads", headers=policy_headers,
                                  params={"action": "getPolicy", "model": MODEL}), "获取音频上传凭证").get("data")
    try:
        limit = int(policy["max_file_size_mb"])
        prefix = policy["upload_dir"].rstrip("/")
        fields = {name: policy[source] for name, source in {
            "OSSAccessKeyId": "oss_access_key_id", "Signature": "signature", "policy": "policy",
            "x-oss-object-acl": "x_oss_object_acl", "x-oss-forbid-overwrite": "x_oss_forbid_overwrite",
        }.items()}
        if (limit <= 0 or not re.fullmatch(r"[a-zA-Z0-9_./-]+", prefix) or ".." in prefix.split("/")
                or fields["x-oss-object-acl"] != "private"
                or any(not isinstance(value, str) or not value for value in fields.values())):
            raise ValueError
        host = oss_url(policy["upload_host"])
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        raise RuntimeError("百炼未返回可用的私有音频上传凭证。") from None
    if audio.stat().st_size > limit * 1024 * 1024:
        raise RuntimeError(f"音频超过百炼临时上传的 {limit} MB 上限，请按片段提交。")
    filename = f"{uuid4().hex}.flac"
    key = f"{prefix}/{filename}"
    fields.update(key=key, success_action_status="200")
    check_stop(stopped)
    with audio.open("rb") as source:
        checked(client.post(host, data=fields, files={"file": (filename, source, "audio/flac")}), "上传音频")
    return "oss://" + key


def transcript_url(client, address, headers, stopped, stage):
    deadline = time.monotonic() + POLL_TIMEOUT
    failures = 0
    previous_status = None
    while time.monotonic() < deadline:
        check_stop(stopped)
        try:
            response = client.get(address, headers=headers, timeout=20)
        except httpx.RequestError:
            response = None
        if response is None or response.status_code in POLL_TRANSIENT_STATUS:
            failures += 1
            if failures > POLL_RETRIES:
                if response is not None:
                    checked(response, "查询听写进度")
                raise RuntimeError("百炼听写任务已提交，暂时无法查询进度。")
        else:
            failures = 0
            output = as_object(response, "查询听写进度").get("output")
            status = output.get("task_status") if isinstance(output, dict) else None
            if status == "SUCCEEDED":
                results = output.get("results")
                if (isinstance(results, list) and len(results) == 1 and isinstance(results[0], dict)
                        and results[0].get("subtask_status") == "SUCCEEDED"):
                    return oss_url(results[0].get("transcription_url"))
                raise RuntimeError("百炼已结束听写，但没有返回成功的录音转写结果。")
            if status == "FAILED":
                raise RuntimeError("百炼听写失败，请核对音频格式、模型权限与百炼账户用量。")
            if status not in ("PENDING", "RUNNING"):
                raise RuntimeError("百炼未返回可查询的听写状态。")
            if status != previous_status:
                stage("百炼正在听写泰语" if status == "RUNNING" else "等待百炼开始听写", 65 if status == "RUNNING" else 55)
                previous_status = status
        time.sleep(POLL_INTERVAL)
    raise RuntimeError("百炼听写任务已提交，查询进度超时。")


def transcribe(audio: Path, base: str, key: str, *, stopped, stage) -> dict:
    native, upload_base = api_bases(base)
    headers = {"Authorization": "Bearer " + key}
    try:
        check_stop(stopped)
        stage("上传听写音频至百炼", 42)
        with httpx.Client(timeout=httpx.Timeout(120, connect=20)) as client:
            address = upload(client, audio, upload_base, headers, stopped)
            check_stop(stopped)
            submit_headers = {**headers, "X-DashScope-Async": "enable", "X-DashScope-OssResourceResolve": "enable"}
            payload = {"model": MODEL, "input": {"file_urls": [address]}, "parameters": {
                "language_hints": ["th"], "special_word_filter": json.dumps({"system_reserved_filter": False}),
            }}
            result = as_object(client.post(f"{native}/services/audio/asr/transcription",
                                           headers=submit_headers, json=payload), "提交听写任务").get("output")
            task_id = result.get("task_id") if isinstance(result, dict) else None
            if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
                raise RuntimeError("百炼没有返回有效的听写任务编号。")
            url = transcript_url(client, f"{native}/tasks/{task_id}", headers, stopped, stage)
            check_stop(stopped)
            stage("下载百炼泰语听写结果", 92)
            transcript = as_object(client.get(url), "下载听写结果")
            check_stop(stopped)
    except httpx.RequestError:
        raise RuntimeError("暂时连不上百炼听写服务，请检查网络或稍后再试。") from None
    if not isinstance(transcript.get("transcripts"), list):
        raise RuntimeError("百炼听写结果缺少音轨转写数据。")
    # The transport URL only identifies temporary storage and is not needed for review.
    transcript.pop("file_url", None)
    return transcript
