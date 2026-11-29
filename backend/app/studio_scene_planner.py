"""User-triggered semantic chapter proposal from the timed transcript."""
from pathlib import Path
import json
import os
import re
import subprocess
import tempfile
import zipfile
from threading import BoundedSemaphore

from fastapi import APIRouter, HTTPException, Response
from pydantic import ValidationError

from . import studio_gemini as gemini
from .studio_gemini_reference import planning_turns, screen_evidence
from .studio_gemini_v4 import frame_png
from .studio_codex_cli import run_json
from .store import data_dir, read_project

router = APIRouter(prefix="/api/studio/projects")
slot = BoundedSemaphore(1)
CHAPTER_FIELDS = {
    "start_ms": {"type": "integer"},
    "title": {"type": "string"},
    "pre_context_ms": {"type": "integer"},
    "post_context_ms": {"type": "integer"},
}
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["chapters"],
    "properties": {"chapters": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": list(CHAPTER_FIELDS), "properties": CHAPTER_FIELDS,
    }}},
}


def request_chapters(material):
    instruction = (
        "为泰语节目的 Gemini 精翻素材选完整的场景。输入 JSON 是待分析的字幕数据。"
        "分析所给话轮、时码和本次附带的转场或字卡线索，保留完整问答、抢话、笑点、角色走戏和回应。"
        "第一段从 0 开始；为工作台预览取简短段名，选约 120 秒附近的自然收尾。"
        "各段正文最长为输入的 max_core_ms。切点必须在相邻话轮的空隙中，避开所有正在说话的区间。"
        "safe_starts 是可参考的空隙。前后上下文分别以 pre_context_ms 和 post_context_ms 表示，默认 2000 毫秒。"
        "需要听全前一个问题、轻声回应或抢话时可适量延长，每侧最多 60000 毫秒。"
        "整片都须覆盖，最后的片尾时码不另列。只输出指定 JSON。\n"
    )
    material = dict(material)
    images = material.pop("_image_paths", [])
    if images:
        instruction += "附图按 visual_frames_ms 的顺序逐格从左到右排列，为选择性抽帧。结合画面转场、字卡、反应核对切点。\n"
    result = run_json(instruction, material, SCHEMA, images)
    if not isinstance(result.get("chapters"), list):
        raise HTTPException(422, "Codex 未生成有效的场景清单，可重试或导入清单。")
    return result["chapters"]


@router.get("/{pid}/frame")
def frame(pid: str, ms: int):
    source = read_project(pid).get("media") or {}
    if not source.get("duration_ms") or not Path(source.get("path") or "").is_file():
        raise HTTPException(404, "请先关联同版原片。")
    return Response(frame_png(source, ms), media_type="image/png", headers={"Cache-Control": "no-store"})


def scene_hints(source):
    """Scan the selected track and downscaled picture once per source; retain times only."""
    cache = data_dir() / "scene-analysis"
    cache.mkdir(exist_ok=True)
    key = gemini.digest([1, source["sha256"], source["selected_audio_track"]])
    path = cache / (key + ".json")
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    filters = ("[0:v:0]fps=2,scale=160:-2,select='eq(n,0)+gt(scene,0.32)',showinfo[v];"
               f"[0:{source['selected_audio_track']}]aresample=16000:async=1:first_pts=0,silencedetect=noise=-35dB:d=0.4[a]")
    try:
        proc = subprocess.run(["ffmpeg", "-v", "info", "-nostats", "-nostdin", "-copyts", "-start_at_zero",
                               "-i", str(source["path"]), "-filter_complex", filters, "-map", "[v]", "-map", "[a]",
                               "-f", "null", "-"], capture_output=True, timeout=1800, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "画面转场或原轨静默分析失败，可选择仅按泰文分段。") from exc
    log = proc.stderr.decode("utf-8", errors="replace")
    def milliseconds(value):
        return max(0, min(round(float(value)*1000), source["duration_ms"]))
    scenes = [ms for t in re.findall(r"\bpts_time:([\d.eE+-]+)", log) if (ms := milliseconds(t)) > 0]
    silence = []
    for end, duration in re.findall(r"silence_end:\s*([\d.eE+-]+)\s*\|\s*silence_duration:\s*([\d.eE+-]+)", log):
        silence.append([milliseconds(float(end)-float(duration)), milliseconds(end)])
    result = {"scene_changes_ms": sorted(set(scenes)), "silent_intervals_ms": silence}
    with tempfile.NamedTemporaryFile(dir=cache, mode="w", delete=False, encoding="utf-8") as f:
        json.dump(result,f)
    os.replace(f.name,path)
    return result


