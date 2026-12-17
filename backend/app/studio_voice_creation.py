"""Offline Seed-VC conversion of authorized spoken clips, isolated from subtitle projects."""
from __future__ import annotations

from contextlib import closing
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import wave

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from . import studio_voices
from .platform_runtime import WorkerAlreadyRunning, worker_lock


router = APIRouter(prefix="/api/studio/voice-creation")
ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime/seed-vc"
PYTHON = ROOT / ".runtime/seed-vc-python/Scripts/python.exe"
CLI = ROOT / "scripts/studio_seed_vc.py"
RATE = 22050
FILE_LIMIT = 20 * 1024 * 1024
MIN_FREE_MB = 4000
FORMATS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".aac": "aac",
           ".m4a": "mov", ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg", ".webm": "matroska"}
BUSY = "已有一段对白正在转换，请稍后再试。"
_lock = threading.Lock()


def _gpu():
    try:
        result = subprocess.run([
            "nvidia-smi", "--id=0", "--query-gpu=name,memory.free,memory.total",
            "--format=csv,noheader,nounits",
        ], capture_output=True, check=True, timeout=5)
        name, free, total = result.stdout.decode().strip().rsplit(",", 2)
        if name and 0 <= int(free) <= int(total):
            return name.strip(), int(free), int(total)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return "", None, None


def _status():
    gpu, free, total = _gpu()
    model, reason = "Seed-VC", ""
    try:
        ready = json.loads((RUNTIME / "ready.json").read_text(encoding="utf-8-sig"))
        if not isinstance(ready, dict) or not isinstance(ready.get("model"), str) or not ready["model"].strip():
            raise ValueError("Missing Seed-VC model")
        model = ready["model"].strip()
    except (OSError, ValueError):
        reason = "本机 Seed-VC 尚未部署完成，请先安装并验证模型。"
    if not reason:
        if not (PYTHON.is_file() and CLI.is_file()):
            reason = "找不到本机 Seed-VC 独立环境或转换脚本，请检查部署。"
        elif not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            reason = "请先安装 FFmpeg 和 FFprobe，或检查 Studio 启动环境。"
        elif free is None:
            reason = "无法读取 NVIDIA 显存信息，暂不启动转换。请检查显卡驱动。"
        elif free < MIN_FREE_MB:
            reason = f"本机可用显存为 {free} MiB，转换前请至少留出 {MIN_FREE_MB} MiB。"
    return dict(ready=not reason, model=model, gpu=gpu, free_mb=free, total_mb=total,
                busy=_lock.locked(), reason=reason)


@router.get("/status")
def status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    state = _status()
    if not state["busy"] and (RUNTIME / "convert.lock").exists():
        try:
            with worker_lock(RUNTIME / "convert.lock"):
                pass
        except WorkerAlreadyRunning:
            state["busy"] = True
    return state


async def _form(request):
    if request.headers.get("content-type", "").split(";")[0].lower() != "multipart/form-data":
        raise HTTPException(415, "请上传本机对白录音。")

    async def limited():
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 2 * FILE_LIMIT + 65536:
                raise MultiPartException("upload limit")
            yield chunk

    try:
        return await MultiPartParser(request.headers, limited(), max_files=2, max_fields=3,
                                     max_part_size=1024).parse()
    except MultiPartException as exc:
        if exc.message == "upload limit":
            raise HTTPException(413, "每个音频文件最大 20 MiB。") from exc
        raise HTTPException(422, "请检查上传字段，每次只转换一段对白。") from exc
    except ValueError as exc:
        raise HTTPException(422, "无法读取上传表单。") from exc


def _upload_format(upload):
    if not isinstance(upload, UploadFile):
        raise HTTPException(422, "请选择本机录音文件。")
    fmt = FORMATS.get(Path(upload.filename or "").suffix.lower())
    if not fmt:
        raise HTTPException(415, "请选择 WAV、MP3、M4A、AAC、FLAC、OGG、Opus 或 WebM 音频。")
    if upload.size is None or upload.size > FILE_LIMIT:
        raise HTTPException(413, "每个音频文件最大 20 MiB。")
    if not upload.size:
        raise HTTPException(422, "录音文件为空。")
    return fmt


def _write_wav(target, pcm, rate):
    with wave.open(target, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)


