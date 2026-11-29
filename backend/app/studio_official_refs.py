"""Keep original subtitles and the editor's audio-based decisions on separate records."""
from bisect import bisect_left, bisect_right
import hashlib
import json
from typing import Literal
import unicodedata

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .media import linked_media_available
from .store import check_revision, mutate_project, now, read_project, segment
from .studio_caption_origin import thai_caption
from .subtitles import has_thai_source, live_segments, new_segment


router = APIRouter(prefix="/api/studio/projects/{pid}")
Status = Literal["verified", "corrected", "disputed"]


def official_thai(track):
    if track.get("source_type") != "official" or not thai_caption(track.get("language")):
        return False
    machine_sources = ("platform_auto", "auto_translation", "external_asr", "local_asr")
    return all(track.get(field) not in machine_sources for field in ("original_source_type", "imported_source_type"))


def same_media(project, track):
    checksum = (project.get("media") or {}).get("sha256")
    return bool(checksum and checksum == track.get("media_sha256"))


def timed(row):
    start, end = row.get("start_ms"), row.get("end_ms")
    return type(start) is int and type(end) is int and 0 <= start < end and not row.get("deleted")


def reference_text(row):
    # Earlier read-only tracks can use "text" and can lack timing on some rows.
    text = row.get("source_text") or row.get("text", "")
    return text if isinstance(text, str) else ""


class IntervalIndex:
    """Use the maximum prior end, since subtitles can nest or overlap."""

    def __init__(self, rows):
        self.rows = sorted((r for r in rows if timed(r)), key=lambda r: (r["start_ms"], r["end_ms"]))
        self.starts = [r["start_ms"] for r in self.rows]
        self.ends = []
        latest = -1
        for r in self.rows:
            latest = max(latest, r["end_ms"])
            self.ends.append(latest)

    def overlapping(self, start, end):
        lo = bisect_right(self.ends, start)
        hi = bisect_left(self.starts, end)
        return [r for r in self.rows[lo:hi] if r["end_ms"] > start]


def matched_rows(track, cue):
    return IntervalIndex(track.get("segments", [])).overlapping(cue["start_ms"], cue["end_ms"])


def signature(project, cue, track, rows):
    media = project.get("media") or {}
    values = [media.get("sha256"), media.get("selected_audio_track"), track["track_id"],
              track.get("sha256"), track.get("media_sha256"), track.get("source_type"), track.get("language"),
              cue["start_ms"], cue["end_ms"], cue["source_text"], cue.get("source_revision"),
              [[r["start_ms"], r["end_ms"], reference_text(r)] for r in rows]]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def current_decision(project, cue, track, rows=None, *, audio=None):
    record = (cue.get("reference_audits") or {}).get(track.get("track_id"))
    if not record or not same_media(project, track) or not official_thai(track):
        return None
    if not (audio if audio is not None else audio_available(project)):
        return None
    if rows is None:
        rows = matched_rows(track, cue)
    return record if record["signature"] == signature(project, cue, track, rows) else None


def official_review_flags(project, ordered):
    flags = {}
    if not has_thai_source(project):
        return flags
    audio = None
    for track in project.get("reference_tracks", []):
        if not official_thai(track) or not same_media(project, track) or not track.get("track_id"):
            continue
        if audio is None:
            audio = audio_available(project)
        index = IntervalIndex(track.get("segments", []))
        for cue in ordered:
            if cue.get("deleted") or cue.get("kind") in ("screen", "note"):
                continue
            rows = index.overlapping(cue["start_ms"], cue["end_ms"])
            current = current_decision(project, cue, track, rows, audio=audio)
            if current and current["status"] != "disputed":
                continue
            reasons = flags.setdefault(cue["segment_id"], [])
            if current:
                code = "official_disputed"
            elif track["track_id"] in (cue.get("reference_audits") or {}):
                code = "official_stale"
            else:
                code = "official_pending"
            for flag in ([code] if rows else [code, "official_gap"]):
                if flag not in reasons:
                    reasons.append(flag)
    return flags


class StoredAudit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Status
    note: str = Field(max_length=1000)
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_at: str = Field(max_length=100)


def validate_reference_audits(cue):
    audits = cue.get("reference_audits", {})
    if not isinstance(audits, dict) or len(audits) > 1000:
        raise HTTPException(422, "参考字幕审核记录无效。")
    for tid, decision in audits.items():
        if not isinstance(tid, str) or not 0 < len(tid) <= 200:
            raise HTTPException(422, "参考轨标识无效。")
        try:
            StoredAudit.model_validate(decision)
        except ValueError as exc:
            raise HTTPException(422, "参考字幕审核字段无效。") from exc


