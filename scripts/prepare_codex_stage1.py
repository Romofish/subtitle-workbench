"""为 Antigravity 准备独立的 Codex 派单。默认只预览，不启动模型。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
from tempfile import mkdtemp
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import studio_kb_store as kb

if __package__:
    from . import check_gemini_review as review
else:
    import check_gemini_review as review

ISSUE_HEADER = "\t".join(review.ISSUES.split())
REVIEW = f"""只做全片文本筛查。禁止联网、抽帧、试烧或重查阵容。读 docs/subtitle-workflow.md 第 2、3 节。
逐段检查初译、待查与疑点、分节及接缝。独立初译已落盘，才可逐段只读对照同版英文参考轨（如有），双向筛漏。
英文不能生成台词、译文、补词或时轴。保留真实重复、语气、双关、昵称，检查否定、主客体、数字、人物、跨段漏句及叠音。
先发布 待Gemini终裁清单.tsv，每项一个稳定编号 G01 起。同层覆盖所有 D 级、空中文及实质 C 级和新分歧，不限条数。
表头（制表符分列）
{ISSUE_HEADER}
回听方式选原声、0.8x慢放或短窗分离人声。无问题也保留表头。按派单规则校验后立即交 Gemini，勿等其他任务。
随后发布 Codex中文修订建议.tsv。只列有依据、无需回听的修正。保留本期已确认写法，待查项留给终裁。
原片起点\t原片终点\t层级\t操作\t新类别\t新说话人\t新受话人\t新泰文\t新简体中文\t修订理由
起点、层级取自原行，同层同起点另加初译行号。回执列覆盖范围、接缝和未决项。"""

PICTURE = """只做原画定位和花字精轴。禁止联网、读英文轨、改对白或试烧。读 docs/subtitle-workflow.md 第 4 节。
用同版原片、花字粗标、分节、本期要求和已确认样式。先低清定位，再核切换帧、姓名条、小窗、关键字卡和避让。
按派单规则限制全分辨率截图，留在本期画面识别目录。发布 花字精轴方案.tsv，逐项记原文、译义、原片进出点、
坐标、证据帧、保留或略过理由和待核小字。Reaction 另交 画面布局与字幕位置.tsv 和本期 ASS 样式模板，
分清现场、剧集、有声和无声回顾，逐区间核边界。影响对白或辨人的疑点在回执中带时码交主控。"""

FACTS = """只处理下面列明的问题。读 docs/knowledge/README.md，先核本期术语、总库原词和别名、同剧已核更正。
已有可靠结论且无冲突就复用，不重查整套演员表、头像或歌曲。仅缺失或冲突的字段可联网查一手出处，
每个问题最多两轮，第二轮须针对新线索。禁止上传字幕和素材。无充分证据就标待核，影响译义的交原声终裁。
只发布 Codex专名查证与译注.md，逐项记时码、问题、复用依据或来源链接、结论、置信边界和必要的首现短注。
禁止读英文轨、重做抽帧、改字幕或试烧。以下各行是本次查证范围。"""


def norm(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def subjects(entry):
    return {norm(value) for value in (entry["source"], entry["target"], *entry["aliases"]) if value.strip()}


def select_entries(book, series, lookups):
    """作品标签可能缺失。全文命中只提供线索，不凭同名认人。"""
    title = norm(series)
    names = {norm(value) for value in lookups}
    for entry in book["entries"]:
        topic = [*entry["tags"], entry["source"], entry["target"], *entry["aliases"],
                 entry["markdown"], entry.get("handoff_note", "")]
        if any(title in norm(value) for value in topic) or names & subjects(entry):
            yield entry


def summarize(entry):
    label = entry["source"] + (f" → {entry['target']}" if entry["target"] else "")
    note = entry.get("handoff_note") or kb.facts(entry)["note"]
    if "OST歌词" in entry["tags"]:
        note = "按本期实唱句核对库内统一译法，跳段不补。"
    note = " ".join(note.split())
    if len(note) > 180:
        note = note[:180].rpartition("。")[0] + "。…" if "。" in note[:180] else "详见原条目"
    return f"- [{entry['id']}] {label}  {note}"


def pending_questions(entries, series, confirmed, new_people, questions):
    """按原词和缺失字段合并，保留不同出处和时码。明确冲突始终保留。"""
    known_names = {norm(name) for name, _ in confirmed}
    pending = list(questions)
    for name, at in new_people:
        if norm(name) in known_names:
            continue
        known = [e for e in entries if e["kind"] == "person" and norm(name) in subjects(e)
                 and norm(series) in map(norm, e["tags"])]
        if len(known) != 1 or not known[0].get("handoff_note", "").strip():
            pending.append((at, name, "核本剧身份和字幕用名"))
    groups = {}
    for at, term, reason in pending:
        _, times = groups.setdefault((norm(term), norm(reason)), (f"{term} {reason}", []))
        if at not in times:
            times.append(at)
    return [f"- {'、'.join(times)} {issue}" for issue, times in groups.values()]


def prepare(work, book, series, context="", lookups=(), new_people=(), questions=(), confirmed=()):
    base = work / "泰中对照_Gemini初译.tsv"
    data = base.read_bytes()
    draft = [row for _, row in review.rows(base, review.DRAFT, data)]
    if not draft:
        raise ValueError("初译表没有数据")
    names = [*lookups, *(name for name, _ in confirmed), *(name for name, _ in new_people),
             *(term for _, term, _ in questions)]
    entries = list(select_entries(book, series, names))
    # 初译只用于本机筛选条目，提示词不复制对白。
    text = norm(" ".join(names + [v for r in draft for v in (r["说话人"], r["受话人"], r["听校泰文"], r["简体中文"])]))
    cards = [summarize(e) for e in entries if norm(series) in norm(e["source"])
             or any(word in text for word in subjects(e))]
    tasks = {"review": REVIEW, "picture": PICTURE}
    issues = pending_questions(entries, series, confirmed, new_people, questions)
    if issues:
        tasks["facts"] = FACTS + "\n" + "\n".join(issues)

    common = f"""Antigravity 第一阶段。只承担下列一项，不再派单。读 docs/long-video-workflow.md 的 codex-dispatch 小节和本期工作稿内已有的制作笔记.md。
