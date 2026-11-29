"""Build a new Subtitle Edit review set from the workbench Thai–Chinese cue sheet."""

import argparse
import csv
import json
import re
import tempfile
from pathlib import Path


TEMPLATE = Path(__file__).resolve().parents[1] / "assets/subtitles/speaker-styles-1080p.ass"
FIELDS = {"原片起点", "原片终点", "类别", "说话人", "中文", "备注"}


def source_ms(value):
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})", value)
    if not match:
        raise ValueError(f"Invalid source timestamp: {value!r}")
    hours, minutes, seconds, ms = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + ms


def ass_time(ms):
    minutes, part = divmod((ms + 5) // 10, 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{part // 100:02}.{part % 100:02}"


def style_for(kind, speaker):
    if kind == "screen":
        return "OnScreenText"
    if speaker in {"Lena", "Miu", "Lumi"}:
        return speaker
    if speaker == "画外音":
        return "Offscreen"
    return "Default" if speaker else "Unconfirmed"


def render(table, template, duration):
    header = template.read_text(encoding="utf-8-sig").rstrip()
    if "Dialogue:" in header or "[Events]" not in header:
        raise ValueError("Choose a style-only ASS template with an Events section")
    styles = set(re.findall(r"^Style: ([^,]+),", header, re.MULTILINE))
    with table.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not FIELDS.issubset(reader.fieldnames or []):
            raise ValueError(f"Missing cue sheet columns: {FIELDS - set(reader.fieldnames or [])}")
        rows = sorted(reader, key=lambda r: (source_ms(r["原片起点"]), source_ms(r["原片终点"])))
    srt, events = [], []
    marks = {"srt": [], "ass": []}
    for row in rows:
        start, end = (source_ms(row[k]) for k in ("原片起点", "原片终点"))
        if not 0 <= start < end <= duration:
            raise ValueError(f"Out-of-range cue at {row['原片起点']}")
        chinese = "\n".join(line.strip() for line in row["中文"].splitlines() if line.strip())
        if not chinese:
            continue
        kind = row["类别"]
        speaker = row["说话人"].strip()
        if speaker == "未确认":
            speaker = ""
        if kind not in ("screen", "dialogue", "song") or "," in speaker:
            raise ValueError(f"Invalid type or speaker at {row['原片起点']}")
        style = style_for(kind, speaker)
        if style not in styles or ass_time(start) == ass_time(end):
            raise ValueError(f"Unrenderable ASS cue at {row['原片起点']}")
        screen = kind == "screen"
        bookmark = row.get("书签", row["备注"]).strip()
        if not screen:
            timing = " --> ".join(row[k].replace(".", ",") for k in ("原片起点", "原片终点"))
            if bookmark:
                marks["srt"].append(dict(ms=start, idx=len(srt), txt=bookmark))
            srt.append(f"{len(srt) + 1}\n{timing}\n{chinese}")
        if bookmark:
            marks["ass"].append(dict(ms=((start + 5) // 10) * 10, idx=len(events), txt=bookmark))
        text = chinese.replace("\n", r"\N")
        # Placement is set during picture review and lives in its own cue-sheet column.
        event_text = row.get("ASS排版", "").strip() + text
        events.append(f"Dialogue: {int(screen)},{ass_time(start)},{ass_time(end)},"
                      f"{style},{speaker},0,0,0,,{event_text}")
    if not events:
        raise ValueError("Cue sheet has no translated entries")
    return "\n\n".join(srt) + "\n", header + "\n" + "\n".join(events) + "\n", marks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    parser.add_argument("--duration", required=True, type=source_ms, help="Full source duration HH:MM:SS,mmm")
    parser.add_argument("--out-dir", required=True, type=Path, help="New review directory")
    parser.add_argument("--name", required=True, help="Output basename without extension")
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    args = parser.parse_args()
    if not args.name.strip() or re.search(r'[<>:"/\\|?*]', args.name):
        parser.error("Choose a plain filename as --name")
    if args.out_dir.exists():
        parser.error("Choose a new --out-dir to preserve current edits")
    srt, ass, marks = render(args.table, args.template, args.duration)
    args.out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out_dir.parent) as temp:
        stage = Path(temp) / "review"
        stage.mkdir()
        for ext, content in [("srt", srt), ("ass", ass)]:
            (stage / f"{args.name}.{ext}").write_text(content, encoding="utf-8-sig")
            data = json.dumps({"bookmarks": marks[ext], "forced": []}, ensure_ascii=False, indent=2)
            (stage / f"{args.name}.{ext}.SE.bookmarks").write_text(data, encoding="utf-8-sig")
        stage.rename(args.out_dir)
    print(f"Review set written to {args.out_dir}")


if __name__ == "__main__":
    main()
