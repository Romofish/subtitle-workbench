"""从工作稿的声纹参考 TSV 登记已回听的单人候选。

使用工作台 Python。默认只检查表格、同版原片、ASS 和本地编码结果。
--apply 才将整批写入本机声音库，已存在的相同样本保留原记录和手改语气。
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from fastapi import HTTPException

from app import studio_audio, studio_voices as voices
from app.store import now, uid
from app.studio_export import events


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_cue(row, cues):
    name = row["发声者"].strip()
    tone = row["语气与节奏"].strip()
    if (name.casefold() in (voices.GENERIC | voices.UNKNOWN_SPEAKERS) or len(name) > 80
            or re.fullmatch(r"(?:speaker|spk|声音|说话人)[\s_#-]*\d+", name, re.I)
            or not 0 < len(tone) <= 60 or row["状态"] != "已回听，未登记"):
        raise ValueError("请核实发声人、语气和已回听状态。")
    start, end = int(row["起点ms"]), int(row["终点ms"])
    if start < 0 or not 2000 <= end - start <= 30000:
        raise ValueError("只接受 2 至 30 秒的单人声音。")
    for key, ms in (("起点", start), ("终点", end)):
        if row[key] != f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}":
            raise ValueError("表中显示时间和毫秒时间不一致。")
    active = [c for c in cues if c["start_ms"] < end and start < c["end_ms"]
              and c["style"] not in {"TranslatorNote", "OnScreenText"}]
    if len(active) != 1:
        raise ValueError("该区间包含叠话或缺少对应的单人对白。")
    cue = active[0]
    style = re.sub(r"_(?:Top|B)$", "", cue["style"])
    if (cue["start_ms"] > start or cue["end_ms"] < end or cue.get("name") != name
            or style != name or not cue["text"].strip() or re.search(r"[♪♫]", cue["text"])):
        raise ValueError("区间与 ASS 单人对白的时码、姓名或样式不符。")
    return dict(performer=name, tone=tone, start_ms=start, end_ms=end)


def read_sheet(path: Path):
    path = path.resolve(strict=True)
    production = path.parent.parent
    if production.name != "中文字幕制作" or path.parent.name != "工作稿":
        raise ValueError("请使用片目目录下 中文字幕制作/工作稿 中的 TSV。")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fields = reader.fieldnames or []
        if len(set(fields)) != len(fields):
            raise ValueError("表格中存在同名列。")
        rows = [r for r in reader if r["用途"] == "声纹比对候选"]
    if not rows:
        raise ValueError(f"{path.name} 没有声纹比对候选。")
    if any(None in r or None in r.values() for r in rows):
        raise ValueError("候选行的列数与表头不一致。")
    sources = {(r["原片"], int(r["音轨序号"]), r["校对ASS的SHA256"]) for r in rows}
    if len(sources) != 1:
        raise ValueError("同一表的候选须使用同版原片、音轨及校对 ASS。")
    filename, track, ass_sha = sources.pop()
    if (track < 0 or Path(filename).name != filename or re.search(r"[/\\:]", filename)
            or Path(filename).suffix.lower() not in {".webm", ".mkv", ".mp4", ".mov", ".m4v"}):
        raise ValueError("原片文件名或音轨序号无效。")
    video = (production.parent / filename).resolve(strict=True)
    if video.parent != production.parent or not video.is_file():
        raise ValueError("找不到本片目录中的原片。")
    matches = [p for p in (production / "字幕校对").glob("*.ass") if digest(p) == ass_sha]
    if len(matches) != 1:
        raise ValueError("校对 ASS 的 SHA-256 与样本表不符或存在多份副本。")
    ass = matches[0]
    _, cues = events(ass.read_bytes())
    clips = sorted((check_cue(r, cues) for r in rows), key=lambda c: c["start_ms"])
    if any(left["end_ms"] > right["start_ms"] for left, right in zip(clips, clips[1:])):
        raise ValueError("同一表中存在重复或重叠的候选。")
    media_sha = digest(video)
    manifest = video.with_suffix(".sources.json")
    if manifest.is_file():
        info = json.loads(manifest.read_text(encoding="utf-8-sig"))["media"]
        if (Path(info["path"]).name != filename or info.get("sha256", media_sha) != media_sha
                or info.get("size_bytes", video.stat().st_size) != video.stat().st_size
                or not any(t["index"] == track for t in info["tracks"]["audio"])):
            raise ValueError("原片或所选音轨与下载记录不符。")
    elif any(production.parent.glob("*.sources.json")):
        raise ValueError("指定的原片文件名与下载清单不匹配。")
    media = dict(path=str(video), filename=filename, sha256=media_sha, selected_audio_track=track)
    return media, clips, ass, ass_sha


def encode(media, clips):
    spans = [(c["start_ms"], c["end_ms"]) for c in clips]
    with TemporaryDirectory(prefix="studio-voice-import-") as folder:
        pcm = voices.aligned_pcm(media, cache_dir=Path(folder))
        result = subprocess.run([str(studio_audio.PYTHON), "-X", "utf8",
            str(ROOT / "scripts/studio_voice_embedding.py"), str(studio_audio.EMBEDDING), str(pcm)],
            input=json.dumps(spans).encode(), capture_output=True, check=True, timeout=max(180, len(clips) * 10))
        with pcm.open("rb") as samples:
            for clip, vector in zip(clips, json.loads(result.stdout), strict=True):
                samples.seek(clip["start_ms"] * 32)
                size = (clip["end_ms"] - clip["start_ms"]) * 32
                raw = samples.read(size)
                if (len(raw) != size or not vector or not all(math.isfinite(v) for v in vector)
                        or not math.isclose(math.hypot(*vector), 1, abs_tol=1e-5)):
                    raise ValueError(f"{clip['start_ms']} ms 处没有完整原声或有效的声音特征。")
                clip.update(pcm=raw, vector=json.dumps(vector, allow_nan=False))


def save(samples, model):
    written = 0
    with closing(voices.library()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for media, clips in samples:
            sha, track = media["sha256"], media["selected_audio_track"]
            project = conn.execute("""SELECT project_id FROM projects
                WHERE json_extract(document, '$.media.sha256')=?
                AND json_extract(document, '$.media.selected_audio_track')=?
                AND project_id NOT IN (SELECT project_id FROM removed_projects)
                ORDER BY updated_at DESC LIMIT 1""", (sha, track)).fetchone()
            # Download-only episodes may never have been imported as Studio projects.
            source_id = project["project_id"] if project else "archive:" + sha
            for clip in clips:
                a, b, name = clip["start_ms"], clip["end_ms"], clip["performer"]
                overlaps = conn.execute("""SELECT performer, start_ms, end_ms, model
                    FROM studio_voice_samples WHERE media_sha=? AND track=? AND start_ms<? AND end_ms>?""",
                    (sha, track, b, a)).fetchall()
                if any((r["performer"], r["start_ms"], r["end_ms"]) != (name, a, b) for r in overlaps):
                    raise ValueError(f"{media['filename']} {a} ms 与其他登记区间或发声人冲突，整批已取消。")
                if any(r["model"] == model for r in overlaps):
                    continue
                conn.execute("""INSERT INTO studio_voice_samples
                    (id,performer,cue_speaker,project_id,source_name,media_sha,track,start_ms,end_ms,model,
                     vector,pcm,created,tone) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (uid(), name, name, source_id, media["filename"], sha, track, a, b, model,
                     clip["vector"], clip["pcm"], now(), clip["tone"]))
                written += 1
    return written


