"""Explicit, resumable Gemini Developer API handoff. Credentials never enter project data."""
from collections import deque
from contextlib import closing
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
import httpx
from pydantic import BaseModel, Field, SecretStr

from . import studio_gemini as package, studio_gemini_v4 as v4, studio_mt
from .store import connect, data_dir, now, read_project, uid
from .subtitles import time_ms, timestamp

router = APIRouter(prefix="/api/studio")
HOST = "generativelanguage.googleapis.com"
BASE = "https://" + HOST
MODEL_RE = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}$"
DEFAULT_MODEL = "gemini-4-hydrogen"
MODEL_PRESETS = (
    (DEFAULT_MODEL, "Gemini 4 Hydrogen", "日常音画精翻，支持符合条件账号的免费额度"),
    ("gemini-4-neon", "Gemini 4 Neon", "复杂上下文和多人对白，需付费层"),
    ("gemini-4-carbon", "Gemini 4 Carbon", "深度复核难段，需付费层"),
    ("gemini-4-argon", "Gemini 4 Argon", "复杂音画理解的备选，需付费层"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash", "上一代多模态备选"),
)
MIME = {".mp4": "video/mp4", ".flac": "audio/flac", ".wav": "audio/wav", ".png": "image/png", ".jpg": "image/jpeg"}
CONTEXT_WINDOW = 1_048_576
OUTPUT_LIMIT = 65_536
FIELDS = [*v4.HEADER, "画面位置"]
ROW_SCHEMA = {"type": "object", "properties": {k: {"type":"string"} for k in FIELDS}, "required": FIELDS,
              "additionalProperties": False}
ROW_SCHEMA["properties"]["类别"]["enum"] = ["dialogue", "song", "screen"]
ROW_SCHEMA["properties"]["置信度"]["enum"] = ["A", "B", "C", "D"]
RESPONSE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["rows"],
                   "properties": {"rows": {"type": "array", "items": ROW_SCHEMA}}}
running = set()
pause_after_part = set()
guard = threading.RLock()
session = uid()


class Settings(BaseModel):
    api_key: SecretStr | None = None
    model: str = Field(default="", max_length=128)


class Send(BaseModel):
    package_id: str = Field(min_length=1, max_length=120, pattern=r"^[\w-]+$")
    role: Literal["full", "special"] = "full"
    model: str = Field(default="", max_length=128)
    job_id: str = Field(default="",max_length=120)


class GenerationLimit(HTTPException):
    def __init__(self):
        super().__init__(502, "本批素材或回稿超过 Gemini 上限。可缩小场景切片后续跑。")


class IncompleteGeneration(HTTPException):
    def __init__(self):
        super().__init__(502, "Gemini 没有返回完整回稿。")


class UpstreamError(HTTPException):
    def __init__(self, upstream_status, detail):
        super().__init__(502, detail)
        self.upstream_status = upstream_status


def config():
    path = data_dir() / ".studio-gemini.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or dotenv_values(studio_mt.ROOT / ".env").get("GEMINI_API_KEY")
    return saved, key


def selected_model(value):
    if not re.fullmatch(MODEL_RE, value or ""):
        raise HTTPException(422, "请选择能接收音视频的 Gemini 模型。")
    return value


def credential():
    cfg, env = config()
    if cfg.get("secret"):
        return studio_mt.dpapi(base64.b64decode(cfg["secret"]), False).decode()
    if env:
        return env
    raise HTTPException(422, "请先配置 Gemini Developer API Key。")


@router.get("/gemini/settings")
def settings():
    cfg, env = config()
    return {"configured": bool(cfg.get("secret") or env), "model": cfg.get("model") or DEFAULT_MODEL,
            "can_store_key": os.name == "nt", "models": [
                {"id": model, "label": label, "description": description, "recommended": model == DEFAULT_MODEL}
                for model, label, description in MODEL_PRESETS
            ]}


