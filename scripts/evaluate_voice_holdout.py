"""Manually evaluate cross-recording voice suggestions on a whole, held-out Studio project.

Use the workbench Python environment. Export --template FILE, fill in actual
performers (or explicitly confirmed unfamiliar voices), then use --evaluate FILE.
Only human-confirmed truth is used. Blank labels remain unscored.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import studio_audio, studio_voices as voices
from app.store import read_project


def make_template(project):
    media = project.get("media") or {}
    if not media.get("sha256") or media.get("selected_audio_track") is None:
        raise ValueError("请选绑定了原片与音轨的整片项目。")
    cues = [s for s in project["segments"] if not s.get("deleted")]
    return dict(project_id=project["project_id"], media_sha256=media["sha256"], track=media["selected_audio_track"],
        confirmed_held_out=False,
        instructions="核实本原片从未参与声音登记与阈值选择后将 confirmed_held_out 改为 true。"
                     "逐句以人工核实的实际发声者填写 performer。明确是未登记者但不知道姓名时才将"
                     " confirmed_unregistered 改为 true。无法确定的句子留空。",
        rows=[dict(segment_id=s["segment_id"], start_ms=s["start_ms"], end_ms=s["end_ms"],
                   subtitle_speaker=s["speaker"], performer="", confirmed_unregistered=False) for s in cues])


def gold_labels(project, gold):
    template = make_template(project)
    if not all(gold.get(k) == template[k] for k in ("project_id","media_sha256","track")):
        raise ValueError("金标的项目、原片或音轨不符。")
    if gold.get("confirmed_held_out") is not True:
        raise ValueError("请先人工核实整片未参与登记与阈值选择。")
    def span(row):
        return row["segment_id"], row["start_ms"], row["end_ms"]
    rows = gold["rows"]
    if len(rows) != len(template["rows"]) or {span(r) for r in rows} != {span(r) for r in template["rows"]}:
        raise ValueError("金标没有精确覆盖当前整片话轮，请重新导出。")
    labels = {}
    for row in rows:
        name = row["performer"].strip()
        unknown = row["confirmed_unregistered"]
        if type(unknown) is not bool or (name and unknown) or (name and name.casefold() in voices.GENERIC):
            raise ValueError(f"请核实话轮 {row['segment_id']} 的实际发声者，角色、笼统身份或未知不能充当实名。")
        if name or unknown:
            labels[row["segment_id"]] = name or None
    return labels


def rate(numerator, denominator):
    return dict(numerator=numerator, denominator=denominator,
                rate=numerator / denominator if denominator else None)


def metrics(results, known):
    suggested = [r for r in results if r["candidate"] is not None]
    strangers = [r for r in results if (r["performer"] or "").casefold() not in known]
    correct = sum(r["candidate"].casefold() == (r["performer"] or "").casefold() for r in suggested)
    return dict(coverage=rate(len(suggested), len(results)), correct_among_suggested=rate(correct, len(suggested)),
                false_accept_among_strangers=rate(sum(r["candidate"] is not None for r in strangers), len(strangers)))


def run(project, gold):
    labels = gold_labels(project, gold)
    media = project["media"]
    with closing(voices.library()) as conn:
        if conn.execute("SELECT 1 FROM studio_voice_samples WHERE media_sha=? LIMIT 1",(media["sha256"],)).fetchone():
            raise ValueError("这份原片参与了声音样本登记，请改用整期留出的节目。")
        model = voices.current_model() if labels else None
        refs = conn.execute("SELECT id, performer, vector FROM studio_voice_samples WHERE model=?", (model,)).fetchall()
    total = len(gold["rows"])
    report = dict(project_id=project["project_id"], media_sha256=media["sha256"], track=media["selected_audio_track"],
                  model=model, enrollment_ids=[r["id"] for r in refs], min_score=voices.MIN_SCORE,
                  min_margin=voices.MIN_MARGIN, total_cues=total, labeled=len(labels), unlabeled=total-len(labels))
    if not labels or not refs:
        return report | dict(status="尚无人工金标" if not labels else "尚无同模型登记样本", metrics=metrics([],set()), rows=[])
    known = {r["performer"].casefold() for r in refs}
    cases, spans, indices = [], [], []
    for cue in project["segments"]:
        sid = cue["segment_id"]
        if cue.get("deleted") or sid not in labels:
            continue
        issue = voices.audio_issue(cue)
        if not issue:
            indices.append(len(cases))
            spans.append([cue["start_ms"], cue["end_ms"]])
        cases.append(dict(segment_id=sid, start_ms=cue["start_ms"], end_ms=cue["end_ms"],
                          performer=labels[sid], candidate=None, reason=issue))
    if spans:
        track = voices.aligned_pcm(media)
        process = subprocess.run([str(studio_audio.PYTHON), "-X", "utf8",
            str(ROOT/"scripts/studio_voice_embedding.py"), str(studio_audio.EMBEDDING), str(track)],
            input=json.dumps(spans).encode(), check=True, capture_output=True,
            timeout=max(180, sum((end-start)/1000 for start,end in spans)*2))
        for index, vector in zip(indices, json.loads(process.stdout), strict=True):
            result = voices.match(vector, refs) if vector else dict(candidate=None, reason="未取得可用音色")
            cases[index].update(result)
    return report | dict(status="完成", metrics=metrics(cases, known), rows=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Studio project ID")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--template", type=Path, help="Export a new blank human-label template")
    mode.add_argument("--evaluate", type=Path, help="Read the reviewed whole-project template")
    parser.add_argument("--json", type=Path, help="Save counts, denominators and per-cue results")
    args = parser.parse_args()
    if os.name == "nt":
        from windows_environment import configure_tools
        configure_tools()
    project = read_project(args.project)
    if args.template:
        with args.template.open("x", encoding="utf8") as file:
            json.dump(make_template(project), file, ensure_ascii=False, indent=2)
        return
    report = run(project, json.loads(args.evaluate.read_text(encoding="utf-8-sig")))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(f"{report['status']} · 整片 {report['total_cues']} 句，人工金标 {report['labeled']}，未标 {report['unlabeled']}。")
    for key, name in (("coverage","候选覆盖率"), ("correct_among_suggested","提示正确率"),
                      ("false_accept_among_strangers","陌生人错认率")):
        value = report["metrics"][key]
        percent = "未测" if value["rate"] is None else f"{value['rate']:.2%}"
        print(f"{name} {value['numerator']} / {value['denominator']}（{percent}）")


if __name__ == "__main__":
    from fastapi import HTTPException
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, HTTPException) as exc:
        sys.exit(f"留出评估未完成：{exc}")