def _prepare(folder, role, upload, sample_id=None):
    raw, target = folder / (role + ".input"), folder / (role + ".wav")
    if sample_id:
        with closing(studio_voices.library()) as conn:
            row = conn.execute("SELECT pcm FROM studio_voice_samples WHERE id=?", (sample_id,)).fetchone()
        if not row:
            raise HTTPException(404, "该参考声音已移除，请重新选择。")
        pcm = row[0]
        if not 2 * 32000 <= len(pcm) <= 30 * 32000 or len(pcm) % 2:
            raise HTTPException(422, "样本库录音无效，请选择 2 至 30 秒的参考声音。")
        _write_wav(str(raw), pcm, 16000)
        fmt = "wav"
    else:
        fmt = _upload_format(upload)
        with raw.open("wb") as file:
            shutil.copyfileobj(upload.file, file)
    # Never pass a client filename, container script, or external URL to FFmpeg.
    options = ["-v", "error", "-max_alloc", "134217728", "-protocol_whitelist", "file",
               "-f", fmt, "-i", str(raw)]
    try:
        info = subprocess.run(["ffprobe", *options, "-show_entries",
                               "stream=codec_type:stream_disposition=attached_pic", "-of", "json"],
                              check=True, capture_output=True, timeout=12)
        streams = json.loads(info.stdout)["streams"]
        if [s["codec_type"] for s in streams if not s.get("disposition", {}).get("attached_pic")] != ["audio"]:
            raise HTTPException(422, "请选择只有一条音轨的录音文件，不能包含视频。")
        # Decode one extra second to detect an overlong file, even without container duration.
        decoded = subprocess.run(["ffmpeg", "-nostdin", "-xerror", *options, "-map", "0:a:0",
                                  "-af", "asetpts=N/SR/TB", "-t", "31", "-ac", "1", "-ar", str(RATE),
                                  "-f", "s16le", "pipe:1"],
                                 capture_output=True, check=True, timeout=25).stdout
    except (ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "无法读取录音，请核对格式和文件完整性。") from exc
    minimum, label = (1, "原对白") if role == "source" else (2, "参考声音")
    if not minimum * RATE * 2 <= len(decoded) <= 30 * RATE * 2:
        raise HTTPException(422, f"{label}时长须在 {minimum} 至 30 秒之间。")
    if not any(decoded):
        raise HTTPException(422, f"{label}是静音，请使用清晰的单人对白。")
    _write_wav(str(target), decoded, RATE)
    return target


def _infer(source, reference, output, steps):
    command = [str(PYTHON), "-X", "utf8", str(CLI), "--source", str(source),
               "--reference", str(reference), "--output", str(output), "--steps", steps]
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    try:
        subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=240, check=True)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "本机转换超过 240 秒，请缩短对白或降低步数。") from exc
    except subprocess.CalledProcessError as exc:
        raise HTTPException(503, "本机 Seed-VC 转换失败，请检查模型文件、显存和输入录音。") from exc
    try:
        with wave.open(str(output), "rb") as audio:
            frames = audio.getnframes()
            if ((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE)
                    or not 0 < frames <= 31 * RATE):
                raise ValueError("Unexpected output format")
            pcm = audio.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError("Truncated WAV")
    except (wave.Error, OSError, EOFError, ValueError) as exc:
        raise HTTPException(500, "没有收到完整的 WAV 录音，请重试。") from exc
    result = io.BytesIO()
    _write_wav(result, pcm, RATE)
    return result.getvalue()


def _convert(source, reference, sample_id, steps):
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, BUSY)
    try:
        state = _status()
        if not state["ready"]:
            raise HTTPException(503, state["reason"])
        with worker_lock(RUNTIME / "convert.lock"), tempfile.TemporaryDirectory(prefix="studio-seed-vc-") as tmp:
            folder = Path(tmp)
            a = _prepare(folder, "source", source)
            b = _prepare(folder, "reference", reference, sample_id)
            return _infer(a, b, folder / "output.wav", steps)
    except WorkerAlreadyRunning as exc:
        raise HTTPException(409, BUSY) from exc
    except OSError as exc:
        raise HTTPException(503, "本机声音环境不可用，请检查工具和临时目录。") from exc
    finally:
        _lock.release()


@router.post("/convert")
async def convert(request: Request):
    form = await _form(request)
    try:
        fields = {"source", "reference", "sample_id", "steps", "authorized"}
        if set(form) - fields or any(len(form.getlist(key)) != 1 for key in form):
            raise HTTPException(422, "请移除多余或重复的表单字段。")
        if form.get("authorized") != "true":
            raise HTTPException(422, "请先确认已获授权，且仅转换非音乐对白。")
        source, reference = form.get("source"), form.get("reference")
        sample_id, steps = form.get("sample_id", ""), form.get("steps", "20")
        if steps not in ("10", "20", "30"):
            raise HTTPException(422, "转换步数只能为 10、20 或 30。")
        if not isinstance(sample_id, str) or (sample_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sample_id)):
            raise HTTPException(422, "参考声音编号无效，请重新选择。")
        if bool(sample_id) == (reference is not None):
            raise HTTPException(422, "请从样本库和上传录音中任选一种参考声音。")
        _upload_format(source)
        if reference is not None:
            _upload_format(reference)
        wav = await run_in_threadpool(_convert, source, reference, sample_id, steps)
    finally:
        await form.close()
    return Response(wav, media_type="audio/wav", headers={
        "Content-Disposition": 'attachment; filename="seed-vc-dialogue.wav"', "Cache-Control": "no-store",
    })
