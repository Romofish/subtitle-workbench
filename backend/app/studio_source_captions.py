"""Source-scoped subtitle evidence, snapshotted before transcription or listening review."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re

from fastapi import HTTPException

from . import project_folders
from .store import connect, now
from .studio_caption_origin import check_origin
from .subtitles import parse_subtitles

MAX_BYTES = project_folders.SUBTITLE_LIMIT
TEXT_CODECS = project_folders.TEXT_SUBTITLE_CODECS


def language_code(raw):
    code = project_folders.language_code(str(raw or "").strip())
    base = code.split("-")[0]
    if base in {"tha","th","eng","en"}:
        return project_folders.language_code(base)
    return code if re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})*",code) else "unknown"


def database():
    conn = connect()
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_source_captions (
        sid TEXT, media_sha TEXT, id TEXT, metadata TEXT NOT NULL, body BLOB NOT NULL,
        PRIMARY KEY(sid,media_sha,id))""")
    return conn


def save(record, raw, filename, language, kind, note, origin):
    digest = sha256(raw).hexdigest()
    cid = sha256(json.dumps([digest,language,kind,origin],ensure_ascii=False).encode()).hexdigest()
    with closing(database()) as conn, conn:
        if conn.execute("SELECT 1 FROM studio_source_captions WHERE sid=? AND media_sha=? AND id=?",
                        (record["id"],record["sha256"],cid)).fetchone():
            return cid
        cues = parse_subtitles(raw,filename)
        metadata = dict(id=cid,filename=filename,language=language,source_type=kind,source_note=note,origin=origin,
                        sha256=digest,media_sha256=record["sha256"],count=len(cues),
                        start_ms=min(c["start_ms"] for c in cues),end_ms=max(c["end_ms"] for c in cues))
        conn.execute("INSERT OR IGNORE INTO studio_source_captions VALUES(?,?,?,?,?)",
                     (record["id"],record["sha256"],cid,json.dumps(metadata,ensure_ascii=False),raw))
    return cid


def discover(record):
    """Use only sidecars named by the completed manifest for this exact, local media file."""
    if not record.get("folder") or record.get("origin") == "本机":
        return
    media = Path(record["_path"]).resolve()
    episode = media.parent
    if episode != Path(record["folder"]).resolve() or not episode.is_dir():
        return
    for manifest in episode.glob("*.sources.json"):
        if manifest.resolve().parent != episode or manifest.stat().st_size > MAX_BYTES:
            continue
        try:
            doc = project_folders.read_manifest(manifest)
            if doc.get("download",{}).get("status")!="completed" or (episode/str(doc["media"]["path"])).resolve()!=media:
                continue
            page = doc.get("source",{}).get("page_url") or record["origin"]
            for item in doc.get("subtitles",{}).get("files",[]):
                if item.get("status")!="saved_srt" or not item.get("path"):
                    continue
                path = (episode / item["path"]).resolve()
                if not path.is_relative_to(episode) or path.suffix.lower() not in (".srt",".vtt") or not path.is_file():
                    continue
                st = path.stat()
                if not 0 < st.st_size <= MAX_BYTES:
                    continue
                category = (item.get("source") or {}).get("category","")
                kind = project_folders.SOURCE_TYPES.get(category,"unknown")
                try:
                    save(record,path.read_bytes(),path.name,language_code(item.get("language")),kind,
                         str(page)[:1000],manifest.name)
                except HTTPException:
                    continue
        except (ValueError,KeyError,TypeError,OSError,AttributeError):
            continue


def items(record):
    with closing(database()) as conn:
        return [json.loads(row[0]) for row in conn.execute(
            "SELECT metadata FROM studio_source_captions WHERE sid=? AND media_sha=? ORDER BY rowid",
            (record["id"],record["sha256"]))]


def snapshots(record, ids, *, keep_original=None):
    tracks = []
    original = None
    with closing(database()) as conn:
        for cid in dict.fromkeys(ids):
            row = conn.execute("SELECT metadata,body FROM studio_source_captions WHERE sid=? AND media_sha=? AND id=?",
                               (record["id"],record["sha256"],cid)).fetchone()
            if not row:
                raise HTTPException(422,"找不到选中的同版字幕，请重新选择素材和字幕。")
            meta, raw = json.loads(row[0]),row[1]
            meta.pop("id")
            parsed = project_folders.reference_track(raw, meta["filename"], meta["language"], meta["source_type"])
            if parsed["sha256"] != meta["sha256"]:
                raise HTTPException(409, "字幕文件校验失败，请重新导入。")
            track = {**meta, **parsed}
            tracks.append(track)
            if cid == keep_original:
                original = raw
    return tracks, original


def confirm(record,cid,note):
    with closing(database()) as conn,conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT metadata FROM studio_source_captions WHERE sid=? AND media_sha=? AND id=?",
                           (record["id"],record["sha256"],cid)).fetchone()
        if not row:
            raise HTTPException(404,"找不到此字幕。")
        meta=json.loads(row[0])
        check_origin("official", note, imported=meta.get("original_source_type", meta["source_type"]))
        meta.setdefault("original_source_type",meta["source_type"])
        meta.setdefault("original_source_note",meta["source_note"])
        meta.update(source_type="official",source_note=note.strip(),confirmed_at=now())
        conn.execute("UPDATE studio_source_captions SET metadata=? WHERE sid=? AND media_sha=? AND id=?",
                     (json.dumps(meta,ensure_ascii=False),record["id"],record["sha256"],cid))
    return meta