@router.put("/gemini/settings")
def set_settings(body: Settings):
    with guard:
        cfg, _ = config()
        if body.model:
            cfg["model"] = selected_model(body.model.strip())
        if body.api_key and body.api_key.get_secret_value().strip():
            if os.name != "nt":
                raise HTTPException(422, "请在服务进程设置 GEMINI_API_KEY。")
            key = body.api_key.get_secret_value().strip()
            if len(key) > 1024 or any(char.isspace() for char in key):
                raise HTTPException(422, "API Key 格式无效。")
            cfg["secret"] = base64.b64encode(studio_mt.dpapi(key.encode(), True)).decode()
        with tempfile.NamedTemporaryFile(mode="w", dir=data_dir(), delete=False, encoding="utf-8") as tmp:
            json.dump(cfg, tmp)
        os.replace(tmp.name, data_dir()/".studio-gemini.json")
    return settings()


def checked(response):
    if not response.is_success:
        detail = {400: "请求格式、素材或模型不适用", 401: "密钥无效", 403: "密钥或账号权限不足",
                  404: "模型或文件不存在", 429: "配额不足或限流"}.get(response.status_code, "服务请求未完成")
        raise UpstreamError(response.status_code, f"Gemini HTTP {response.status_code}，{detail}。")
    return response


@router.post("/gemini/settings/test")
def check_connection():
    model = selected_model(settings()["model"])
    key = credential()
    try:
        response = httpx.get(BASE + "/v1beta/models/" + model, headers={"x-goog-api-key": key}, timeout=12)
        if response.status_code == 400 and any(item.get("reason") == "API_KEY_INVALID"
                                                for item in response.json().get("error", {}).get("details", [])):
            raise HTTPException(502, "Google 拒绝了此 Gemini API Key。")
        info = checked(response).json()
        if "generateContent" not in info.get("supportedGenerationMethods", []):
            raise HTTPException(422, "该模型不支持内容生成，请选择一个音画模型。")
    except (httpx.RequestError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(502, "无法读取 Google 模型信息，请检查网络后重试。") from exc
    return {"model": model, "message": "Gemini Key 已通过验证，所选模型可查询。生成额度需以实际调用为准。"}


@router.get("/gemini/models")
def list_models():
    names = []
    token = None
    try:
        with httpx.Client(timeout=30) as client:
            while True:
                params = {"pageSize": 100}
                if token:
                    params["pageToken"] = token
                data = checked(client.get(BASE+"/v1beta/models", params=params, headers={"x-goog-api-key": credential()})).json()
                for model in data.get("models", []):
                    name = model.get("name", "").removeprefix("models/")
                    if name.startswith("gemini-") and "generateContent" in model.get("supportedGenerationMethods", []):
                        names.append(name)
                token = data.get("nextPageToken")
                if not token:
                    break
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "无法读取 Gemini 模型列表。") from exc
    return {"models": sorted(set(names))}


def media_ref(client, key, path, label, raw, cleanup):
    size = len(raw)
    mime = MIME[path.suffix.lower()]
    initial = checked(client.post(BASE+"/upload/v1beta/files", headers={
        "x-goog-api-key": key, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime},
        json={"file": {"display_name": label}}))
    dest = initial.headers.get("X-Goog-Upload-URL", "")
    parsed = urlsplit(dest)
    if parsed.scheme != "https" or parsed.hostname != HOST or parsed.username or parsed.password:
        raise HTTPException(502, "Gemini 返回了无效的上传地址。")
    done = checked(client.post(dest, headers={"X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize",
                                            "Content-Length": str(size)}, content=raw)).json()["file"]
    name = done.get("name", "")
    if not re.fullmatch(r"files/[a-z0-9-]{1,40}", name):
        raise HTTPException(502, "Gemini 未返回可核对的文件标识。")
    cleanup.append(name)
    for attempt in range(90):
        state = done.get("state")
        if state == "ACTIVE" and done.get("uri"):
            return {"fileData": {"mimeType": mime, "fileUri": done["uri"]}}
        if state != "PROCESSING":
            break
        time.sleep(2)
        done = checked(client.get(BASE+"/v1beta/"+name, headers={"x-goog-api-key": key})).json()
    raise HTTPException(502, "Gemini 未完成媒体处理，可稍后续跑此段。")