def comparable(text):
    return "".join(c for c in unicodedata.normalize("NFC", text).casefold()
                   if unicodedata.category(c)[0] not in ("P", "Z", "C"))


def coverage(rows, cue):
    start, end = cue["start_ms"], cue["end_ms"]
    gaps = []
    cursor = start
    for row in rows:
        if row["start_ms"] > cursor:
            gaps.append([cursor, row["start_ms"]])
        cursor = max(cursor, min(end, row["end_ms"]))
    if cursor < end:
        gaps.append([cursor, end])
    return gaps


def public_row(row):
    return {"start_ms": row["start_ms"], "end_ms": row["end_ms"], "source_text": reference_text(row)}


def audio_available(project):
    media = project.get("media") or {}
    return bool(media.get("status") != "missing" and media.get("selected_audio_track") is not None
                and media.get("path") and linked_media_available(media))


@router.get("/segments/{sid}/reference-audit")
def cue_report(pid: str, sid: str):
    p = read_project(pid)
    cue = segment(p, sid)
    working_thai = has_thai_source(p) and cue.get("kind") not in ("screen", "note")
    source_index = IntervalIndex(s for s in live_segments(p) if s.get("kind") not in ("screen", "note"))
    results = []
    audio = audio_available(p)
    start, end = cue["start_ms"], cue["end_ms"]
    for track in p.get("reference_tracks", []):
        index = IntervalIndex(track.get("segments", []))
        rows = index.overlapping(start, end)
        official = official_thai(track)
        bound = same_media(p, track)
        saved = (cue.get("reference_audits") or {}).get(track.get("track_id"))
        current = current_decision(p, cue, track, rows, audio=audio)
        gaps = coverage(rows, cue)
        crosses_turns = any(len(source_index.overlapping(r["start_ms"], r["end_ms"])) > 1 for r in rows)
        hints = []
        if not rows:
            hints.append("该时段没有相交参考字幕。")
        else:
            if len(rows) > 1:
                hints.append(f"本话轮对应 {len(rows)} 条参考字幕。")
            if crosses_turns:
                hints.append("参考字幕跨过多条工作话轮，可连前后句听校。")
            if official and working_thai and not crosses_turns:
                same_words = comparable("".join(reference_text(r) for r in rows)) == comparable(cue["source_text"])
                hints.append("工作泰文与参考文字一致，仍需听原声。" if same_words
                             else "工作泰文与参考文字有差异，请核对原声。")
            deltas = rows[0]["start_ms"] - start, max(r["end_ms"] for r in rows) - end
            if max(abs(n) for n in deltas) >= 750:
                hints.append(f"参考相对本句起点 {deltas[0]:+d} ms、终点 {deltas[1]:+d} ms。")
            if any(b - a >= 500 for a, b in gaps):
                hints.append("参考字幕只覆盖了本句的部分时段。")
        near = []
        if official and not rows:
            around = index.overlapping(max(0, start - 2000), end + 2000)
            before = max((r for r in around if r["end_ms"] <= start), key=lambda r: r["end_ms"], default=None)
            after = min((r for r in around if r["start_ms"] >= end), key=lambda r: r["start_ms"], default=None)
            near = [public_row(r) for r in (before, after) if r]
        results.append({
            "track_id": track.get("track_id"), "filename": track.get("filename", ""),
            "source_type": str(track.get("source_type") or "unknown"), "language": str(track.get("language") or "unknown"),
            "source_note": track.get("source_note", ""), "official_thai": official, "same_media": bound,
            "rows": [public_row(r) for r in rows], "nearby": near, "hints": hints,
            "decision": saved, "stale": bool(saved and not current),
            "signature": signature(p, cue, track, rows) if official and bound and track.get("track_id") else "",
        })
    return {"revision": cue["revision"], "audio_available": audio, "tracks": results,
            "working_thai": working_thai}


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    base_revision: int = Field(ge=1)
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Status
    note: str = Field(default="", max_length=1000)
    corrected_thai: str | None = Field(default=None, max_length=16000)


