"""Human-enrolled local voices. Reference audio and embeddings live outside project revisions."""
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import threading
import wave

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import studio_audio
from .media import linked_media_available
from .store import connect, data_dir, mutate_project, now, read_project, segment, uid

router = APIRouter(prefix="/api/studio")
# Conservative suggestion gates until a held-out episode has reviewed labels.
MIN_SCORE = 0.65
MIN_MARGIN = 0.10
_decode_lock = threading.Lock()
GENERIC = {"", "未确认", "未知", "听不清", "工作人员", "画外工作人员", "画外音", "画外", "旁白",
           "staff", "voiceover", "narrator", "unknown", "lumi", "露米", "主持人", "粉丝", "嘉宾"}
CLUSTER_LABEL = re.compile(r"(?:speaker|spk)[_ -]*\d+", re.I)
UNKNOWN_SPEAKERS = {"", "未确认", "未知", "听不清", "未识别", "unknown", "unassigned"}


class CurrentCue(BaseModel):
    revision: int = Field(ge=1)


class MatchCue(CurrentCue):
    include_same_media: bool = False


class ClusterOptions(BaseModel):
    include_same_media: bool = False


class ApplyCluster(BaseModel):
    cluster_id: str = Field(min_length=1, max_length=100)
    speaker: str = Field(min_length=1,max_length=100)
    only_empty: bool = True
    base_document_revision: int = Field(ge=1)


class DraftSpeakerAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cluster_id: str = Field(min_length=1, max_length=100)
    speaker: str = Field(min_length=1, max_length=100)


class ApplyDraftSpeakers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_document_revision: int = Field(ge=1)
    assignments: list[DraftSpeakerAssignment] = Field(min_length=1, max_length=5000)


class Enrollment(CurrentCue):
    performer: str = Field(min_length=1, max_length=80)
    confirmed_clean_single: bool
    tone: str = Field(default="", max_length=60)


class VoiceTone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tone: str = Field(max_length=60)


class AuditPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offset: int = Field(default=0, ge=0)
    document_revision: int | None = Field(default=None, ge=0)
    library_revision: str | None = Field(default=None, min_length=64, max_length=64)


AUDIT_PAGE_SIZE = 64