作品或节目为 {series}。工作稿目录为 {work}
只读初译 {base.name}，SHA-256 为 {hashlib.sha256(data).hexdigest()}。开工及发布前确认版本，变化就报告主控。
产物仅写上述工作稿目录。临时文件按任务分开，同目录写临时文件并校验后一次发布，保留旧稿和人工修改。
本期音轨、术语、经核实的更正、样式及例外以主控说明为准。每句发言人、受话人、语气及时间仍以本期同版原声和画面为准。
{context}
"""
    for name, basis in confirmed:
        common += f"已核可复用 · {name} · {basis}\n"
    references = f"\n总库 docs/knowledge/knowledge-base.json 第 {book['revision']} 版的相关摘要。按 ID 核适用范围，跨剧同名和历史时码不能直接套用。\n"
    references += "\n".join(cards) or "没有命中，按别名及同剧已核记录复查。"
    return {role: common + "\n" + body + "\n" + (references + "\n" if role != "picture" else "")
            for role, body in tasks.items()}


def save(work, tasks):
    folder = work / "Codex派单"
    folder.mkdir(exist_ok=True)
    batch = Path(mkdtemp(prefix="stage1-", dir=folder))
    for role, prompt in tasks.items():
        (batch / f"{role}.md").write_text(prompt, encoding="utf-8")
    return batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episode", type=Path, help="片目下载目录")
    parser.add_argument("--series", required=True, help="作品或节目名，优先用总库标签")
    parser.add_argument("--context", default="", help="只传本期元数据、已核术语和制作要求")
    parser.add_argument("--lookup", action="append", default=[], help="补查总库原词或别名，可重复")
    parser.add_argument("--known-person", nargs=2, action="append", default=[], metavar=("NAME", "BASIS"),
                        help="同剧已核的姓名、结论与出处")
    parser.add_argument("--new-person", nargs=2, action="append", default=[], metavar=("NAME", "TIME"),
                        help="筛选后仍不明确的姓名和原片时码")
    parser.add_argument("--question", nargs=3, action="append", default=[], metavar=("TIME", "TERM", "REASON"),
                        help="时码、原词及缺失或冲突字段，已知人物也保留")
    parser.add_argument("--write", action="store_true", help="保存本批提示词，只打印新目录路径")
    args = parser.parse_args()
    work = args.episode.resolve() / "中文字幕制作" / "工作稿"
    try:
        details = args.new_person + args.question + args.known_person
        if not norm(args.series) or any(not v.strip() for group in details for v in group):
            raise ValueError("请写清作品名、待查项及其定位信息")
        book = json.loads((ROOT / "docs/knowledge" / kb.FILENAME).read_text(encoding="utf-8-sig"))
        tasks = prepare(work, book, args.series, args.context, args.lookup, args.new_person, args.question, args.known_person)
        if args.write:
            print(save(work, tasks))
        else:
            for role, prompt in tasks.items():
                print(f"--- {role}.md ---\n{prompt}")
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
