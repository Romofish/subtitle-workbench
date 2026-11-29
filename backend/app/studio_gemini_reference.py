"""Build the speech reference shared by the chapter planner and the Gemini handoff."""
import hashlib
import html
import json
import re

from fastapi import HTTPException

from .studio_official_refs import official_thai, reference_text, same_media

THAI_LETTER = re.compile(r"[ก-ฮ]")
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
ANNOTATIONS = re.compile(r"\[[^\[\]]*\]|【[^【】]*】|〔[^〔〕]*〕|［[^［］]*］|\{[^{}]*\}")
PARENTHETICAL = re.compile(r"\([^()]*\)|（[^（）]*）")
MARKUP = re.compile(r"<[^>\n]*>")
TRANSLATION_START = re.compile(
    r"(?:^|\s+|[|｜/／])(?:初译|初翻|中译|译文|中文|英译|zh(?:-cn|-hans)?|en|english|translation|คำแปล)\s*[:：]",
    re.IGNORECASE,
)
SEPARATORS = re.compile(r"(\s*[/／|｜\t]+\s*)")
# Imported subtitle tracks may already have a speaker label before the dialogue.
LEADING_LABEL = re.compile(r"^[-–—\s]*[^:：\n]{1,80}[:：](?!\d)\s*")
ANONYMOUS = re.compile(
    r"(?:speaker|spk|voice|cluster)[\s#_.:-]*(?:\d+|[a-z](?:\d+)?)|s[\s#_.:-]*\d+|"
    r"(?:说话人|發言人|发言人|声音|音色|分轨|音轨|พูดคนที่)[\s#_-]*[a-z\d一二三四五六七八九十]+",
    re.IGNORECASE,
)
UNKNOWN = {"", "未确认", "未確認", "未知", "待辨", "待确认", "待確認", "不确定", "听不清", "多人",
           "unknown", "unconfirmed", "unidentified", "n/a", "?", "？", "-", "—", "a/b", "ไม่ทราบ"}


def confirmed_speaker(cue):
    """The existing review action confirms the speaker field on this specific turn."""
    if cue.get("review_status") != "reviewed" or cue.get("kind") == "screen":
        return ""
    speaker = (cue.get("speaker") or "").strip()
    if (speaker.casefold() in UNKNOWN or ANONYMOUS.fullmatch(speaker)
            or re.search(r"[?？\r\n]|疑似|待核|未确认|未確認|可能是|不确定|推测", speaker)):
        return ""
    return speaker


def thai_reference(cue, *, keep_thai_labels=False):
    if cue.get("kind") == "screen":
        return ""
    raw = html.unescape(cue.get("source_text") or "")
    raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    raw = MARKUP.sub("", raw)
    lines = []
    for original in raw.splitlines():
        line = TRANSLATION_START.split(original, maxsplit=1)[0]
        if keep_thai_labels:
            line = ANNOTATIONS.sub(lambda m: m[0] if THAI_LETTER.search(m[0]) and not HAN.search(m[0]) else " ", line)
        else:
            line = ANNOTATIONS.sub(" ", line)
        line = PARENTHETICAL.sub(lambda m: " " if HAN.search(m[0]) else m[0], line).strip()
        line = line.lstrip(":：").lstrip()
        # Remove an embedded speaker prefix before projecting the transcript.
        label = LEADING_LABEL.match(line)
        if label and THAI_LETTER.search(line[label.end():]) and not (keep_thai_labels and THAI_LETTER.search(label[0])):
            line = line[label.end():]
        fields = SEPARATORS.split(line)
        selected = []
        for index in range(0, len(fields), 2):
            part = fields[index].strip()
            if THAI_LETTER.search(part) and not HAN.search(part):
                if selected:
                    selected.append(fields[index-1].strip() or " ")
                selected.append(part)
        if selected:
            lines.append(" ".join(selected))
    return "\n".join(lines)


def planning_turns(rows):
    turns = []
    for cue in rows:
        turn = {"start_ms": cue["start_ms"], "end_ms": cue["end_ms"], "th": thai_reference(cue)}
        speaker = confirmed_speaker(cue)
        if speaker:
            turn["speaker"] = speaker
        turns.append(turn)
    return turns


def screen_evidence(project):
    material = []
    for item in project.get("screen_observations", []):
        if not 0 <= item["start_ms"] < item["end_ms"] <= project["media"]["duration_ms"]:
            continue
        material.append({"start_ms": item["start_ms"], "end_ms": item["end_ms"],
                         "thai": thai_reference({"source_text": item.get("original", "")})})
    return material


def working_thai_origin(project):
    primary = project.get("track") or {}
    linked_id = primary.get("reference_track_id")
    linked = next((t for t in project.get("reference_tracks", []) if linked_id and t.get("track_id") == linked_id), {})
    origin = linked if linked_id else primary
    if not (primary.get("official_draft_origin") or
            any(t.get(key) == "official" for t in (primary, linked)
                for key in ("source_type", "imported_source_type", "original_source_type"))):
        if primary.get("source_type") == "auto_translation":
            raise HTTPException(409, "当前工作稿来自平台自动翻译，请使用原声泰文听写稿。")
        if primary.get("source_type") in ("platform_regular", "platform_auto"):
            return primary["source_type"]
        return ""
    if not official_thai(primary) or not official_thai(origin) or not same_media(project, origin):
        raise HTTPException(409, "泰文工作稿取自字幕，请先确认其官方出处及同版原片，或改用独立原声听写稿再交接。")
    return "official"


def official_thai_evidence(project):
    """Project only original Thai text bound to this edition. Credit and notes stay local."""
    media = project.get("media") or {}
    tracks = {}
    for track in project.get("reference_tracks", []):
        if not official_thai(track) or not same_media(project, track):
            continue
        lines = []
        for number, cue in enumerate(track.get("segments", []), 1):
            start, end = cue.get("start_ms"), cue.get("end_ms")
            if (type(start) is not int or type(end) is not int or start < 0 or start >= end
                    or start >= (media.get("duration_ms") or 0) or cue.get("deleted")):
                continue
            thai = thai_reference({"source_text": reference_text(cue)}, keep_thai_labels=True)
            if thai:
                lines.append({"line": number, "start_ms": start, "end_ms": end, "thai": thai})
        if lines:
            checksum = track.get("sha256") or ""
            if not re.fullmatch("[0-9a-f]{64}", checksum):
                checksum = hashlib.sha256(json.dumps(lines, ensure_ascii=False).encode()).hexdigest()
            tracks[checksum] = lines
    return [{"sha256": key, "lines": tracks[key]} for key in sorted(tracks)]
