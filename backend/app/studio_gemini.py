"""Export a Thai audio reference package from a versioned scene plan."""
import csv
from functools import lru_cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import media, studio
from . import studio_gemini_v4 as v4
from .studio_gemini_reference import confirmed_speaker, planning_turns, thai_reference, screen_evidence, working_thai_origin
from .store import data_dir, mutate_project, read_project
from .subtitles import has_thai_source, live_segments, timestamp

router = APIRouter(prefix="/api/studio/projects/{pid}/gemini")
PAD = 2000
TARGET = 120_000
MAX_CORE = 176_000
MAX_BYTES = 25_000_000
AUDIO_FORMAT_VERSION = 1
PACKAGE_FORMAT_VERSION = 4
LEGACY_FORMAT_VERSION = 3
PACKAGE_DIRECTORY = "Gemini原声泰文交接"


class Chapter(BaseModel):
    start_ms: int = Field(ge=0)
    title: str = Field(min_length=1, max_length=120, pattern=r"^[^\r\n\t]+$")
    pre_context_ms: int = Field(default=PAD, ge=0, le=60000)
    post_context_ms: int = Field(default=PAD, ge=0, le=60000)


class Plan(BaseModel):
    snapshot: str = Field(max_length=64)
    chapters: list[Chapter] = Field(min_length=1, max_length=5000)


class ExportRequest(Plan):
    options: v4.Options = Field(default_factory=v4.Options)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def check_official_draft(project):
    if working_thai_origin(project) != "official":
        raise HTTPException(409, "泰文工作稿的官方字幕出处已变化，请重新出包。")


def media_and_rows(project):
    source = project.get("media") or {}
    working_thai_origin(project)
    if not source.get("duration_ms") or source.get("selected_audio_track") is None:
        raise HTTPException(422, "请先关联有泰语音轨的同版视频。")
    if not has_thai_source(project):
        raise HTTPException(422, "请选择以泰语原声听写或已核实泰文为主轨的项目。")
    rows = live_segments(project)
    if any(not 0 <= row["start_ms"] < row["end_ms"] <= source["duration_ms"] for row in rows):
        raise HTTPException(422, "有话轮超出原片时长，请先修正时码。")
    return source, rows


def source_snapshot(source, rows):
    return digest([source["sha256"], source["selected_audio_track"], source["duration_ms"],
                   [[s["segment_id"], s["start_ms"], s["end_ms"], s["source_text"], s.get("speaker"),
                     *([s["addressee"]] if s.get("addressee") else [])] for s in rows]])


def free_gaps(rows, duration):
    """Closed intervals where a boundary will leave every utterance intact."""
    end = 0
    for row in rows:
        if row["start_ms"] >= end:
            yield end, row["start_ms"]
        end = max(end, row["end_ms"])
    yield end, duration