def library():
    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_voice_samples (
        id TEXT PRIMARY KEY, performer TEXT NOT NULL, cue_speaker TEXT NOT NULL,
        project_id TEXT NOT NULL, source_name TEXT NOT NULL, media_sha TEXT NOT NULL,
        track INTEGER NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
        model TEXT NOT NULL, vector TEXT NOT NULL, pcm BLOB NOT NULL, created TEXT NOT NULL,
        tone TEXT NOT NULL DEFAULT '',
        UNIQUE(media_sha,track,start_ms,end_ms,model))""")
    if "tone" not in {row["name"] for row in conn.execute("PRAGMA table_info(studio_voice_samples)")}:
        try:
            conn.execute("ALTER TABLE studio_voice_samples ADD COLUMN tone TEXT NOT NULL DEFAULT ''")
        except sqlite3.OperationalError as exc:
            # Another Studio request may have finished the same upgrade.
            if "duplicate column name: tone" not in str(exc).lower():
                conn.close()
                raise
    return conn


@lru_cache(maxsize=4)
def model_id(path, size, modified):
    with path.open("rb") as handle:
        return f"{path.stem}@{hashlib.file_digest(handle, 'sha256').hexdigest()}"


def current_model():
    path = studio_audio.EMBEDDING
    if not path.is_file() or not studio_audio.PYTHON.is_file():
        raise HTTPException(503, "请先安装本机 Studio 语音环境及 ERes2Net 声音特征模型。")
    stat = path.stat()
    return model_id(path, stat.st_size, stat.st_mtime_ns)


def current(pid, sid, revision):
    project = read_project(pid)
    cue = segment(project, sid)
    if cue["revision"] != revision:
        raise HTTPException(409, "这句已经修改，请重新核对当前发言。")
    media = project.get("media") or {}
    if not media.get("sha256") or media.get("selected_audio_track") is None:
        raise HTTPException(422, "请先关联带所选音轨的原片。")
    if sid in overlapping_cues(dialogue_cues(project)):
        cue = cue | {"overlap": True}
    return media, cue


def audio_issue(cue):
    evidence = cue.get("voice_evidence") or {}
    if cue.get("kind", "dialogue") != "dialogue":
        return "请使用对白，跳过花字、译注和歌词。"
    if cue["overlap"] or evidence.get("stem") or len(evidence.get("candidates", [])) > 1:
        return "这句有抢话，请回听原声与分轨。"
    if cue["unclear"]:
        return "这句标为听不清，请回听原声。"
    if not 2000 <= cue["end_ms"] - cue["start_ms"] <= 30000 or cue["start_ms"] < 0:
        return "请选择 2 至 30 秒的清晰单人发言。"
    return ""


def aligned_pcm(media, *, cache_dir=None):
    """Decode once per source and track; subsequent reads seek directly to sample offsets."""
    path = Path(media.get("path") or "")
    if not path.is_file():
        raise HTTPException(404, "找不到本机原片，请重新关联。")
    if not linked_media_available(media):
        raise HTTPException(409, "原片已变更，请重新关联后核对。")
    stat = path.stat()
    key = (media["sha256"], media["selected_audio_track"], stat.st_size, stat.st_mtime_ns)
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    cache = cache_dir if cache_dir is not None else data_dir() / "voice-audio-cache-v1"
    target = cache / (digest + ".pcm")
    if target.is_file():
        return target
    with _decode_lock:
        if target.is_file():
            return target
        cache.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as handle:
            pending = Path(handle.name)
        try:
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-copyts", "-start_at_zero", "-i", str(path), "-map", f"0:{media['selected_audio_track']}",
                "-vn", "-af", "aresample=16000:async=1:first_pts=0", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", "-f", "s16le", str(pending)], check=True, capture_output=True, timeout=1800)
            if not pending.stat().st_size:
                raise HTTPException(422, "所选原片音轨为空。")
            if not target.is_file():
                pending.replace(target)
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(422, "无法准备对齐原片起点的 16 kHz 工作音轨。") from exc
        finally:
            pending.unlink(missing_ok=True)
    return target


def sample_and_vector(media, cue):
    start, end = cue["start_ms"], cue["end_ms"]
    track = aligned_pcm(media)
    try:
        with track.open("rb") as handle:
            handle.seek(start * 32)
            audio = handle.read((end - start) * 32)
        if len(audio) != (end - start) * 32:
            raise HTTPException(422, "所选区间没有完整原声，请核对起止时间。")
        encoded = subprocess.run([str(studio_audio.PYTHON), "-X", "utf8",
            str(studio_audio.ROOT / "scripts/studio_voice_embedding.py"), str(studio_audio.EMBEDDING)],
            input=audio, check=True, capture_output=True, timeout=60)
        vector = json.loads(encoded.stdout)
        if vector is not None and (not vector or not all(math.isfinite(n) for n in vector)):
            raise ValueError("Invalid embedding")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "无法提取该段音色，请核对音轨、音量和本机模型。") from exc
    return audio, vector


FIELDS = "id,performer,cue_speaker,project_id,source_name,media_sha,track,start_ms,end_ms,model,created,tone"


@router.get("/voice-samples")
def samples():
    with closing(library()) as conn:
        return [dict(row) for row in conn.execute(f"SELECT {FIELDS} FROM studio_voice_samples ORDER BY performer,created DESC")]


@router.patch("/voice-samples/{sample_id}")
def update_tone(sample_id: str, body: VoiceTone):
    tone = body.tone.strip()
    with closing(library()) as conn, conn:
        changed = conn.execute("UPDATE studio_voice_samples SET tone=? WHERE id=?", (tone, sample_id))
        if not changed.rowcount:
            raise HTTPException(404, "这段声音样本已移除。")
    return {"id": sample_id, "tone": tone}


@router.post("/projects/{pid}/segments/{sid}/voice-sample")
def enroll(pid: str, sid: str, body: Enrollment):
    media, cue = current(pid, sid, body.revision)
    performer = body.performer.strip()
    if (not performer or performer.casefold() in GENERIC or
            re.fullmatch(r"(?:speaker|spk|声音|说话人)[\s_#-]*\d+", performer, re.IGNORECASE)):
        raise HTTPException(422, "请填写实际发声者的姓名或个人专属名字。")
    if not body.confirmed_clean_single or cue["review_status"] != "reviewed" or cue["speaker"].strip() in ("", "未确认"):
        raise HTTPException(422, "请先核实这句的说话人、标为已审，并确认只有一个人的清晰原声。")
    issue = audio_issue(cue)
    if issue:
        raise HTTPException(422, issue)
    model = current_model()
    pcm, vector = sample_and_vector(media, cue)
    if vector is None:
        raise HTTPException(422, "当前发言没有可用音色，请选择另一段清晰的单人原声。")
    origin = (media["sha256"], media["selected_audio_track"], cue["start_ms"], cue["end_ms"], model)
    with closing(library()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # Re-check inside the transaction in case the user edited/relinked during inference.
        from .store import _read
        latest = _read(conn, pid)
        latest_cue = segment(latest, sid)
        new_media = latest.get("media") or {}
        if (latest_cue["revision"] != body.revision or new_media.get("sha256") != origin[0]
                or new_media.get("selected_audio_track") != origin[1]
                or sid in overlapping_cues(dialogue_cues(latest))):
            raise HTTPException(409, "发言或原片已经修改，请重新确认。")
        old = conn.execute("SELECT id,performer FROM studio_voice_samples WHERE "
            "media_sha=? AND track=? AND start_ms=? AND end_ms=? AND model=?", origin).fetchone()
        if old:
            if old["performer"] != performer:
                raise HTTPException(409, "这一段原声已登记到其他人物名下，请先移除错误样本。")
            return {"id": old["id"]}
        sample_id = uid()
        conn.execute("""INSERT INTO studio_voice_samples
                (id,performer,cue_speaker,project_id,source_name,media_sha,track,start_ms,end_ms,model,vector,pcm,created,tone)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (sample_id, performer, cue["speaker"], pid,
            media.get("filename") or latest["name"], *origin, json.dumps(vector), pcm, now(), body.tone.strip()))
        return {"id": sample_id}


