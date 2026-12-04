"""Local Studio source library, clip preparation and reviewed translation handoff."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Literal
from urllib.parse import parse_qs, urlsplit
import zipfile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import asr, media, studio_audio, studio_source_captions as captions
from .store import awaiting_archive_analysis, connect, create_project, data_dir, now, read_project, uid
from .studio_official_refs import official_thai
from .subtitles import live_segments, new_segment, refresh_risks, serialize

router = APIRouter(prefix="/api/studio")
ROOT = studio_audio.ROOT


def database():
    conn = connect()
    conn.execute("CREATE TABLE IF NOT EXISTS studio_sources (id TEXT PRIMARY KEY, created TEXT, status TEXT, document TEXT)")
    return conn


def save_source(conn, record):
    conn.execute("INSERT OR REPLACE INTO studio_sources VALUES (?,?,?,?)",
                 (record["id"], record["created"], record["status"], json.dumps(record, ensure_ascii=False)))


def public(record):
    return {k: v for k, v in record.items() if not k.startswith("_")}


def source(sid):
    with closing(database()) as conn:
        row = conn.execute("SELECT document FROM studio_sources WHERE id=?", (sid,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到素材")
    return json.loads(row[0])


def ready(record, path, name, digest=None):
    details = media.probe(path)
    tracks = [s for s in details["streams"] if s["codec_type"] == "audio"]
    if not tracks or not details["duration_ms"]:
        raise HTTPException(422, "无法读取音轨或时长，请检查原片和 ffprobe")
    if not digest:
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
    record.update(name=name, status="ready", _path=str(path), sha256=digest, tracks=tracks,
                  duration_ms=details["duration_ms"], video=any(s["codec_type"] == "video" for s in details["streams"]),
                  caption_streams=[s for s in details["streams"] if s["codec_type"]=="subtitle"])


@router.get("/sources")
def sources():
    with closing(database()) as conn:
        return [public(json.loads(r[0])) for r in conn.execute("SELECT document FROM studio_sources ORDER BY created DESC")]


@router.post("/sources/local", status_code=201)
async def local(file: UploadFile = File(...)):
    from .main import save_upload
    record = dict(id=uid(), created=now(), origin="本机")
    directory = data_dir() / "studio-sources" / record["id"]
    try:
        path, digest = await save_upload(file, directory)
        ready(record, path, Path(file.filename or "素材").name, digest)
        with closing(database()) as conn, conn:
            save_source(conn, record)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return public(record)


class Download(BaseModel):
    url: str = Field(max_length=2000)


def provider(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        raise HTTPException(422, "链接格式无效")
    if parts.scheme == "https":
        if parts.netloc.lower() == "ch3plus.com" and re.fullmatch(r"/v/\d+/?", parts.path):
            return "CH3+"
        if parts.netloc.lower() == "youtu.be" and re.fullmatch(r"/[\w-]+/?", parts.path):
            return "YouTube"
        if parts.netloc.lower() in ("youtube.com", "www.youtube.com", "m.youtube.com") and (
            (parts.path == "/watch" and parse_qs(parts.query).get("v")) or re.fullmatch(r"/(?:shorts|live)/[\w-]+/?", parts.path)
        ):
            return "YouTube"
    raise HTTPException(422, "请粘贴 YouTube 单条视频链接或 https://ch3plus.com/v/数字")


@router.post("/sources/download", status_code=202)
def download(body: Download):
    url = body.url.strip()
    record = dict(id=uid(), origin=provider(url), created=now(), status="queued", name=url, _url=url)
    with closing(database()) as conn, conn:
        save_source(conn, record)
    return public(record)


def recover_downloads():
    with closing(database()) as conn, conn:
        for row in conn.execute("SELECT document FROM studio_sources WHERE status='running'").fetchall():
            record = json.loads(row[0])
            record.update(status="failed", error="上次下载中断，可以重新提交链接。")
            save_source(conn, record)


def run_download():
    with closing(database()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT document FROM studio_sources WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
        if not row:
            return False
        record = json.loads(row[0])
        record["status"] = "running"
        save_source(conn, record)
    archive = data_dir() / "studio-sources" / record["id"] / "archive"
    try:
        archive.mkdir(parents=True, exist_ok=True)
        channel = record["origin"] == "CH3+"
        python = ROOT / ".runtime/ch3-downloader/Scripts/python.exe" if channel else sys.executable
        if channel and not Path(python).is_file():
            raise ValueError("请先运行 ch3_download.cmd 安装浏览器依赖，再提交链接。")
        args = [str(python), "-X", "utf8", str(ROOT / "scripts" / ("ch3_download.py" if channel else "downloader.py"))]
        args.extend(["--output", str(archive), "--url", record["_url"]] if channel else [record["_url"]])
        env = dict(os.environ, YOUTUBE_DOWNLOAD_DIR=str(archive), STUDIO_CH3_LOGIN="1")
        subprocess.run(args, env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=6 * 3600)
        for manifest in archive.rglob("*.sources.json"):
            entry = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if entry.get("download", {}).get("status") != "completed":
                continue
            path = Path(entry["media"]["path"]).resolve()
            if path.is_relative_to(archive) and path.is_file():
                ready(record, path, path.name)
                record["title"] = path.parent.name
                record["folder"] = str(path.parent)
                break
        else:
            raise ValueError("下载未产生完整媒体。请检查网络、下载工具和该账号的观看权限，再重新提交。")
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, HTTPException) as exc:
        record.update(status="failed", error=str(getattr(exc, "detail", exc)))
    with closing(database()) as conn, conn:
        save_source(conn, record)
    return True


class Options(BaseModel):
    preprocessing: Literal["original", "vocals"] = "original"
    asr_model: Literal["whisper_th", "qwen", "qwen17", "typhoon", "qwen_audio31"] = "whisper_th"
    draft_provider: str = Field(default="off", max_length=105)
    diarizer: Literal["nemotron", "sherpa", "manual"] = "nemotron"
    separation: Literal["moss", "mix"] = "moss"
    audio_track: int = Field(ge=0)
    caption_ids: list[str] = Field(default_factory=list,max_length=100)


class OfficialEvidence(BaseModel):
    source_note: str = Field(min_length=1,max_length=1000)


class CaptionProject(BaseModel):
    primary_id: str = Field(min_length=1,max_length=128)
    caption_ids: list[str] = Field(default_factory=list,max_length=100)
    audio_track: int = Field(ge=0)


def caption_source(sid):
    record=source(sid)
    if record.get("status")!="ready":
        raise HTTPException(409,"素材尚未就绪。")
    return record


@router.get("/sources/{sid}/captions")
def source_captions(sid: str):
    record=caption_source(sid)
    captions.discover(record)
    streams=record.get("caption_streams")
    if streams is None:
        streams=[s for s in media.probe(Path(record["_path"]))["streams"] if s["codec_type"]=="subtitle"]
    return {"items":captions.items(record),"embedded":[
        {"index":s["index"],"language":captions.language_code(s.get("tags",{}).get("language")),
         "codec":s.get("codec_name"),"extractable":s.get("codec_name") in captions.TEXT_CODECS}
        for s in streams]}


@router.post("/sources/{sid}/embedded-captions/{index}",status_code=201)
def extract_caption(sid: str,index: int,language: str=Form(...)):
    record=caption_source(sid)
    path=Path(record["_path"])
    stream=next((s for s in media.probe(path)["streams"] if s["codec_type"]=="subtitle" and s["index"]==index),None)
    if not stream or stream.get("codec_name") not in captions.TEXT_CODECS:
        raise HTTPException(422,"此内封轨无法直接提取文字，请看原画核实或附入同版字幕文件。")
    with tempfile.TemporaryDirectory() as tmp:
        output=Path(tmp)/f"track-{index}.srt"
        encode(["-i",str(path),"-map",f"0:{index}","-c:s","srt","-map_metadata","-1"],output)
        if output.stat().st_size>captions.MAX_BYTES:
            raise HTTPException(413,"字幕超过 20 MiB。")
        captions.save(record,output.read_bytes(),output.name,captions.language_code(language),"unknown",
                      f"{record['name']} · 内封字幕 #{index}",f"内封轨 #{index}")
    return captions.items(record)


@router.post("/sources/{sid}/captions",status_code=201)
async def add_caption(sid: str, subtitle: UploadFile=File(...), language: str=Form(...),
                      source_type: Literal["human_import","official","platform_regular","platform_auto","auto_translation","unknown"]=Form("unknown"),
                      source_note: str=Form("",max_length=1000)):
    record=caption_source(sid)
    language=captions.language_code(language)
    if source_type=="official" and not source_note.strip():
        raise HTTPException(422,"请填写确认该同版字幕来自发布方的依据。")
    name=Path(subtitle.filename or "").name
    if not name.lower().endswith((".srt",".vtt")):
        raise HTTPException(422,"请上传同版 SRT 或 VTT。")
    raw=await subtitle.read(captions.MAX_BYTES+1)
    if len(raw)>captions.MAX_BYTES:
        raise HTTPException(413,"字幕超过 20 MiB。")
    kind="human_import" if source_type=="official" else source_type
    cid=captions.save(record,raw,name,language,kind,source_note.strip(),"手动附入")
    if source_type=="official":
        captions.confirm(record,cid,source_note)
    return captions.items(record)


@router.post("/sources/{sid}/captions/{cid}/official")
def confirm_caption(sid: str,cid: str,body: OfficialEvidence):
    record=caption_source(sid)
    captions.confirm(record,cid,body.source_note)
    return captions.items(record)


def track_source(sid, track):
    return check_track(source(sid), track)


def check_track(record, track):
    if record["status"] != "ready" or not Path(record["_path"]).is_file():
        raise HTTPException(409, "素材尚未就绪或原文件已移走")
    if track not in [s["index"] for s in record["tracks"]]:
        raise HTTPException(422, "选定的音轨不存在")
    return record


def archive_input(project):
    original = project.get('media') or {}
    if not project.get('archive_source') or not media.linked_media_available(original):
        raise HTTPException(409, '找不到项目关联的同版原片。请在审阅页重新关联原片。')
    streams = original.get('streams', [])
    tracks = [stream for stream in streams if stream['codec_type'] == 'audio']
    if not tracks or not original.get('duration_ms'):
        raise HTTPException(422, '原片没有可用的音轨或时长，请检查下载文件。')
    return dict(id=project['project_id'], title=project['name'], origin=project['archive_source']['platform'],
                name=original['filename'], status='ready', duration_ms=original['duration_ms'],
                tracks=tracks, video=any(s['codec_type'] == 'video' for s in streams),
                _path=original['path'], sha256=original['sha256'], folder=str(Path(original['path']).parent),
                default_audio_track=(original.get('selected_audio_track') if not awaiting_archive_analysis(project) else None))


@router.get('/projects/{pid}/source')
def project_source(pid: str):
    project = read_project(pid)
    return public(archive_input(project)) | {'awaiting_analysis': awaiting_archive_analysis(project)}


@router.post("/sources/{sid}/caption-project",status_code=201)
def caption_project(sid: str,body: CaptionProject):
    record=track_source(sid,body.audio_track)
    tracks,raw=captions.snapshots(record,[body.primary_id,*body.caption_ids],keep_original=body.primary_id)
    primary=tracks[0]
    if not official_thai(primary):
        raise HTTPException(422,"听校底稿需要已确认来源的同版官方泰文。其他字幕可配合原声听写使用。")
    if not any(re.search("[ก-ฮ]",s["source_text"]) for s in primary["segments"]):
        raise HTTPException(422,"字幕没有可识别的泰文，请核对语言。")
    segments = []
    for row in primary["segments"]:
        cue = new_segment(row["start_ms"], row["end_ms"], row["source_text"])
        cue["review_status"] = "needs_review"
        segments.append(cue)
    pid=uid()
    path=Path(record["_path"])
    directory=data_dir()/"projects"/pid
    directory.mkdir(parents=True)
    try:
        original=directory/("original-media"+path.suffix)
        try:
            os.link(path,original)
        except OSError:
            shutil.copyfile(path,original)
        with original.open("rb") as handle:
            if hashlib.file_digest(handle,"sha256").hexdigest()!=record["sha256"]:
                raise HTTPException(409,"原片内容已变化，请重新登记同版素材。")
        linked=media.describe(original,record["name"],pid,record["sha256"])
        linked["linked_stat"]=media.file_stamp(original)
        linked["selected_audio_track"]=body.audio_track
        (directory/"original-subtitle").write_bytes(raw)
        main={k:v for k,v in primary.items() if k!="segments"}
        main.update(track_id=uid(),reference_track_id=primary["track_id"],media_id=linked["media_id"],
                    source_id=sid,official_draft_origin=True,confidence="publisher_confirmed_text_unreviewed")
        project=dict(project_id=pid,name=record.get("title") or Path(record["name"]).stem,schema_version=1,
                     document_revision=1,created_at=now(),updated_at=now(),target_language="zh-Hans",language="th",
                     glossary_version=0,glossary=[],media=linked,track=main,segments=segments,reference_tracks=tracks,
                     jobs=[],candidates=[],revisions=[],exports=[])
        refresh_risks(project)
        return create_project(project)
    except Exception:
        shutil.rmtree(directory,ignore_errors=True)
        raise


@router.post("/sources/{sid}/analyze", status_code=202)
def analyze(sid: str, body: Options):
    record = track_source(sid, body.audio_track)
    check_analysis_settings(body)
    refs,_=captions.snapshots(record,body.caption_ids) if body.caption_ids else ([],{})
    return queue_analysis(record, body, refs=refs)


@router.post('/projects/{pid}/source/analyze', status_code=202)
def analyze_archive(pid: str, body: Options):
    project = read_project(pid)
    if not awaiting_archive_analysis(project):
        raise HTTPException(409, '此项目已有字幕稿，可打开审阅。')
    record = check_track(archive_input(project), body.audio_track)
    check_analysis_settings(body)
    return queue_analysis(record, body, input_project_id=pid)


def check_analysis_settings(body: Options):
    if body.draft_provider != "off":
        from .studio_mt import status, enabled
        if not enabled(body.draft_provider):
            raise HTTPException(422,"请选择已启用的初翻模型")
        if not status()["qwen"]:
            raise HTTPException(503,"请先在「初译设置」配置千问 API Key")
    config = studio_audio.settings(body.asr_model, body.diarizer, body.separation, body.preprocessing)
    if not config["ready"]:
        raise HTTPException(503, "；".join(config["reasons"]))


def queue_analysis(record, body, *, refs=(), input_project_id=None):
    task_id = uid()
    directory = data_dir() / "transcriptions" / task_id
    opts = body.model_dump(exclude={'audio_track'})
    if input_project_id:
        opts.pop('caption_ids')
    else:
        opts['source_id'] = record['id']
    try:
        directory.mkdir(parents=True)
        if refs:
            (directory/"reference-tracks.json").write_text(json.dumps(refs,ensure_ascii=False),encoding="utf-8")
        return asr.enqueue(Path(record["_path"]), record["sha256"], record["name"], record.get("title") or Path(record["name"]).stem,
                           "th", body.audio_track, task_id, opts, input_project_id=input_project_id)
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def encode(args, target):
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args, str(target)],
                       check=True, capture_output=True, timeout=3600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "媒体处理失败，请检查原媒体、所选音轨及 FFmpeg。") from exc


def temporary_response(make, name, mime):
    folder = Path(tempfile.mkdtemp(dir=data_dir()))
    path = folder / name
    try:
        make(path)
        return FileResponse(path, filename=name, media_type=mime, background=BackgroundTask(shutil.rmtree, folder))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


@router.get("/sources/{sid}/clip")
def clip(sid: str, track: int, start_ms: int, end_ms: int):
    return source_clip(track_source(sid, track), track, start_ms, end_ms)


@router.get('/projects/{pid}/source/clip')
def project_clip(pid: str, track: int, start_ms: int, end_ms: int):
    return source_clip(check_track(archive_input(read_project(pid)), track), track, start_ms, end_ms)


def source_clip(record, track, start_ms, end_ms):
    if not 0 <= start_ms < end_ms <= record["duration_ms"] or end_ms - start_ms > 180000:
        raise HTTPException(422, "切片应位于原片内，每片最长 180 秒")
    args = ["-ss", f"{start_ms/1000:.3f}", "-i", record["_path"], "-t", f"{(end_ms-start_ms)/1000:.3f}"]
    if record["video"]:
        args += ["-map", "0:v:0", "-c:v", "libx264", "-preset", "veryfast", "-vf", "scale=w='min(1280,iw)':h=-2",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"]
    args += ["-map", f"0:{track}", "-sn", "-dn"]
    suffix, mime = ("mp4", "video/mp4") if record["video"] else ("wav", "audio/wav")
    return temporary_response(lambda p: encode(args, p), f"clip-{start_ms}-{end_ms}.{suffix}", mime)


@router.get("/sources/{sid}/audio")
def audio(sid: str, track: int):
    return source_audio(track_source(sid, track), track)


@router.get('/projects/{pid}/source/audio')
def project_audio(pid: str, track: int):
    return source_audio(check_track(archive_input(read_project(pid)), track), track)


def source_audio(record, track):
    return temporary_response(lambda p: encode(["-i", record["_path"], "-map", f"0:{track}", "-c:a", "copy"], p),
                              f"audio-track-{track}.mka", "audio/x-matroska")


@router.get("/projects/{pid}/voices/{start}/{end}/{stem}")
def voice(pid: str, start: int, end: int, stem: Literal["A", "B", "mix"]):
    read_project(pid)
    path = data_dir() / "projects" / pid / "voices" / f"{start}-{end}" / f"{stem}.wav"
    if not path.is_file():
        raise HTTPException(404, "此区间没有保存分轨")
    return FileResponse(path, media_type="audio/wav")


@router.get("/projects/{pid}/vocals")
def vocals(pid: str):
    read_project(pid)
    path = data_dir() / "projects" / pid / "vocals.flac"
    if not path.is_file():
        raise HTTPException(404, "本项目没有减弱配乐的参考轨")
    return FileResponse(path, media_type="audio/flac")


@router.get("/projects/{pid}/handoff")
def handoff(pid: str):
    project = read_project(pid)
    items = live_segments(project)
    if not items or any(s["review_status"] != "reviewed" or not s["speaker"].strip() for s in items):
        raise HTTPException(409, "请逐句确认说话人和审阅状态。无法辨认时可标为「未确认」。")
    original = project.get("media") or {}
    if not original.get("path") or not Path(original["path"]).is_file():
        raise HTTPException(409, "请先关联项目原片")
    def build(target):
        recording = target.with_suffix(".flac")
        encode(["-copyts", "-start_at_zero", "-i", original["path"], "-map", f"0:{original['selected_audio_track']}",
                "-af", "aresample=async=1:first_pts=0", "-vn", "-c:a", "flac"], recording)
        with zipfile.ZipFile(target, "w", allowZip64=True) as package:
            package.write(recording, "original-audio.flac")
            clean = data_dir() / "projects" / pid / "vocals.flac"
            if clean.is_file():
                package.write(clean, "vocals.flac")
            evidence_dir = data_dir() / "projects" / pid / "voices"
            for audio_path in sorted(evidence_dir.glob("*/*.wav")):
                if audio_path.name in {"A.wav", "B.wav", "mix.wav"} and re.fullmatch(r"\d+-\d+", audio_path.parent.name):
                    package.write(audio_path, f"voices/{audio_path.parent.name}/{audio_path.name}")
            if any(s["source_text"].strip() for s in items):
                package.writestr("thai.srt", serialize(project, "srt", "source", include_speakers=True)[0])
            fields = ("start_ms", "end_ms", "speaker", "addressee", "source_text", "unclear", "overlap", "segment_id", "voice_evidence")
            package.writestr("cues.json", json.dumps(dict(media_sha256=original["sha256"], filename=original["filename"],
                track=original["selected_audio_track"], rows=[{k:s.get(k) for k in fields} for s in items]), ensure_ascii=False, indent=2))
            package.writestr("翻译说明.txt", "请按同版原声与整片时码将泰语译成简体中文，输出 UTF-8 SRT，可在 Subtitle Edit 中打开。"
                "逐句参考已核对的人名和时轴。unclear 或未确认的内容请列入疑问单，保留真实抢话及重复。"
                "泰语听写稿可校正，英文字幕不能作为生成来源。需要看口型时请对照同版视频或带起止毫秒的切片。"
                "voices 文件夹按原片起止毫秒保存抢话的原声和 A、B 分轨。每个区间的 A、B 独立，按 cues.json 的 speaker 取用。")
    return temporary_response(build, f"translation-{pid}.zip", "application/zip")