def run(paths, *, apply=False, expect_performer_count=None):
    sheets = [read_sheet(path) for path in paths]
    counts = Counter(c["performer"] for _, clips, _, _ in sheets for c in clips)
    if expect_performer_count is not None and set(counts.values()) != {expect_performer_count}:
        raise ValueError(f"每人应有 {expect_performer_count} 条候选，请检查样本表。")
    model = voices.current_model()
    samples = []
    for media, clips, _, _ in sheets:
        encode(media, clips)
        samples.append((media, clips))
    for media, _, ass, ass_sha in sheets:
        if digest(Path(media["path"])) != media["sha256"] or digest(ass) != ass_sha:
            raise ValueError("提取期间原片或字幕发生变化，已取消登记。")
    if voices.current_model() != model:
        raise ValueError("提取期间模型发生变化，已取消登记。")
    for name, count in counts.items():
        ms = sum(c["end_ms"] - c["start_ms"] for _, cs in samples for c in cs if c["performer"] == name)
        print(f"{name} · {count} 条候选，共 {ms / 1000:.2f} 秒")
    if apply:
        written = save(samples, model)
        print(f"新增 {written} 条，跳过重复 {sum(counts.values()) - written} 条。")
    else:
        print("原片、校对稿和声音特征校验通过，未访问声音库。使用 --apply 才会登记。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sheets", type=Path, nargs="+", help="工作稿中已回听的声纹参考 TSV")
    parser.add_argument("--expect-performer-count", type=int, help="校验每位发声人的候选条数")
    parser.add_argument("--apply", action="store_true", help="整批登记到当前本机 Studio 声音库")
    args = parser.parse_args()
    if os.name == "nt":
        from windows_environment import configure_tools
        configure_tools()
        # Packaged Windows shells may redirect LOCALAPPDATA to an empty sandbox.
        portable = Path.home() / "AppData/Local/Programs/SubtitleWorkbench"
        if not shutil.which("ffmpeg") and not os.environ.get("WORKBENCH_TOOLS_DIR") and portable.is_dir():
            os.environ["WORKBENCH_TOOLS_DIR"] = str(portable)
            configure_tools()
    try:
        run(args.sheets, apply=args.apply, expect_performer_count=args.expect_performer_count)
    except HTTPException as e:
        parser.error(str(e.detail))
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