@router.get("/voice-samples/{sample_id}/audio")
def audition(sample_id: str):
    with closing(library()) as conn:
        row = conn.execute("SELECT pcm FROM studio_voice_samples WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise HTTPException(404, "这段声音样本已移除。")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(row[0])
    return Response(output.getvalue(), media_type="audio/wav", headers={"Cache-Control":"no-store"})


@router.delete("/voice-samples/{sample_id}", status_code=204)
def remove(sample_id: str):
    with closing(library()) as conn, conn:
        conn.execute("DELETE FROM studio_voice_samples WHERE id=?", (sample_id,))
    return Response(status_code=204)


def match(vector, references):
    groups = defaultdict(list)
    for row in references:
        groups[row["performer"]].append((row["id"], json.loads(row["vector"])))
    rankings = []
    for name, voices in groups.items():
        center = [sum(column) for column in zip(*(ref for _, ref in voices), strict=True)]
        norm = math.sqrt(sum(n*n for n in center))
        if not norm:
            continue
        score = sum(a*b for a,b in zip(vector, center, strict=True)) / norm
        closest = max(voices, key=lambda item: sum(a*b for a,b in zip(vector, item[1], strict=True)))
        rankings.append((score, name, closest[0]))
    rankings.sort(reverse=True)
    if not rankings or rankings[0][0] < MIN_SCORE:
        return {"candidate": None, "reason": "未确认：与已登记人物的音色匹配不足。"}
    score, name, sample_id = rankings[0]
    if len(rankings) > 1 and score - rankings[1][0] < MIN_MARGIN:
        return {"candidate": None, "reason": "未确认：两位候选的音色过于接近。"}
    return {"candidate": name, "score": round(score, 3), "sample_id": sample_id}


@router.post("/projects/{pid}/segments/{sid}/voice-match")
def suggest(pid: str, sid: str, body: MatchCue):
    media, cue = current(pid, sid, body.revision)
    issue = audio_issue(cue)
    if issue:
        return {"candidate": None, "reason": "未确认：" + issue}
    model = current_model()
    with closing(library()) as conn:
        rows = reference_rows(conn, model, media, [cue], getattr(body, "include_same_media", False))
    if not rows:
        return {"candidate": None, "reason": "所选范围内没有独立的同模型登记样本。"}
    _, vector = sample_and_vector(media, cue)
    if vector is None:
        return {"candidate": None, "reason": "未确认：没有取得可用音色，请回听原声。"}
    return match(vector, rows)


def reference_rows(conn, model, media, cues, include_same):
    cols = "SELECT id,performer,vector,media_sha,track,start_ms,end_ms FROM studio_voice_samples WHERE model=?"
    if not include_same:
        return conn.execute(cols + " AND media_sha!=?", (model, media["sha256"])).fetchall()
    return [r for r in conn.execute(cols,(model,)) if not (
        r["media_sha"] == media["sha256"] and r["track"] == media["selected_audio_track"] and
        any(r["start_ms"] < c["end_ms"] and r["end_ms"] > c["start_ms"] for c in cues))]


def audit_references(media_sha, *, include_pcm):
    # Re-encode PCM with both current models, never mix vector spaces from older registrations.
    columns = "id, performer, media_sha, track, start_ms, end_ms, tone"
    with closing(library()) as conn:
        records = conn.execute(
            f"SELECT {columns}{', pcm' if include_pcm else ''} FROM studio_voice_samples "
            "WHERE media_sha != ? ORDER BY id", (media_sha,))
        rows = [dict(r) for r in records]
    signature = [[v for k, v in r.items() if k != "pcm"] for r in rows]
    revision = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    return revision, rows


def overlapping_cues(cues):
    """Find both sides of an overlap, including nested intervals and page boundaries."""
    latest = None
    overlaps = set()
    for cue in cues:
        if latest is not None and latest["end_ms"] > cue["start_ms"]:
            overlaps.update((latest["segment_id"], cue["segment_id"]))
        if latest is None or latest["end_ms"] < cue["end_ms"]:
            latest = cue
    return overlaps


def dialogue_cues(project):
    return sorted((s for s in project["segments"] if not s.get("deleted")
                   and s.get("kind", "dialogue") == "dialogue"),
                  key=lambda s: (s["start_ms"], s["end_ms"]))


def audit_issue(cue, overlaps, duration):
    if cue["segment_id"] in overlaps:
        return "字幕与另一句重叠，请连同前后原声核对换人时间。"
    if duration and cue["end_ms"] > duration:
        return "字幕超出原片，请核对时间。"
    if cue["end_ms"] - cue["start_ms"] < 2000:
        return "不足两秒，请连听前后两秒，核对短应答和叠话。"
    return audio_issue(cue)


def audit_status(speaker, candidate):
    if not candidate:
        return "unknown"
    current_name = speaker.casefold().strip()
    if current_name in UNKNOWN_SPEAKERS or CLUSTER_LABEL.fullmatch(current_name):
        return "suggestion"
    return "match" if current_name == candidate.casefold() else "conflict"


@router.post("/projects/{pid}/voice-audit")
def audit_voices(pid: str, body: AuditPage):
    """Read-only cross-recording checks, including already reviewed dialogue."""
    from . import studio_voice_engine

    project = read_project(pid)
    revision = project["document_revision"]
    media = project.get("media") or {}
    if not media.get("sha256") or media.get("selected_audio_track") is None:
        raise HTTPException(422, "请先关联同版原片与音轨。")
    if not linked_media_available(media):
        raise HTTPException(409, "原片已移动或变更，请重新关联后核对。")
    if body.offset and (body.document_revision is None or not body.library_revision):
        raise HTTPException(422, "继续复核需要原有的字幕和样本库版本。")
    if body.document_revision is not None and body.document_revision != revision:
        raise HTTPException(409, "字幕已变更，请重新复核。")
    lib_rev, refs = audit_references(media["sha256"], include_pcm=True)
    if body.library_revision and lib_rev != body.library_revision:
        raise HTTPException(409, "参考声音已变更，请重新复核。")
    if len({ref["performer"].strip().casefold() for ref in refs}) < 2:
        raise HTTPException(422, "排除本片后，至少需要两位不同发声者的参考样本。")

    cues = dialogue_cues(project)
    overlaps = overlapping_cues(cues)
    rows, spans, selected = [], [], []
    for cue in cues[body.offset:body.offset + AUDIT_PAGE_SIZE]:
        issue = audit_issue(cue, overlaps, media.get("duration_ms"))
        row = dict(sid=cue["segment_id"], start_ms=cue["start_ms"], end_ms=cue["end_ms"],
                   speaker=cue["speaker"], status="timing", reason=issue,
                   candidate=None, sample_id=None, scores=[])
        rows.append(row)
        if not issue:
            spans.append((cue["start_ms"], cue["end_ms"]))
            selected.append(row)
    if spans:
        results = studio_voice_engine.compare(media, spans, refs)
        tones = {ref["id"]: ref["tone"] for ref in refs}
        for row, result in zip(selected, results, strict=True):
            row.update(result)
            if row["sample_id"]:
                row["sample_tone"] = tones[row["sample_id"]]
            row["status"] = audit_status(row["speaker"], row["candidate"])
        # The editor, relink dialog or library may have changed during a slow batch.
        latest = read_project(pid)
        current_media = latest.get("media") or {}
        if (latest["document_revision"] != revision or not linked_media_available(current_media)
                or any(current_media.get(k) != media[k] for k in ("sha256", "selected_audio_track"))
                or audit_references(media["sha256"], include_pcm=False)[0] != lib_rev):
            raise HTTPException(409, "字幕、原片或参考声音已变更，请重新复核。")
    end = body.offset + len(rows)
    return dict(document_revision=revision, library_revision=lib_rev, total=len(cues),
                next_offset=end if end < len(cues) else None, rows=rows)


def cluster_members(project):
    provenance = (project.get("track") or {}).get("asr") or {}
    media = project.get("media") or {}
    if media and any(provenance.get(origin) is not None and provenance[origin] != media.get(current)
                     for origin, current in (("media_sha256", "sha256"), ("audio_track", "selected_audio_track"))):
        return {}
    groups = defaultdict(list)
    cues = dialogue_cues(project)
    overlaps = overlapping_cues(cues)
    for cue in cues:
        evidence = cue.get("voice_evidence") or {}
        labels = evidence.get("candidates") or ()
        if len(labels) != 1 or not isinstance(labels[0], str) or not CLUSTER_LABEL.fullmatch(labels[0]):
            continue
        if (audit_issue(cue, overlaps, media.get("duration_ms")) or cue.get("timing_changed")
                or any(evidence.get(key, cue[key]) != cue[key] for key in ("start_ms", "end_ms"))):
            continue
        groups[labels[0]].append(cue)
    return groups


def needs_speaker(cue):
    return (not cue.get("deleted") and cue.get("kind", "dialogue") == "dialogue"
            and cue["review_status"] != "reviewed" and not cue.get("speaker", "").strip())


def draft_speaker_groups(project):
    groups = []
    for label, cues in sorted(cluster_members(project).items()):
        members = [cue for cue in cues if cue.get("source_text", "").strip()]
        if not members:
            continue
        known = {}
        for cue in members:
            name = cue.get("speaker", "").strip()
            if (cue["review_status"] == "reviewed" and name.casefold() not in UNKNOWN_SPEAKERS
                    and not CLUSTER_LABEL.fullmatch(name)):
                known.setdefault(name.casefold(), name)
        missing = [cue for cue in members if needs_speaker(cue)]
        representative = min(members, key=lambda cue: (bool(audio_issue(cue)),
            abs(cue["end_ms"] - cue["start_ms"] - 5000), cue["start_ms"]))
        conflicting = len(known) > 1
        groups.append(dict(cluster_id=label, total_cues=len(members), unassigned_cues=len(missing),
            draft_cue_ids=[] if conflicting else [cue["segment_id"] for cue in missing],
            suggestion=next(iter(known.values())) if len(known) == 1 else None,
            basis="conflicting" if conflicting else "reviewed" if known else "unidentified",
            representative_sid=representative["segment_id"]))
    return groups


@router.get("/projects/{pid}/draft-speakers")
def draft_speakers(pid: str):
    project = read_project(pid)
    groups = draft_speaker_groups(project)
    unresolved = sum(map(needs_speaker, project["segments"])) - sum(len(group["draft_cue_ids"]) for group in groups)
    return dict(document_revision=project["document_revision"], groups=groups, unresolved_cues=unresolved)


@router.post("/projects/{pid}/draft-speakers")
def apply_draft_speakers(pid: str, body: ApplyDraftSpeakers):
    from .main import invalidate_candidates, valid_speaker

    assignments = {entry.cluster_id: entry.speaker.strip() for entry in body.assignments}
    if len(assignments) != len(body.assignments):
        raise HTTPException(422, "同一声音组只能填写一个说话人。")
    if any(name.casefold() in UNKNOWN_SPEAKERS or not valid_speaker(name) or CLUSTER_LABEL.fullmatch(name)
           for name in assignments.values()):
        raise HTTPException(422, "请核对要填入的说话人姓名或称呼。")

    def edit(project):
        if project["document_revision"] != body.base_document_revision:
            raise HTTPException(409, "项目已修改，请刷新说话人初稿。")
        groups = {group["cluster_id"]: group["draft_cue_ids"] for group in draft_speaker_groups(project)}
        if any(not groups.get(label) for label in assignments):
            raise HTTPException(409, "所选声音组没有可批填的发言，或人物存在冲突。")
        names = {sid: name for label, name in assignments.items() for sid in groups[label]}
        for cue in project["segments"]:
            if cue["segment_id"] in names:
                cue.update(speaker=names[cue["segment_id"]], review_status="needs_review", revision=cue["revision"] + 1)
        invalidate_candidates(project, set(names))
        return {"applied": len(names)}

    return mutate_project(pid, "human", "apply_draft_speakers", edit)


@router.post("/projects/{pid}/voice-match-clusters")
def match_clusters(pid: str, body: ClusterOptions):
    project = read_project(pid)
    media = project.get("media") or {}
    if not media.get("sha256") or media.get("selected_audio_track") is None:
        raise HTTPException(422, "请先关联同版原片与音轨")
    groups = cluster_members(project)
    model = current_model() if groups else ""
    result = []
    with closing(library()) as conn:
        for label, members in sorted(groups.items()):
            clean = [c for c in members if c["end_ms"]-c["start_ms"] <= 15000 and not audio_issue(c)]
            if body.include_same_media:
                # Keep a reviewed early-scene enrollment available as an independent reference for later unknown turns.
                unreviewed = [c for c in clean if c["review_status"] != "reviewed"]
                if unreviewed:
                    clean = unreviewed
            clean.sort(key=lambda c: (abs(c["end_ms"]-c["start_ms"]-5000), c["start_ms"]))
            clean = clean[:8]
            refs = reference_rows(conn, model, media, clean, body.include_same_media) if clean else []
            vectors = []
            if refs:
                for cue in clean:
                    _, vector = sample_and_vector(media, cue)
                    if vector:
                        vectors.append(vector)
            suggestion = {"candidate":None, "reason":"缺少清晰单人代表句或独立参考音"}
            if vectors:
                center = [sum(c) for c in zip(*vectors, strict=True)]
                norm = math.sqrt(sum(v*v for v in center))
                if norm:
                    suggestion = match([v/norm for v in center], refs)
            result.append(dict(cluster_id=label,total_cues=len(members),
                unassigned_cues=sum(not c.get("speaker", "").strip() and c["review_status"] != "reviewed" for c in members),
                sampled_cues=len(vectors),representative_cue_ids=[c["segment_id"] for c in clean],
                representatives=[dict(sid=c["segment_id"],revision=c["revision"],start_ms=c["start_ms"]) for c in clean],
                **suggestion))
    return {"document_revision":project["document_revision"], "clusters":result}


@router.get("/projects/{pid}/segments/{sid}/voice-audition")
def cue_audio(pid: str, sid: str, revision: int):
    media, cue = current(pid,sid,revision)
    if audio_issue(cue):
        raise HTTPException(422,"当前句不符合单人试听条件")
    size = (cue["end_ms"] - cue["start_ms"]) * 32
    with aligned_pcm(media).open("rb") as source:
        source.seek(cue["start_ms"] * 32)
        samples = source.read(size)
    if len(samples) != size:
        raise HTTPException(422,"当前区间原声不完整")
    output = io.BytesIO()
    with wave.open(output,"wb") as writer:
        writer.setparams((1,2,16000,0,"NONE","not compressed"))
        writer.writeframes(samples)
    return Response(output.getvalue(),media_type="audio/wav",headers={"Cache-Control":"no-store"})


@router.post("/projects/{pid}/apply-cluster-speaker")
def apply_cluster(pid: str, body: ApplyCluster):
    from .main import invalidate_candidates, valid_speaker
    speaker = body.speaker.strip()
    if not speaker or not valid_speaker(speaker) or CLUSTER_LABEL.fullmatch(speaker):
        raise HTTPException(422,"请核对要填入的姓名")
    def edit(project):
        if project["document_revision"] != body.base_document_revision:
            raise HTTPException(409,"项目已修改，请刷新聚类结果")
        members = cluster_members(project).get(body.cluster_id)
        if not members:
            raise HTTPException(404,"找不到当前声音聚类")
        changed = set()
        for c in members:
            if c["review_status"] == "reviewed" or c.get("speaker") == speaker or (body.only_empty and c.get("speaker","").strip()):
                continue
            c.update(speaker=speaker, review_status="needs_review", revision=c["revision"]+1)
            changed.add(c["segment_id"])
        if not changed:
            raise HTTPException(409,"没有可批填的发言")
        invalidate_candidates(project, changed)
        return {"applied":len(changed)}
    return mutate_project(pid,"human","apply_voice_cluster",edit)