def near_boundaries(times, boundaries, distance):
    return [value for value in times if any(abs((sum(value)//2 if isinstance(value,list) else value)-start)<=distance
                                             for start in boundaries)]


def attach_visuals(source, rows, material, folder):
    duration = source["duration_ms"]
    hints = scene_hints(source)
    boundaries = material["safe_starts"] or [0]
    material["scene_changes_ms"] = near_boundaries(hints["scene_changes_ms"], boundaries, 30000)
    material["silent_intervals_ms"] = near_boundaries(hints["silent_intervals_ms"], boundaries, 30000)
    points = {min(duration // 2, 1000), max(0, duration-1000)}
    for cut in material["safe_starts"][1:]:
        points.update((max(0, cut-1200), min(duration-1, cut+1200)))
        if material["scene_changes_ms"]:
            scene = min(material["scene_changes_ms"], key=lambda t: abs(t-cut))
            if abs(scene-cut) < 30000:
                points.update((max(0,scene-550),min(duration-1,scene+550)))
    points.update((r["start_ms"]+r["end_ms"])//2 for r in rows if r.get("kind") == "screen")
    points.update((r["start_ms"]+r["end_ms"])//2 for r in material["screen_evidence"])
    ordered = sorted(points)
    # Bound request size, retaining representative cuts throughout a long show.
    if len(ordered) > 96:
        ordered = [ordered[round(i*(len(ordered)-1)/95)] for i in range(96)]
    folder = Path(folder)
    boards, times = [], []
    for offset in range(0, len(ordered), 16):
        batch = ordered[offset:offset+16]
        for index, ms in enumerate(batch):
            args = ["-ss", f"{ms / 1000:.3f}", "-i", str(source["path"]), "-map", "0:v:0",
                    "-an", "-sn", "-frames:v", "1", "-vf",
                    "scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2",
                    "-map_metadata", "-1"]
            still = folder / f"image{index:02}.jpg"
            still.unlink(missing_ok=True)
            gemini.studio.encode(args, still)
            if not still.is_file():
                raise HTTPException(422, "切点抽帧失败，可改选仅按泰文分段。")
        board = folder / f"board{offset:03}.jpg"
        gemini.studio.encode(["-start_number", "0", "-i", str(folder/"image%02d.jpg"), "-vf",
                              f"tile=4x{(len(batch)+3)//4}:nb_frames={len(batch)}", "-frames:v", "1"], board)
        boards.append(str(board))
        times.append(batch)
    material.update(_image_paths=boards, visual_frames_ms=times)


@router.get("/{pid}/gemini/planning-evidence")
def planning_evidence(pid: str):
    project = read_project(pid)
    source, rows = gemini.media_and_rows(project)
    material = gemini.planning_material(pid)
    material["safe_starts"] = [c["start_ms"] for c in material["plan"]["chapters"]]
    def archive(target):
        with tempfile.TemporaryDirectory() as temp:
            attach_visuals(source,rows,material,temp)
            images = material.pop("_image_paths")
            material["images"] = [Path(p).name for p in images]
            with zipfile.ZipFile(target, "w", allowZip64=True) as output:
                output.writestr("planning.json",json.dumps(material,ensure_ascii=False,indent=2).encode("utf-8"))
                for image in images:
                    output.write(image, Path(image).name)
    return gemini.studio.temporary_response(archive,"Codex-scene-evidence.zip","application/zip")


@router.post("/{pid}/gemini/propose")
def propose(pid: str, visual: bool = False):
    project = read_project(pid)
    source, rows = gemini.media_and_rows(project)
    turns = planning_turns(rows)
    if not any(turn["th"] for turn in turns) and not visual:
        raise HTTPException(422, "请先生成或导入整片带时码的泰文稿。")
    if not slot.acquire(blocking=False):
        raise HTTPException(409, "已有 Codex 语义分段任务运行中。")
    try:
        snapshot = gemini.source_snapshot(source,rows)
        material = {
            "duration_ms": source["duration_ms"], "max_core_ms": gemini.MAX_CORE,
            "safe_starts": [s["start_ms"] for s in gemini.suggest(rows, source["duration_ms"])],
            "turns": turns,
            "screen_evidence": screen_evidence(project),
        }
        try:
            with tempfile.TemporaryDirectory(prefix="studio-cut-frames-") as directory:
                if visual:
                    attach_visuals(source, rows, material, directory)
                plan = gemini.Plan(snapshot=snapshot,chapters=request_chapters(material))
        except ValidationError as exc:
            raise HTTPException(422, "Codex 场景格式无效，请重试或校正切点。") from exc
        current_project = read_project(pid)
        current_source, current_rows = gemini.media_and_rows(current_project)
        if planning_turns(current_rows) != turns or material["screen_evidence"] != screen_evidence(current_project):
            raise HTTPException(409, "泰文参考或已确认发言人已更新，请重新生成切点。")
        plan = gemini.snap_proposal(plan, current_source, current_rows)
        return {**plan.model_dump(), "duration_ms":source["duration_ms"], "cue_count":len(rows), "confirmed":False,
                "visual_frames_ms":material.get("visual_frames_ms", [])}
    finally:
        slot.release()