def suggest(rows, duration):
    gaps = list(free_gaps(rows, duration))
    chapters = [{"start_ms": 0, "title": "第 1 段"}]
    start = 0
    while duration - start > MAX_CORE:
        upper = min(duration - 1, start + MAX_CORE)
        choices = []
        for left, right in gaps:
            lo, hi = max(start + 1, left), min(upper, right)
            if hi < lo:
                continue
            target = start + TARGET
            cut = min(hi, max(lo, (left + right) // 2 if right-left < 10_000 else target))
            choices.append((abs(target-cut) - min(right-left, 4000), cut))
        if not choices:
            raise HTTPException(422, f"从 {timestamp(start, 'vtt')} 起连续话轮过长。请在编辑器定位该段，选中长话轮，移到自然停顿并点「拆分」，保存后重试。")
        start = min(choices)[1]
        chapters.append({"start_ms": start, "title": f"第 {len(chapters)+1} 段"})
    return chapters


def validate(plan, source, rows):
    if plan.snapshot != source_snapshot(source, rows):
        raise HTTPException(409, "原片、话轮或时码已更新，请重新取得清单。")
    duration = source["duration_ms"]
    stops = [c.start_ms for c in plan.chapters] + [duration]
    if stops[0] != 0 or any(a >= b for a, b in zip(stops, stops[1:])):
        raise HTTPException(422, "第一段必须从 0 开始，各段起点须递增并位于原片内。")
    for stop in stops[1:-1]:
        if any(s["start_ms"] < stop < s["end_ms"] for s in rows):
            raise HTTPException(422, f"{timestamp(stop, 'vtt')} 切在话轮中间，请移到这组对白结束的位置。")
    if any(b-a > MAX_CORE for a,b in zip(stops,stops[1:])):
        raise HTTPException(422, "有一段超过 176 秒，请在话题收尾或完整话轮间再加一个切点。")


def snap_proposal(plan, source, rows):
    """Snap a model's approximate cuts to a nearby break without changing scenes."""
    duration = source["duration_ms"]
    gaps = list(free_gaps(rows, duration))
    chapters = list(plan.chapters)
    for i in range(1,len(chapters)):
        target = chapters[i].start_ms
        if target <= chapters[i-1].start_ms or target >= duration:
            raise HTTPException(422, "Codex 的切点顺序或范围无效，请调整后再保存。")
        previous = chapters[i-1].start_ms
        following = plan.chapters[i+1].start_ms if i+1 < len(chapters) else duration
        candidates = []
        for left,right in gaps:
            lo = max(left,previous+1,target-8000,following-MAX_CORE)
            hi = min(right,previous+MAX_CORE,target+8000,following-1)
            if lo <= hi:
                cut = min(hi,max(lo,target))
                candidates.append((abs(cut-target),cut))
        if not candidates:
            raise HTTPException(422, f"{timestamp(target,'vtt')} 附近 8 秒内没有可用的完整话轮边界，请移动切点。")
        chapters[i] = chapters[i].model_copy(update={"start_ms":min(candidates)[1]})
    result = Plan(snapshot=plan.snapshot,chapters=chapters)
    validate(result,source,rows)
    return result


def plan_for(project, source, rows):
    snapshot = source_snapshot(source, rows)
    saved = project.get("gemini_plan")
    custom = bool(saved and saved.get("snapshot") == snapshot)
    chapters = saved["chapters"] if custom else suggest(rows, source["duration_ms"])
    return {"snapshot": snapshot, "chapters": chapters, "confirmed": custom,
            "duration_ms": source["duration_ms"], "cue_count": len(rows),
            "has_video": any(s.get("codec_type") == "video" for s in source["streams"]) if source.get("streams") else None}


@router.get("/plan")
def planning(pid: str):
    project = read_project(pid)
    return plan_for(project, *media_and_rows(project))


@router.put("/plan")
def save_plan(pid: str, body: Plan):
    existing = read_project(pid)
    source, rows = media_and_rows(existing)
    validate(body,source,rows)
    if existing.get("gemini_plan") == body.model_dump():
        return planning(pid)
    def update(project):
        source, rows = media_and_rows(project)
        validate(body, source, rows)
        project["gemini_plan"] = body.model_dump()
    mutate_project(pid, "human", "confirm_gemini_scenes", update, undoable=False)
    return planning(pid)


@router.get("/planning-material")
def planning_material(pid: str):
    project = read_project(pid)
    source, rows = media_and_rows(project)
    plan = plan_for(project, source, rows)
    plan["chapters"] = [dict(chapter, title=f"P{i:03}") for i, chapter in enumerate(plan["chapters"], 1)]
    return {
        "instruction": "请通读全部泰语话轮，按完整事件、问答和场景选分界点并给出中文段名。"
                       "以约 120 秒为目标，每段负责范围最长 176 秒，首段从零开始。"
                       "不切断相互重叠的话轮。输出与 plan 同结构的 JSON，保留 snapshot。",
        "plan": plan,
        "turns": planning_turns(rows),
        "screen_evidence": screen_evidence(project),
    }


def segment_material(plan, source, rows):
    validate(plan, source, rows)
    # An imported segment ID can itself contain editorial text. Number the turns
    # on the full timeline before assigning ownership and adjacent context.
    turns = [
        {"segment_id": f"T{i:04}", "start_ms": cue["start_ms"], "end_ms": cue["end_ms"],
         "source_text": thai_reference(cue), "speaker": confirmed_speaker(cue)}
        for i, cue in enumerate(rows, 1)
    ]
    chapters = []
    for idx, chapter in enumerate(plan.chapters):
        start = chapter.start_ms
        end = plan.chapters[idx+1].start_ms if idx+1 < len(plan.chapters) else source["duration_ms"]
        clip_start = max(0, start - chapter.pre_context_ms)
        clip_end = min(source["duration_ms"], end + chapter.post_context_ms)
        cues = []
        for cue in turns:
            left, right = max(clip_start, cue["start_ms"]), min(clip_end, cue["end_ms"])
            if left >= right:
                continue
            item = {key: cue[key] for key in ("segment_id", "start_ms", "end_ms", "source_text")}
            item.update(local_start_ms=left-clip_start, local_end_ms=right-clip_start,
                        owned=start <= cue["start_ms"] < end)
            if cue["speaker"]:
                item["speaker"] = cue["speaker"]
            cues.append(item)
        chapters.append(dict(code=f"P{idx+1:03}", start_ms=start, end_ms=end,
                             clip_start_ms=clip_start, clip_end_ms=clip_end, cues=cues))
    return chapters


def thai_subtitles(cues):
    blocks = []
    for cue in cues:
        text = cue["source_text"]
        if cue.get("speaker"):
            text = f'[{cue["speaker"]}] {text}'.rstrip()
        if text:
            lo = timestamp(cue["local_start_ms"], "srt")
            hi = timestamp(cue["local_end_ms"], "srt")
            blocks.append(f"{len(blocks)+1}\n{lo} --> {hi}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def prompt(chapter):
    code = chapter["code"]
    start = timestamp(chapter["start_ms"] - chapter["clip_start_ms"], "vtt")
    end = timestamp(chapter["end_ms"] - chapter["clip_start_ms"], "vtt")
    origin = timestamp(chapter["clip_start_ms"], "vtt")
    basis = f"{code}.srt 使用片内时码。泰文转写供辨音，"
    if chapter.get("thai_origin") == "official":
        basis = f"{code}.srt 使用片内时码，底稿来自官方泰文，可能沿用同一字幕的错字、删节或错位，仍须逐句听原声。"
    elif chapter.get("thai_origin") == "platform_regular":
        basis = f"{code}.srt 使用片内时码，底稿来自出处待核的平台普通字幕，仅供辨音。请先逐句听原声。"
    elif chapter.get("thai_origin") == "platform_auto":
        basis = f"{code}.srt 使用片内时码，底稿来自平台自动识别，可能误听或漏话。请先逐句听原声。"
    return (f"{code}\n"
            f"请听同目录的 {code}.flac，以泰语原声独立译为简体中文字幕。\n"
            f"{basis}语句开头方括号内是制作人已确认的发言人。"
            "请按原声核对泰文，听不清处记下片内时码。\n"
            f"本段负责片内 {start} 至 {end}。前后余量供听上下文。片内零点对应整片 {origin}。\n")


def encode_audio(source, clip_start, clip_end, target):
    # Input-side seeking keeps long episodes practical. Reset the source's
    # timeline at the input seek point, inserting silence for a delayed track.
    duration = clip_end - clip_start
    for rate in (32000, 16000):
        filters = (f"aresample={rate}:async=1:first_pts=0,apad,"
                   f"atrim=end_sample={duration * (rate // 1000)},asetpts=PTS-STARTPTS")
        studio.encode([
            "-ss", f"{clip_start/1000:.3f}", "-i", str(source["path"]),
            "-map", f"0:{source['selected_audio_track']}", "-vn", "-sn", "-dn",
            "-af", filters, "-ac", "2", "-sample_fmt", "s16", "-c:a", "flac",
            "-map_metadata", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1",
        ], target)
        if target.stat().st_size <= MAX_BYTES:
            break
    else:
        raise HTTPException(422, "这段原声音频超过 25 MB，请缩短本段余量或增加切点。")
    details = media.probe(target)
    if ([s["codec_name"] for s in details["streams"]] != ["flac"]
            or details["duration_ms"] is None or abs(details["duration_ms"] - duration) > 1):
        raise HTTPException(422, "原声切片的音轨或时长未通过校验。")


def audio_cache_name(source, chapter):
    key = digest([AUDIO_FORMAT_VERSION, source["sha256"], source["selected_audio_track"],
                  chapter["clip_start_ms"], chapter["clip_end_ms"]])
    return key + ".flac"


def cached_audio(source, chapter, target, cache):
    cached = cache / audio_cache_name(source, chapter)
    if not cached.is_file():
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            encoded = Path(tmp) / "part.flac"
            encode_audio(source, chapter["clip_start_ms"], chapter["clip_end_ms"], encoded)
            os.replace(encoded, cached)
    shutil.copyfile(cached, target)


def package_texts(chapters, whole_film=False):
    overview = io.StringIO(newline="")
    table = csv.writer(overview, delimiter="\t", lineterminator="\n")
    table.writerow(["片号", "负责起点", "负责终点", "音频实际起点", "音频实际终点", "负责时段数", "原声字节"])
    for chapter in chapters:
        code = chapter["code"]
        yield f"{code}/{code}.srt", thai_subtitles(chapter["cues"]), "utf-8"
        yield f"{code}/{code}_提示词.txt", prompt(chapter), "utf-8-sig"
        table.writerow([code, *[timestamp(chapter[k], "vtt") for k in
                        ("start_ms", "end_ms", "clip_start_ms", "clip_end_ms")],
                        sum(s["owned"] for s in chapter["cues"]), chapter["bytes"]])
    yield "场景清单.tsv", overview.getvalue(), "utf-8-sig"
    if whole_film:
        yield v4.FULL_FILM_PROMPT_FILE, v4.manual_full_film_prompt(chapters), "utf-8-sig"
        yield "使用说明.txt", v4.MANUAL_INSTRUCTIONS, "utf-8-sig"
        return
    yield "使用说明.txt", (
        "按场景清单的片号打开文件夹。每段以 FLAC 原声独立翻译，同名 SRT 是泰文转写参考。"
        "字幕开头的方括号标记制作人已确认的发言人。每段提示词列出正文起止与上下文范围。"
        "没有可用泰文或确认人物的时段留空，请回听原声。\n"), "utf-8-sig"


def package_base_id(media_sha, audio_track, chapters):
    material = [{k:v for k,v in chapter.items() if k != "bytes"} for chapter in chapters]
    return digest([LEGACY_FORMAT_VERSION, media_sha, audio_track, material])[:24]


def copy_id(base, number):
    return base if not number else digest([base, number])[:24]


def write_package(folder, source, chapters, package_id, cache, copy_number):
    manifest = dict(package_id=package_id, format_version=LEGACY_FORMAT_VERSION,
                    media_sha256=source["sha256"], audio_track=source["selected_audio_track"], chapters=chapters)
    if copy_number:
        manifest["copy_number"] = copy_number
    for chapter in chapters:
        code = chapter["code"]
        part = folder / code
        part.mkdir()
        audio = part / f"{code}.flac"
        cached_audio(source, chapter, audio, cache)
        chapter["bytes"] = audio.stat().st_size
    for name, content, encoding in package_texts(chapters, whole_film=True):
        (folder / name).write_text(content, encoding=encoding)
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def verified_files(folder, package_id, cache, require_clean_folder):
    """Compare editable delivery copies to their original text and locally cached audio."""
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest,dict):
            return None
        if manifest.get("format_version") == PACKAGE_FORMAT_VERSION:
            return v4.verify(folder, manifest, package_id, require_clean_folder)
        expected = {"package_id", "format_version", "media_sha256", "audio_track", "chapters"}
        if "copy_number" in manifest:
            expected.add("copy_number")
        if set(manifest) != expected or manifest["format_version"] != LEGACY_FORMAT_VERSION:
            return None
        chapters = manifest["chapters"]
        base = package_base_id(manifest["media_sha256"], manifest["audio_track"], chapters)
        if manifest["package_id"] != package_id or copy_id(base, manifest.get("copy_number", 0)) != package_id:
            return None
        root = folder.resolve()
        files = ["manifest.json"]
        source = {"sha256":manifest["media_sha256"], "selected_audio_track":manifest["audio_track"]}
        for n, chapter in enumerate(chapters, 1):
            code = f"P{n:03}"
            if chapter["code"] != code:
                return None
            name = f"{code}/{code}.flac"
            item = folder / name
            stat = item.stat()
            if not item.resolve().is_relative_to(root) or stat.st_size != chapter["bytes"]:
                return None
            cached = cache / audio_cache_name(source, chapter)
            # A restored working folder can precede the cache. Its original
            # format and duration remain independently verifiable in that case.
            if cached.is_file():
                original = cached.stat()
                if (stat.st_size != original.st_size or
                    file_sha(item,stat.st_size,stat.st_mtime_ns) != file_sha(cached,original.st_size,original.st_mtime_ns)):
                    return None
            else:
                details = media.probe(item)
                if ([s["codec_name"] for s in details["streams"]] != ["flac"] or
                        details["duration_ms"] != chapter["clip_end_ms"] - chapter["clip_start_ms"]):
                    return None
            files.append(name)
        for name, content, encoding in package_texts(chapters, whole_film=(folder / v4.FULL_FILM_PROMPT_FILE).is_file()):
            path = folder / name
            if not path.resolve().is_relative_to(root) or path.read_text(encoding=encoding) != content:
                return None
            files.append(name)
        if not (folder / "manifest.json").resolve().is_relative_to(root):
            return None
        if require_clean_folder:
            paths = {item.relative_to(folder).as_posix() for item in folder.rglob("*")}
            if paths != set(files) | {chapter["code"] for chapter in chapters}:
                return None
        return files
    except (OSError, KeyError, TypeError, UnicodeError, ValueError):
        return None


@lru_cache(maxsize=32)
def file_sha(path, size, mtime):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def archive_roots():
    default = Path.home() / "Downloads"
    return [Path(os.getenv(key) or default/name).expanduser() for key,name in
            (("YOUTUBE_DOWNLOAD_DIR","YouTube"), ("CH3_DOWNLOAD_DIR","CH3Plus"))]


def episode_directory(project):
    source = project.get("media") or {}
    media_path = Path(source.get("path") or ".")
    if media_path.is_file() and (media_path.parent/"中文字幕制作").is_dir() and not media_path.resolve().is_relative_to(data_dir()):
        return media_path.resolve().parent
    name = source.get("filename") or ""
    if not name or Path(name).name != name or not source.get("sha256"):
        return None
    matches = set()
    for root in archive_roots():
        if not root.is_dir():
            continue
        for episode in root.iterdir():
            candidate = episode/name
            if not episode.is_dir() or not candidate.is_file():
                continue
            st = candidate.stat()
            if media_path.is_file() and st.st_size != media_path.stat().st_size:
                continue
            if file_sha(candidate,st.st_size,st.st_mtime_ns) == source["sha256"]:
                matches.add(episode.resolve())
    if len(matches) == 1:
        return matches.pop()
    return None


def package_root(pid, project=None):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", pid):
        raise HTTPException(422, "项目编号无效。")
    if project is None:
        project = read_project(pid)
    track = project.get("track") or {}
    studio_config = (track.get("asr") or {}).get("studio") or {}
    source_id = studio_config.get("source_id") or track.get("source_id")
    if source_id:
        try:
            original = studio.source(source_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            # Downloaded shows have an episode folder. Local uploads and restored
            # projects only retain a Studio-owned copy, so use their project folder.
            if original.get("folder") and original.get("sha256") == (project.get("media") or {}).get("sha256"):
                episode = Path(original["folder"]).resolve()
                if episode.is_dir() and episode.is_relative_to((data_dir()/"studio-sources").resolve()):
                    return episode/"中文字幕制作"/"工作稿"/PACKAGE_DIRECTORY
    episode = episode_directory(project)
    if episode:
        return episode/"中文字幕制作"/"工作稿"/PACKAGE_DIRECTORY
    return data_dir() / "projects" / pid / "中文字幕制作" / "工作稿" / PACKAGE_DIRECTORY


@router.post("/packages")
def export(pid: str, body: ExportRequest):
    project = read_project(pid)
    source, rows = media_and_rows(project)
    original = Path(source.get("path") or "")
    if not original.is_file():
        raise HTTPException(409, "项目的同版原片尚未关联或已经移走。")
    chapters = segment_material(body, source, rows)
    origin = working_thai_origin(project)
    if origin:
        for chapter in chapters:
            chapter["thai_origin"] = origin
    options = getattr(body, "options", None)
    if options and any(options.model_dump().values()):
        return v4.export_package(pid, project, source, rows, chapters, options)
    owned = [cue for chapter in chapters for cue in chapter["cues"] if cue["owned"]]
    thai_count = sum(bool(cue["source_text"]) for cue in owned)
    if not thai_count:
        raise HTTPException(422, "请先生成或核实整片的泰文话轮，再导出原声切片。")
    base = package_base_id(source["sha256"], source["selected_audio_track"], chapters)
    parent = package_root(pid)
    parent.mkdir(parents=True, exist_ok=True)
    cache = data_dir() / "projects" / pid / "gemini-audio-cache"
    cache.mkdir(parents=True, exist_ok=True)
    copy_number = 0
    while True:
        package_id = copy_id(base, copy_number)
        destination = parent / package_id
        if destination.exists():
            if ((destination / v4.FULL_FILM_PROMPT_FILE).is_file() and
                    verified_files(destination, package_id, cache, require_clean_folder=True)):
                break
            # Preserve a working folder edited by the translator. The next
            # export selects the first still-clean copy on subsequent requests.
            copy_number += 1
            continue
        stat = original.stat()
        if file_sha(original, stat.st_size, stat.st_mtime_ns) != source["sha256"]:
            raise HTTPException(409, "原片内容已变化，请重新关联后创建切片。")
        with tempfile.TemporaryDirectory(dir=parent) as staging:
            folder = Path(staging) / "package"
            folder.mkdir()
            write_package(folder, source, chapters, package_id, cache, copy_number)
            try:
                os.rename(folder, destination)
                break
            except OSError:
                if not destination.is_dir():
                    raise
    from .project_removal import register_package
    register_package(pid, destination)
    return {"package_id": package_id, "path": str(destination), "parts": len(chapters),
            "cue_count": len(owned), "thai_count": thai_count,
            "confirmed_speaker_count": sum(bool(cue.get("speaker")) for cue in owned)}


@router.get("/packages/{package_id}/download")
def download(pid: str, package_id: str):
    if not re.fullmatch(r"[0-9a-f]{24}", package_id):
        raise HTTPException(404, "找不到原声交接包。")
    folder = package_root(pid) / package_id
    if not folder.is_dir():
        raise HTTPException(404, "找不到原声交接包，请重新生成。")
    cache = data_dir() / "projects" / pid / "gemini-audio-cache"
    files = verified_files(folder, package_id, cache, require_clean_folder=False)
    if files is None:
        raise HTTPException(409, "交接文件已更新或格式过旧，请重新生成原声交接包。")

    def archive(path):
        with zipfile.ZipFile(path, "w", allowZip64=True) as output:
            for name in files:
                output.write(folder / name, name)
    return studio.temporary_response(archive, f"Gemini-{package_id}.zip", "application/zip")