def api_prompt(part):
    return (part["prompt"] + "\n直连交付采用结构化 JSON 的 rows 数组，使用本次请求规定的字段名。"
            "screen 填写原字在画面中的位置。C/D 级须注明疑点和可支持的直译，完全辨不出时注明无法直译。")


def generate_json(client, model, key, parts, schema, *, instructions=""):
    request = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {
        "responseMimeType": "application/json", "responseJsonSchema": schema}}
    if instructions:
        request["systemInstruction"] = {"parts": [{"text": instructions}]}
    response = client.post(BASE+"/v1beta/models/"+model+":generateContent",
                           headers={"x-goog-api-key": key}, json=request)
    if response.status_code == 413 or (response.status_code == 400 and generation_size_error(response)):
        raise GenerationLimit()
    candidates = checked(response).json().get("candidates", [])
    if candidates and candidates[0].get("finishReason") == "MAX_TOKENS":
        raise GenerationLimit()
    if not candidates or candidates[0].get("finishReason") != "STOP":
        raise IncompleteGeneration()
    return "".join(p.get("text", "") for p in candidates[0].get("content", {}).get("parts", []) if not p.get("thought"))


def run_part(part, model, key):
    cleanup = []
    parts = [{"text": api_prompt(part)}]
    with httpx.Client(timeout=httpx.Timeout(300, connect=20)) as client:
        try:
            for path in part["files"]:
                label = part.get("labels", {}).get(str(path), path.name)
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != part["hashes"][str(path)]:
                    raise HTTPException(409, "已核对的交接文件发生变化，请重新检查发送清单。")
                if path.suffix.lower() in MIME:
                    parts.extend([{"text": label}, media_ref(client, key, path, label, raw, cleanup)])
                else:
                    parts.append({"text": label + "\n" + raw.decode("utf-8-sig")})
            return generate_json(client, model, key, parts, RESPONSE_SCHEMA)
        finally:
            for name in cleanup:
                try:
                    client.delete(BASE+"/v1beta/"+name, headers={"x-goog-api-key": key}, timeout=8)
                except httpx.HTTPError:
                    pass


def generation_size_error(response):
    try:
        message = str(response.json().get("error", {}).get("message", "")).lower()
    except (ValueError, AttributeError):
        return False
    return bool(re.search(r"(input token count|context length|number of (?:videos|files|media parts))"
                          r".{0,80}(exceed|too (?:high|long)|maximum)|"
                          r"too many (?:videos|audio files|files|media parts)|"
                          r"(?:schema|constraint).{0,80}(?:too complex|too many states|exceeds?.{0,30}limit)", message))


def inputs(pid, package_id, role):
    if role == "special":
        from .studio_export import special_api_inputs
        parts = special_api_inputs(pid, package_id)
        for part in parts:
            part["hashes"] = {str(p): v4.file_hash(p) for p in part["files"]}
            part["prompt"] += "\n按以下表头返回 TSV。仅填写原片绝对时码，类别 dialogue/song/screen，置信度 A/B/C/D。\n" + "\t".join(v4.HEADER)
        return parts
    if not re.fullmatch(r"[0-9a-f]{24}", package_id):
        raise HTTPException(404, "交接包编号无效。")
    folder = package.package_root(pid)/package_id
    files = package.verified_files(folder, package_id, data_dir()/"projects"/pid/"gemini-audio-cache", False)
    if not files:
        raise HTTPException(409, "交接包缺失或文件被修改，请重建或选择原版本。")
    manifest = json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
    current = read_project(pid)
    source, rows = package.media_and_rows(current)
    if (manifest.get("source_snapshot") and manifest["source_snapshot"] != package.source_snapshot(source, rows)
            or manifest["media_sha256"] != source["sha256"] or manifest["audio_track"] != source["selected_audio_track"]):
        raise HTTPException(409, "原片、音轨或话轮已经变更，请重新导出交接包。")
    official_snapshot = manifest.get("official_thai_snapshot", "")
    v4.check_official_snapshot(current, official_snapshot)
    stated_origin = manifest["chapters"][0].get("thai_origin")
    if stated_origin and stated_origin != package.working_thai_origin(current):
        raise HTTPException(409, "泰文工作稿的字幕出处已经变化，请重新出包。")
    results = []
    for item in manifest["chapters"]:
        code = item["code"]
        names = [n for n in files if n.startswith((code+"/", "context/", "voice_refs/")) and not n.endswith("_提示词.txt")]
        prompt = (folder/code/(code+"_提示词.txt")).read_text(encoding="utf-8-sig")
        if manifest["format_version"] < 4:
            prompt += "\n请用原片绝对时码 HH:MM:SS,mmm 返回 UTF-8 TSV。\n" + "\t".join(v4.HEADER)
        cues = [c for c in item["cues"] if c["owned"]]
        results.append({"code": code, "start_ms": item["start_ms"], "end_ms": item["end_ms"],
                        "clip_start_ms": item["clip_start_ms"], "clip_end_ms": item["clip_end_ms"],
                        "prompt": prompt, "official_thai_snapshot": official_snapshot,
                        "official_draft": stated_origin == "official",
                        "thai_origin": item.get("thai_origin"), "episode_note": manifest.get("options", {}).get("episode_note", ""),
                        "cues": cues, "official_rows": item.get("official_thai_rows", 0),
                        "screen_count": len(item.get("screen_observations", ())),
                        "has_thai": any(c["source_text"] for c in cues),
                        "files": [folder/n for n in names], "labels": {str(folder/n): n for n in names},
                        "hashes": {str(folder/n): (manifest["files"][n] if "files" in manifest else v4.file_hash(folder/n)) for n in names}})
    return results


