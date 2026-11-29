"""Run selected ASR models on the same samples and retain comparison results outside the subtitle project."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import studio_audio, studio_drafts
from .store import connect, data_dir, segment

router = APIRouter(prefix="/api/studio")
inference = threading.Lock()
Engine = Literal["whisper_th","qwen17","qwen","typhoon"]
Track = Literal["original","stem"]


class Compare(BaseModel):
    models: list[Engine] = Field(min_length=1,max_length=4)
    track: Track = "original"
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)


def comparison_input(p, sid, track):
    cue = segment(p,sid)
    src = p["media"]
    start, end = cue["start_ms"],cue["end_ms"]
    ev = cue.get("voice_evidence") or {}
    fingerprint = [src["sha256"],src["selected_audio_track"],start,end,track]
    path = Path(src.get("path") or "")
    if track == "stem":
        if ev.get("stem") not in ("A","B") or (ev.get("start_ms"),ev.get("end_ms")) != (start,end):
            raise HTTPException(422,"当前边界没有对应分轨，请用所选原片音轨。")
        path = data_dir() / "projects" / p["project_id"] / "voices" / f"{start}-{end}" / (ev["stem"]+".wav")
        fingerprint.append(ev["stem"])
    if not path.is_file():
        raise HTTPException(404,"找不到所选音轨的本机文件")
    key = hashlib.sha256(json.dumps(fingerprint).encode()).hexdigest()
    return key,path,start,end


def setup(conn):
    studio_drafts.tables(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_comparisons (
        pid TEXT, clip TEXT, engine TEXT, thai TEXT, pcm_sha TEXT, PRIMARY KEY(pid,clip,engine))""")


def results(conn,project,turns,position,key):
    pid, sid = project["project_id"], turns[position]["segment_id"]
    rows = conn.execute("SELECT engine,thai,pcm_sha FROM studio_comparisons WHERE pid=? AND clip=?",(pid,key))
    glosses = studio_drafts.saved_turns(conn,pid,"local")
    output = {}
    for model,thai,digest in rows:
        _, _, signature = studio_drafts.turn_input(project, turns, position, thai)
        output[model] = dict(th=thai, zh=glosses.get((sid,signature),""), audio_sha256=digest)
    return output


@router.get("/projects/{pid}/segments/{sid}/comparison")
def saved(pid:str,sid:str,track:Track="original"):
    project = studio_drafts.studio_project(pid)
    key,_,_,_ = comparison_input(project,sid,track)
    turns = studio_drafts.live_turns(project)
    position = next(i for i,s in enumerate(turns) if s["segment_id"] == sid)
    with closing(connect()) as conn:
        setup(conn)
        return dict(rows=results(conn,project,turns,position,key))


@router.post("/projects/{pid}/segments/{sid}/comparison")
def compare(pid:str,sid:str,body:Compare):
    p = studio_drafts.studio_project(pid)
    key,path,start,end = comparison_input(p,sid,body.track)
    turns = studio_drafts.live_turns(p)
    position = next(i for i,s in enumerate(turns) if s["segment_id"] == sid)
    if (start,end)!=(body.start_ms,body.end_ms):
        raise HTTPException(409,"话轮时间已变化，请重新选择当前句。")
    if end-start > 30000 or end-start < 250:
        raise HTTPException(422,"同段对比支持 0.25 至 30 秒的发言，请选择合适的话轮。")
    if len(body.models) != len(set(body.models)):
        raise HTTPException(422,"请选不同的听写模型")
    if not inference.acquire(blocking=False):
        raise HTTPException(409,"另一个同段对比正在运行")
    errors = {}
    try:
        with closing(connect()) as conn, tempfile.TemporaryDirectory(dir=data_dir()) as temp:
            setup(conn)
            folder = Path(temp)
            existing = results(conn,p,turns,position,key)
            needed = [engine for engine in body.models if engine not in existing]
            if needed:
                wav = path if body.track=="stem" else folder/"sample.wav"
                if body.track == "original":
                    args = ["ffmpeg","-hide_banner","-loglevel","error","-nostdin","-copyts","-start_at_zero",
                            "-i",str(path),"-map",f"0:{p['media']['selected_audio_track']}","-vn","-af",
                            f"aresample=16000:async=1:first_pts=0,atrim=start_sample={start*16}:end_sample={end*16},asetpts=PTS-STARTPTS",
                            "-ac","1","-ar","16000","-c:a","pcm_s16le",str(wav)]
                    subprocess.run(args,check=True,capture_output=True,timeout=180)
                digest = hashlib.sha256(wav.read_bytes()).hexdigest()
                for engine in needed:
                    config = studio_audio.settings(engine,"manual","mix")
                    if not config["ready"]:
                        errors[engine] = "；".join(config["reasons"])
                        continue
                    args = [str(studio_audio.PYTHON),"-X","utf8",str(studio_audio.SCRIPT),"compare",str(wav),
                            "-",config["model_path"],str(folder),"--asr",engine]
                    try:
                        subprocess.run(args,check=True,capture_output=True,timeout=180)
                        thai = json.loads((folder/(engine+".json")).read_text(encoding="utf8"))["text"]
                    except (subprocess.SubprocessError,OSError,ValueError,KeyError):
                        errors[engine] = "本机推理失败或超时，可以重试。"
                        continue
                    conn.execute("INSERT OR REPLACE INTO studio_comparisons VALUES (?,?,?,?,?)",(pid,key,engine,thai,digest))
                    conn.commit()
            rows = results(conn,p,turns,position,key)
            return dict(rows=results(conn,p,turns,position,key),errors=errors)
    except (OSError,subprocess.SubprocessError) as exc:
        raise HTTPException(422,"无法读取此区间的原声音频") from exc
    finally:
        inference.release()