@router.put("/segments/{sid}/reference-audit/{track_id}")
def save_review(pid: str, sid: str, track_id: str, body: Review):
    def change(p):
        cue = segment(p, sid)
        check_revision(cue, body.base_revision)
        if not has_thai_source(p) or cue.get("kind") in ("screen", "note"):
            raise HTTPException(422, "请在泰语对白或歌词工作话轮中记录原声听校。")
        track = next((t for t in p.get("reference_tracks", []) if t.get("track_id") == track_id), None)
        if not track or not official_thai(track) or not same_media(p, track):
            raise HTTPException(422, "听校结论需要同一版原片的官方泰文参考。")
        if not audio_available(p):
            raise HTTPException(409, "请先关联带所选泰语音轨的同版原片。")
        rows = matched_rows(track, cue)
        if signature(p, cue, track, rows) != body.signature:
            raise HTTPException(409, "原声、话轮或参考轨已经变化，请重新听校。")
        note = body.note.strip()
        if body.status == "verified" and not rows:
            raise HTTPException(422, "此处没有相交的官方字幕，请记录补漏或待查结论。")
        if body.status in ("corrected", "disputed") and not note:
            raise HTTPException(422, "请写下修正依据或待查问题。")
        if body.corrected_thai is not None:
            if body.status != "corrected" or not body.corrected_thai.strip():
                raise HTTPException(422, "只有按原声修正时可填写修订泰文。")
        if body.corrected_thai is not None and body.corrected_thai.strip() != cue["source_text"]:
            from .main import PatchSegment, apply_segment_patch
            patch = PatchSegment(base_revision=body.base_revision, source_text=body.corrected_thai.strip())
            apply_segment_patch(p, sid, patch)
        else:
            cue["revision"] += 1
        record = {"status": body.status, "note": note, "created_at": now(), "signature": signature(p, cue, track, rows)}
        cue.setdefault("reference_audits", {})[track_id] = record
        return {"segment_id": sid, "track_id": track_id}

    return mutate_project(pid, "human", "review_official_thai", change)


@router.get("/reference-audit/unmatched")
def unmatched(pid: str, offset: int = Query(0, ge=0)):
    p = read_project(pid)
    voices = IntervalIndex(s for s in live_segments(p) if s.get("kind") not in ("screen", "note"))
    rows = []
    for track in p.get("reference_tracks", []):
        if not track.get("track_id") or not official_thai(track) or not same_media(p, track):
            continue
        for idx, row in enumerate(track.get("segments", [])):
            if not timed(row) or voices.overlapping(row["start_ms"], row["end_ms"]):
                continue
            rows.append({**public_row(row), "track_id": track["track_id"], "filename": track.get("filename", ""),
                         "index": idx})
    rows.sort(key=lambda r: (r["start_ms"], r["end_ms"], r["track_id"]))
    return {"rows": rows[offset:offset + 25], "total": len(rows), "revision": p["document_revision"]}


class MissingTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    base_revision: int = Field(ge=1)
    index: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    thai: str = Field(min_length=1, max_length=16000)
    note: str = Field(min_length=1, max_length=1000)


@router.post("/reference-audit/unmatched/{track_id}")
def add_missing(pid: str, track_id: str, body: MissingTurn):
    def change(p):
        if not has_thai_source(p):
            raise HTTPException(422, "请在泰语工作稿中补录原声话轮。")
        if body.base_revision != p["document_revision"]:
            raise HTTPException(409, "项目已修改，重新查看未对应的字幕。")
        track = next((r for r in p.get("reference_tracks", []) if r.get("track_id") == track_id), None)
        if not track or not official_thai(track) or not same_media(p, track) or not audio_available(p):
            raise HTTPException(422, "请先准备同版官方泰文和原声音轨。")
        rows = track.get("segments", [])
        if body.index >= len(rows):
            raise HTTPException(422, "未找到所选原字幕。")
        row = rows[body.index]
        start, end = body.start_ms, body.end_ms
        if (not timed(row) or end <= start or start >= row["end_ms"] or end <= row["start_ms"]
                or end > (p["media"].get("duration_ms") or end)):
            raise HTTPException(422, "请填写与所选字幕相交、在本片内的原声时段。")
        index = IntervalIndex(s for s in live_segments(p) if s.get("kind") not in ("screen", "note"))
        if index.overlapping(row["start_ms"], row["end_ms"]) or index.overlapping(start, end):
            raise HTTPException(409, "这个区间已有工作话轮，请在对应话轮中听校。")
        if not body.thai.strip() or not body.note.strip():
            raise HTTPException(422, "请填写听到的泰文和补录依据。")
        cue = new_segment(start, end, body.thai.strip())
        cue["review_status"] = "needs_review"
        evidence = matched_rows(track, cue)
        cue["reference_audits"] = {track_id: {
            "status": "corrected", "note": body.note.strip(), "created_at": now(),
            "signature": signature(p, cue, track, evidence),
        }}
        p["segments"].append(cue)
        from .main import invalidate_candidates
        invalidate_candidates(p)
        return {"segment_id": cue["segment_id"], "track_id": track_id}

    return mutate_project(pid, "human", "add_audio_verified_missing_turn", change)