def request_for(chapters, batch, role):
    if role == "special":
        return batch[0]
    files = list(dict.fromkeys(path for chapter in batch for path in chapter["files"]))
    return {"code": batch[0]["code"] if len(batch) == 1 else f"{batch[0]['code']}–{batch[-1]['code']}",
            "start_ms": batch[0]["start_ms"], "end_ms": batch[-1]["end_ms"],
            "prompt": v4.full_film_prompt(chapters, batch), "files": files,
            "labels": {key: val for chapter in batch for key, val in chapter.get("labels", {}).items()},
            "hashes": {key: val for chapter in batch for key, val in chapter.get("hashes", {}).items()}}


def asset_tokens(chapter, path):
    suffix = path.suffix.lower()
    if suffix not in MIME:
        return path.stat().st_size // 2 + 20
    seconds = (chapter.get("clip_end_ms", chapter["end_ms"]) - chapter.get("clip_start_ms", chapter["start_ms"])) / 1000
    if suffix == ".mp4":
        return 120 * seconds
    if suffix in (".wav", ".flac"):
        name = chapter.get("labels", {}).get(str(path), "")
        if name.startswith("voice_refs/"):
            seconds = 6
        return 32 * seconds
    return 1100


def plan_batches(chapters, completed, role):
    pending = [part for part in chapters if part["code"] not in completed]
    if role == "special":
        return [[part] for part in pending]
    batches, current, seen = [], [], set()
    input_tokens = output_tokens = 0
    overhead = 8192 + 100 * len(chapters)
    for chapter in pending:
        assets = {path: asset_tokens(chapter, path) for path in chapter["files"]}
        added = sum(amount for path, amount in assets.items() if path not in seen)
        # Allow for newly heard turns, short screen text, and per-row evidence in addition to the Thai draft.
        count = max(len(chapter.get("cues", ())), chapter.get("official_rows", 0),
                    (chapter["end_ms"] - chapter["start_ms"]) // 4000)
        output = 128 * (count + chapter.get("screen_count", 0))
        if current and (input_tokens + added + output_tokens + output + overhead > CONTEXT_WINDOW
                        or output_tokens + output > OUTPUT_LIMIT - 8192):
            batches.append(current)
            current, seen = [], set()
            input_tokens = output_tokens = 0
            added = sum(assets.values())
        current.append(chapter)
        seen.update(assets)
        input_tokens += added
        output_tokens += output
    if current:
        batches.append(current)
    return batches


def response_rows(text):
    try:
        rows = json.loads(text)["rows"]
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, "该段回稿不符合约定的 JSON 格式。") from exc
    if not isinstance(rows, list) or len(rows)>5000:
        raise HTTPException(422, "回稿条数无效。")
    return rows


