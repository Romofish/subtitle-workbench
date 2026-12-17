"""只读检查初译、终裁清单和可选的原声终裁结果。"""

import argparse
import csv
import hashlib
import io
import re
import time
from pathlib import Path


DRAFT = "分段 原片起点 原片终点 层级 类别 说话人 受话人 听校泰文 简体中文 置信度 备注"
ISSUES = "编号 原片起点 原片终点 层级 说话人 当前泰文 当前中文 英文参考线索 疑点与需裁决问题 建议听辨方式"
RESULT = "编号 匹配起点 层级 裁决操作 终裁说话人 终裁受话人 终裁泰文 终裁简体中文 终裁置信度 终裁依据"


def rows(path, columns, snapshot=None):
    with (path.open(encoding="utf-8-sig", newline="") if snapshot is None
          else io.StringIO(snapshot.decode("utf-8-sig"), newline="")) as stream:
        reader = csv.DictReader(stream, delimiter="\t", strict=True)
        header = reader.fieldnames or []
        missing = set(columns.split()) - set(header)
        if missing or len(set(header)) != len(header):
            raise ValueError(f"{path.name} 表头缺列或重名，缺列 {sorted(missing)}")
        for number, row in enumerate(reader, 2):
            where = f"{path.name} 第 {number} 行"
            if None in row or None in row.values() or not row["层级"].strip():
                raise ValueError(f"{where} 列数不符或缺层级")
            yield where, {key: value.strip() for key, value in row.items()}


def millis(value, where):
    match = re.fullmatch(r"([0-9]+):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})", value)
    if not match:
        raise ValueError(f"{where} 时码无效 {value!r}")
    h, m, s, ms = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def interval(row, where):
    start, end = (millis(row[k], where) for k in ("原片起点", "原片终点"))
    if end <= start:
        raise ValueError(f"{where} 终点必须晚于起点")
    return start, end


def wait_for_list(folder, seconds):
    """清单用同目录改名发布。只等清单，不等其他任务或最终回执。"""
    deadline = time.monotonic() + seconds
    while not (folder / "待Gemini终裁清单.tsv").is_file():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("终裁清单尚未发布，请检查文本任务进度。无需取消或重复派发。")
        time.sleep(min(2, remaining))


def check(folder, final=False, sha256=None):
    draft = folder / "泰中对照_Gemini初译.tsv"
    snapshot = draft.read_bytes()
    if sha256 is not None and hashlib.sha256(snapshot).hexdigest() != sha256.lower():
        raise ValueError(f"{draft.name} 的 SHA-256 与派单不符，请核对初译版本")
    windows = {}
    for prefix, name in (("G", "待Gemini终裁清单.tsv"), ("S", "补充终裁清单.tsv")):
        path = folder / name
        if prefix == "S" and not path.exists():
            continue
        for where, row in rows(path, ISSUES):
            code = row["编号"]
            if not re.fullmatch(prefix + r"(?:0[1-9]|[1-9][0-9]+)", code) or code in windows:
                raise ValueError(f"{where} 编号无效或重复 {code!r}")
            layers = {s.strip() for s in re.split(r"[/／]", row["层级"])}
            if "" in layers or not row["疑点与需裁决问题"] or not row["建议听辨方式"]:
                raise ValueError(f"{where} 请填写层级、疑点和听辨方式")
            windows[code] = (*interval(row, where), layers)

    ends = {}
    required = {}
    count = 0
    for number, (where, row) in enumerate(rows(draft, DRAFT, snapshot), 2):
        count += 1
        start, end = interval(row, where)
        layer = row["层级"]
        key = (layer, start)
        ends.setdefault(key, {})[str(number)] = end
        if row["置信度"] not in {"A", "B", "C", "D"} or not row["类别"]:
            raise ValueError(f"{where} 置信度无效或缺类别")
        speech = row["类别"].casefold() in {"dialogue", "reaction", "song", "lyric", "对白", "歌词"}
        if row["置信度"] == "D" or (speech and not row["简体中文"]):
            if not any(a <= start and end <= b and layer in layers for a, b, layers in windows.values()):
                raise ValueError(f"{where} {layer} {row['原片起点']} 未被同层终裁窗完整覆盖")
            required[str(number)] = where
    if not count:
        raise ValueError("初译表没有数据")
    summary = f"初译 {count} 条，必查 {len(required)} 处，终裁清单 {len(windows)} 项"
    if not final:
        return summary

    seen = set()
    answered = set()
    for where, row in rows(folder / "Gemini原声终裁结论.tsv", RESULT):
        code = row["编号"]
        base = re.sub(r"[a-z]$", "", code)
        if base not in windows or code in seen:
            raise ValueError(f"{where} 终裁编号未列入清单或重复 {code!r}")
        start = millis(row["匹配起点"], where)
        layer = row["层级"]
        a, b, layers = windows[base]
        if not row["裁决操作"] or not row["终裁依据"] or row["终裁置信度"] not in {"A", "B", "C", "D"}:
            raise ValueError(f"{where} {code} 缺少裁决操作、有效置信度或依据")
        # 短窗可从话轮中间开始。新增漏句没有初译行，匹配点须在窗内。
        number = row.get("初译行号", "")
        if row["裁决操作"] == "新增":
            if number:
                raise ValueError(f"{where} {code} 新增不应引用初译行号")
            end = start + 1
        else:
            candidates = ends.get((layer, start), {})
            if not number and len(candidates) == 1:
                number = next(iter(candidates))
            if number not in candidates:
                raise ValueError(f"{where} {code} 无法唯一匹配初译，请核对层级、匹配起点和初译行号")
            end = candidates[number]
            required.pop(number, None)
        if layer not in layers or start >= b or end <= a:
            raise ValueError(f"{where} {code} 匹配时段或层级与问题窗不符")
        seen.add(code)
        answered.add(base)
    missing = windows.keys() - answered
    if missing:
        raise ValueError("缺终裁编号 " + "、".join(sorted(missing)))
    if required:
        raise ValueError("缺必查行的终裁动作 " + "、".join(required.values()))
    return f"{summary}，终裁动作 {len(seen)} 条"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="中文字幕制作/工作稿 目录")
    parser.add_argument("--final", action="store_true", help="合稿前同时检查原声终裁结论")
    parser.add_argument("--sha256", help="派单时记录的初译 TSV 文件 SHA-256")
    parser.add_argument("--wait", type=int, default=0, metavar="SECONDS", help="可选，后台等候本批清单发布的最长秒数")
    args = parser.parse_args()
    try:
        if args.wait:
            wait_for_list(args.folder, args.wait)
        print(check(args.folder, args.final, args.sha256))
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