def receive(text, part):
    return receive_rows(response_rows(text), part)


def receive_rows(rows, part):
    if not rows and part.get("has_thai"):
        raise HTTPException(422, "回稿缺失本段已记录的发言或条数无效。")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        if not isinstance(row, dict) or set(row)!=set(FIELDS) or any(not isinstance(v, str) for v in row.values()):
            raise HTTPException(422, "回稿行字段有缺漏。")
        if not all(re.fullmatch(r"\d+:[0-5]\d:[0-5]\d[.,]\d{3}", row[k]) for k in ("原片起点", "原片终点")):
            raise HTTPException(422, "回稿须使用原片绝对时码 HH:MM:SS,mmm。")
        try:
            start, end = time_ms(row["原片起点"]), time_ms(row["原片终点"])
        except (ValueError, TypeError, HTTPException) as exc:
            raise HTTPException(422, "回稿的原片时码无效。") from exc
        if (start >= end or start < part.get("start_ms", 0) or end > part.get("end_ms", 2**53)
                or row["类别"] not in {"dialogue", "song", "screen"} or row["置信度"] not in {"A","B","C","D"}):
            raise HTTPException(422, "该段回稿包含越出负责区间的时码或无效类别/置信度。")
        low = row["置信度"] in {"C", "D"}
        if ((low and (not row["直译锚点"].strip() or not row["疑点与依据"].strip()))
                or (not low and (not row["简体中文"].strip() or not row["听校泰文"].strip()))
                or (row["类别"]=="screen" and not row["画面位置"].strip())):
            raise HTTPException(422, "回稿缺译、缺少疑点依据/直译锚点，或画面文字未标位置。")
        writer.writerow(row)
    return output.getvalue()


def receive_batch(text, batch):
    if len(batch) == 1:
        return {batch[0]["code"]: receive(text, batch[0])}
    owned = {part["code"]: [] for part in batch}
    for row in response_rows(text):
        try:
            start = time_ms(row["原片起点"])
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, "批量回稿的原片起点无效。") from exc
        part = next((p for p in batch if p["start_ms"] <= start < p["end_ms"]), None)
        if part is None:
            raise HTTPException(422, "批量回稿含有本批负责范围以外的时码。")
        owned[part["code"]].append(row)
    return {part["code"]: receive_rows(owned[part["code"]], part) for part in batch}


def database():
    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_gemini_api_jobs (
        pid TEXT NOT NULL, job_id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(pid,job_id))""")
    return conn


def persist(pid, job):
    with closing(database()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO studio_gemini_api_jobs VALUES (?,?,?)", (pid, job["job_id"], json.dumps(job, ensure_ascii=False)))


def load_job(pid, job_id):
    with closing(database()) as conn:
        row = conn.execute("SELECT data FROM studio_gemini_api_jobs WHERE pid=? AND job_id=?", (pid, job_id)).fetchone()
    if row is None:
        raise HTTPException(404, "未找到 Gemini 任务。")
    return json.loads(row[0])


def public(job):
    result = {k: v for k, v in job.items() if k not in {"outputs", "session", "rejected", "snapshot", "official_thai_snapshot", "bounds"}}
    result["rejected_parts"] = list(job.get("rejected", {}))
    result["completed"] = len(job["outputs"])
    result["parts"] = [{"code":code, "done":code in job["outputs"],
                        **job.get("origins",{}).get(code,{})} for code in job["codes"]]
    if job["status"] in {"queued", "running"} and job["session"] != session:
        result.update(status="paused", error="上次进程已中断，已保存的分段可继续使用。")
    return result


def assembled(job):
    rows = []
    for code in job["codes"]:
        parsed = csv.DictReader(io.StringIO(job["outputs"][code]), delimiter="\t")
        rows.extend(parsed)
    fields = list(dict.fromkeys([*v4.HEADER, *(k for row in rows for k in row)]))
    result = io.StringIO(newline="")
    writer = csv.DictWriter(result, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return result.getvalue().encode("utf-8-sig")


def finish(pid,job):
    from .studio_review_diff import import_translation
    labels = list(dict.fromkeys(
        job.get("origins",{}).get(code,{}).get("model") or job.get("model") or "Gemini 手动"
        for code in job["codes"]))
    receipt = import_translation(pid, assembled(job), " / ".join(labels), job["package_id"],
                                 role="special" if job["role"] == "special" else "gemini",
                                 expected_snapshot=job.get("snapshot", ""),
                                 expected_official_snapshot=job.get("official_thai_snapshot", ""),
                                 expected_official_draft=job.get("official_draft", False))
    job.update(status="complete", review_id=receipt.get("result", {}).get("id"), current="",error="")


def work(pid, job_id):
    job = load_job(pid, job_id)
    try:
        job.update(status="running", error="")
        persist(pid, job)
        chapters = inputs(pid, job["package_id"], job["role"])
        if job["codes"] != [p["code"] for p in chapters]:
            raise HTTPException(409, "素材清单已变化，请重新生成任务。")
        key = credential() if len(job["outputs"]) < job["total"] else ""
        batches = deque(plan_batches(chapters, job["outputs"], job["role"]))
        while batches:
            with guard:
                if (pid, job_id) in pause_after_part:
                    job.update(status="paused", current="", error="已保存完成批次，可手动补稿或继续直连。")
                    return
            batch = batches.popleft()
            request = request_for(chapters, batch, job["role"])
            job["current"] = request["code"]
            persist(pid, job)
            if job.get("official_thai_snapshot") or job.get("official_draft"):
                current = read_project(pid)
                v4.check_official_snapshot(current, job.get("official_thai_snapshot"))
                if job.get("official_draft"):
                    package.check_official_draft(current)
            try:
                response = run_part(request, job["model"], key)
            except GenerationLimit:
                if len(batch) == 1:
                    raise
                middle = len(batch) // 2
                batches.appendleft(batch[middle:])
                batches.appendleft(batch[:middle])
                continue
            try:
                outputs = receive_batch(response, batch)
            except HTTPException:
                job.setdefault("rejected", {})[request["code"]] = response[:500000]
                raise
            job["outputs"].update(outputs)
            for code in outputs:
                job.setdefault("origins", {})[code] = {"mode": "api", "model": job["model"]}
            for code in list(job.get("rejected", {})):
                ends = code.split("–", 1)
                if all(end in job["outputs"] for end in ends):
                    job["rejected"].pop(code)
            persist(pid, job)
        finish(pid,job)
    except HTTPException as exc:
        job.update(status="failed", error=str(exc.detail)[:300])
    except (httpx.HTTPError, OSError, KeyError, ValueError, RuntimeError, TypeError):
        job.update(status="failed", error="请求或回稿处理失败；可以续跑未完成部分。")
    finally:
        with guard:
            persist(pid, job)
            running.discard((pid, job_id))
            pause_after_part.discard((pid, job_id))


def launch(pid, job):
    with guard:
        if (pid, job["job_id"]) in running or job["status"] == "complete":
            return public(job)
        job.update(session=session, status="queued", error="")
        persist(pid, job)
        running.add((pid, job["job_id"]))
        threading.Thread(target=work, args=(pid, job["job_id"]), daemon=True, name="gemini-handoff").start()
    return public(job)


@router.post("/projects/{pid}/gemini/api/preview")
def preview(pid: str, body: Send):
    chapters = inputs(pid, body.package_id, body.role)
    completed = {}
    try:
        job=load_job(pid,body.job_id or identity(body))
    except HTTPException as exc:
        if body.job_id or exc.status_code!=404:
            raise
    else:
        if job["package_id"]!=body.package_id or job["role"]!=body.role:
            raise HTTPException(409,"选择的运行与本次素材包不符。")
        completed = job["outputs"]
    parts = []
    for batch in plan_batches(chapters, completed, body.role):
        request = request_for(chapters, batch, body.role)
        parts.append({"code": request["code"], "chapters": [part["code"] for part in batch],
                      "files": [{"name": request.get("labels", {}).get(str(p), p.name),
                                 "bytes": p.stat().st_size} for p in request["files"]],
                      "prompt": api_prompt(request)})
    return {"parts": parts}


def identity(body):
    return hashlib.sha256(json.dumps([body.package_id,body.role]).encode()).hexdigest()[:24]


def prepare(pid,body):
    from .studio_review_diff import source_signature
    snapshot = source_signature(read_project(pid))
    chapters = inputs(pid, body.package_id, body.role)
    job_id = identity(body)
    with guard:
        try:
            existing = load_job(pid, job_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            return existing
        bounds = {p["code"]:{k:p[k] for k in ("start_ms","end_ms","clip_start_ms","target_start_ms","target_end_ms","has_thai") if k in p} for p in chapters}
        job = {"job_id": job_id, "package_id": body.package_id, "role": body.role, "model": body.model, "outputs": {},
               "codes": [p["code"] for p in chapters], "total": len(chapters), "created_at": now(),
               "snapshot": snapshot, "current": "", "session":session, "status": "collecting", "bounds":bounds, "origins":{}, "error":""}
        if chapters and chapters[0].get("official_thai_snapshot"):
            job["official_thai_snapshot"] = chapters[0]["official_thai_snapshot"]
        if chapters and chapters[0].get("official_draft"):
            job["official_draft"] = True
        persist(pid,job)
        return job


def start_remote(pid,job,model=""):
    if (pid,job["job_id"]) in running or job["status"]=="complete":
        return public(job)
    if len(job["outputs"]) < job["total"]:
        job["model"] = selected_model(model or job.get("model") or settings()["model"])
        credential()
    return launch(pid,job)


@router.post("/projects/{pid}/gemini/api/jobs/manual")
def open_manual(pid: str, body: Send):
    return public(prepare(pid,body))


@router.post("/projects/{pid}/gemini/api/jobs")
def send(pid: str, body: Send):
    job = prepare(pid,body)
    with guard:
        return start_remote(pid,load_job(pid,job["job_id"]),body.model)


@router.get("/projects/{pid}/gemini/api/jobs")
def jobs(pid: str):
    read_project(pid)
    with closing(database()) as conn:
        values = conn.execute("SELECT data FROM studio_gemini_api_jobs WHERE pid=? ORDER BY rowid DESC", (pid,))
        return {"jobs": [public(json.loads(row[0])) for row in values]}


@router.get("/projects/{pid}/gemini/api/jobs/{job_id}")
def job_detail(pid: str, job_id: str):
    return public(load_job(pid, job_id))


@router.post("/projects/{pid}/gemini/api/jobs/{job_id}/resume")
def resume(pid: str, job_id: str, model: str = ""):
    with guard:
        return start_remote(pid, load_job(pid, job_id),model)


@router.post("/projects/{pid}/gemini/api/jobs/{job_id}/pause")
def pause(pid:str, job_id:str):
    with guard:
        job=load_job(pid,job_id)
        if (pid,job_id) in running:
            pause_after_part.add((pid,job_id))
        return public(job)


def manual_tsv(raw, filename, timebase, part):
    from .studio_review_diff import HEADERS, parse_rows
    if not filename.lower().endswith((".srt",".tsv")):
        raise HTTPException(422,"请选择本站 TSV 或 SRT 分段回稿。")
    if timebase=="local" and "clip_start_ms" not in part:
        raise HTTPException(422,"此包缺少片内零点，请使用原片时码。")
    offset=part["clip_start_ms"] if timebase=="local" else 0
    writer_buffer=io.StringIO(newline="")
    writer=csv.DictWriter(writer_buffer,fieldnames=list(HEADERS.values()),delimiter="\t",lineterminator="\n")
    writer.writeheader()
    # A header-only TSV explicitly represents a checked interval with no source speech.
    if (not part.get("has_thai",True) and filename.lower().endswith(".tsv") and
            raw.decode("utf-8-sig",errors="replace").strip(" \r\n")== "\t".join(FIELDS)):
        return writer_buffer.getvalue()
    for r in parse_rows(raw,filename):
        start,end=r["start_ms"]+offset,r["end_ms"]+offset
        if not part.get("start_ms",0)<=start<end<=part.get("end_ms",2**53):
            raise HTTPException(422,"文件包含超过该段负责区间的时码，请核对片号和时基。")
        if "target_start_ms" in part and (end<=part["target_start_ms"] or start>=part["target_end_ms"]):
            raise HTTPException(422,"答复落在余量中，请核对特别审查目标时刻。")
        r.update(start_ms=timestamp(start,"srt"),end_ms=timestamp(end,"srt"))
        writer.writerow({label:r.get(k,"") for k,label in HEADERS.items()})
    return writer_buffer.getvalue()


def accept_part(pid, job_id, code, raw, filename, timebase, model):
    from .studio_review_diff import source_signature
    with guard:
        job=load_job(pid,job_id)
        if (pid,job_id) in running:
            raise HTTPException(409,"直连正在处理；可在当前段结束后暂停，再补入手动回稿。")
        if code not in job["codes"]:
            raise HTTPException(404,"此运行没有该片号。")
        if job.get("snapshot") or job.get("official_thai_snapshot"):
            current = read_project(pid)
            if job.get("snapshot") and source_signature(current)!=job["snapshot"]:
                raise HTTPException(409,"原片、泰文或人物已变化，请核对原运行版本。")
            v4.check_official_snapshot(current, job.get("official_thai_snapshot"))
            if job.get("official_draft"):
                package.check_official_draft(current)
        bounds=job.get("bounds",{}).get(code)
        if bounds is None:
            bounds=next(p for p in inputs(pid,job["package_id"],job["role"]) if p["code"]==code)
        text=manual_tsv(raw,filename,timebase,bounds)
        if code in job["outputs"]:
            if job["outputs"][code]==text:
                return public(job)
            raise HTTPException(409,"该段已有封存回稿。可下载已有版本，整片修订另存回稿版本。")
        job["outputs"][code]=text
        job.setdefault("origins",{})[code]={"mode":"manual","model":model.strip() or "Gemini 手动"}
        job.get("rejected",{}).pop(code,None)
        job.update(status="collecting",error="",current="")
        persist(pid,job)
        return public(job)


@router.post("/projects/{pid}/gemini/api/jobs/{job_id}/parts/{code}")
async def upload_part(pid:str, job_id:str, code:str, file:UploadFile=File(...),
                      timebase:Literal["original","local"]=Form("original"), model:str=Form("",max_length=128)):
    from .studio_review_diff import MAX_UPLOAD
    return accept_part(pid,job_id,code,await file.read(MAX_UPLOAD+1),file.filename or "",timebase,model)


@router.get("/projects/{pid}/gemini/api/jobs/{job_id}/parts/{code}")
def download_part(pid:str,job_id:str,code:str):
    job=load_job(pid,job_id)
    if code not in job["outputs"]:
        raise HTTPException(404,"该段仍未收到回稿。")
    return Response(job["outputs"][code].encode("utf-8-sig"),media_type="text/tab-separated-values",
                    headers={"Content-Disposition":f'attachment; filename="{code}.tsv"'})


@router.post("/projects/{pid}/gemini/api/jobs/{job_id}/assemble")
def assemble(pid:str,job_id:str):
    with guard:
        job=load_job(pid,job_id)
        if (pid,job_id) in running or len(job["outputs"])!=job["total"]:
            raise HTTPException(409,"请等待或补齐全部分段后合并。")
        if job["status"]!="complete":
            finish(pid,job)
            persist(pid,job)
        return public(job)


@router.get("/projects/{pid}/gemini/api/jobs/{job_id}/tsv")
def get_tsv(pid: str, job_id: str):
    job = load_job(pid, job_id)
    if len(job["outputs"]) != job["total"]:
        raise HTTPException(409, "仍有分段未完成。")
    return Response(assembled(job), media_type="text/tab-separated-values",
                    headers={"Content-Disposition": 'attachment; filename="gemini-review.tsv"'})


@router.get("/projects/{pid}/gemini/api/jobs/{job_id}/rejected/{code}")
def rejected(pid: str, job_id: str, code: str):
    raw = load_job(pid,job_id).get("rejected", {}).get(code)
    if raw is None:
        raise HTTPException(404, "没有待修正的本段回稿。")
    return Response(raw, media_type="text/plain", headers={"Content-Disposition": 'attachment; filename="raw-response.txt"'})

