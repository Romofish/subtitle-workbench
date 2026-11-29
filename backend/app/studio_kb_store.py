"""Canonical editorial entries and a lossless layout for the two Markdown views."""
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import tempfile
from threading import RLock

DOCS = ("lenamiu", "thai-chinese")
FILENAME = "knowledge-base.json"
LOCK = RLock()
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
WORD = re.compile(r"[ก-๙]{2,}|[A-Za-z][A-Za-z0-9'-]{2,}|[\u4e00-\u9fff]{2,}|\d{3,}")


def plain(body):
    return LINK.sub(r"\1", body).replace("**", "").replace("`", "").replace("<br>", " ").strip()


def facts(entry):
    raw = entry["markdown"]
    cells = [plain(cell) for cell in raw.strip().strip("|").split("|")] if raw.startswith("|") else []
    meaning = "　".join(cells[2:] if entry["section"] == "固定译名" else cells[1:]) if cells else plain(raw.lstrip("- "))
    return {"note": meaning, "links": [{"label": label, "url": url} for label, url in LINK.findall(raw)]}


def initial_shared_note(entry):
    """Curated from the standing public cast cards; episode quotations stay in the local article."""
    if entry["section"] == "固定译名":
        return {
            "Lena":"艺人 Lena，作品表也作 Lalina Schuett，访谈中公开使用 Lorena Schuett。在《My Safe Zone》饰 Alin。",
            "Miu":"艺人 Miu，英文名 Natsha Taechamongkalapiwat。在《My Safe Zone》饰 Jane，在《Pls Love》饰 Parn。",
            "Lumi":"玩偶角色 Lumi。辨认人物时分别记录字幕角色与实际发声者。",
        }.get(entry["target"], "")
    if entry["section"] == "工作人员、出镜者和公开署名" and entry["markdown"].startswith("|"):
        for name, note in (("Toey","3 台工作联系人。"),("Book","3 台工作联系人。"),
                           ("Joy","3 台随行团队成员。"),("Dew","3 台 / BEC 高管。")):
            if name in entry["source"]:
                return note
    if entry["section"] == "亲属与家人关联小传" and "Gigi" in entry["markdown"] and "| 母亲 |" in entry["markdown"]:
        return "Miu 的母亲 Leena Gigi 与 Lena 同音。"
    return ""


def build(directory):
    catalog = dict(schema_version=1, revision=1, entries=[], documents={})
    for doc in DOCS:
        original = (directory / (doc + ".md")).read_bytes().decode("utf-8")
        lines = original.splitlines(keepends=True)
        layout = catalog["documents"][doc] = []
        heading, anchor = doc, ""
        for index, line in enumerate(lines):
            raw = line.rstrip("\r\n")
            ending = line[len(raw):]
            if raw.startswith("#"):
                heading = raw.strip("# ")
            found_anchor = re.fullmatch(r'<a id="([^"]+)"></a>', raw)
            if found_anchor:
                anchor = found_anchor[1]
            table_syntax = raw.startswith("|") and (re.fullmatch(r"[| :\-]+", raw) or
                (index + 1 < len(lines) and re.fullmatch(r"[| :\-]+", lines[index+1].strip())))
            if not raw.strip() or raw.startswith(("#", "<")) or table_syntax:
                if layout and isinstance(layout[-1], str):
                    layout[-1] += line
                else:
                    layout.append(line)
                continue
            cells = [plain(cell) for cell in raw.strip("|").split("|")] if raw.startswith("|") else []
            bold = re.match(r"(?:- )?\*\*(.+?)\*\*", raw)
            source = cells[0] if cells else plain(bold[1]) if bold else heading
            fixed = heading == "固定译名" and bool(cells)
            target = cells[1] if fixed else ""
            kind = "person" if fixed or "小传" in heading or "亲属" in heading or "工作人员" in heading else (
                "slang" if doc == "thai-chinese" or "口癖" in heading or "梗" in heading else "lore")
            aliases = list(dict.fromkeys(WORD.findall(source)))
            style = target if fixed and target in ("Lena", "Miu", "Lumi") else ""
            if style:
                aliases += {"Lena": ["ลีน่า", "Lalina", "Lorena"], "Miu": ["หมิว", "Natsha"], "Lumi": ["น้องลูมี่","BabyLUMI"]}[style]
            alert = ""
            if style == "Lena":
                alert = "同句提及แม่或จีจี้时，回看是在叫 Lena 还是 Leena Gigi。"
            if doc == "thai-chinese" and "เหงา" in source:
                alert = "เหงา 与 หนาว 在现场噪声中容易混听。"
                aliases += ["เหงา", "หนาว"]
            eid = f"{doc}-{index+1:03d}"
            entry = dict(id=eid, doc=doc, section=heading, anchor=anchor, kind=kind,
                         tags=["LenaMiu" if doc == "lenamiu" else "通用"], source=source, target=target,
                         aliases=list(dict.fromkeys(aliases)), subtitle_style=style, voice_traits="", homophone_alert=alert,
                         markdown=raw)
            entry["handoff_note"] = initial_shared_note(entry)
            catalog["entries"].append(entry)
            layout.append({"entry": eid, "ending": ending})
    return catalog


def append_entry(book, entry):
    doc = entry["doc"]
    layout = book["documents"][doc]
    # A new card is independent of the original document's table structure.
    if not any(item == "\n## Studio 维护条目\n\n" for item in layout):
        layout.append("\n## Studio 维护条目\n\n")
    layout.append({"entry": entry["id"], "ending": "\n\n"})
    book["entries"].append(entry)


def guardrails(book):
    defaults = (("calendar", "พ.ศ.", "佛历年份", "先核对年份语境和原片数字，现代泰国佛历年份减 543 可换为公历。"),
                ("public-sources", "王室、政治、宗教与未公开亲属姓名", "", "仅按本段原声和可核实公开出处翻译；对未公开的姓名或关系保留疑点。"))
    for key, source, target, note in defaults:
        append_entry(book, dict(id="guard-"+key, doc="thai-chinese", section="Studio 维护条目", anchor="",
            kind="slang", source=source, target=target, tags=["通用"], aliases=[], subtitle_style="",
            voice_traits="", homophone_alert="", markdown=f"- **{source}**　{note}"))


def render(book, doc):
    entries = {row["id"]: row for row in book["entries"]}
    output = []
    for node in book["documents"][doc]:
        if isinstance(node, str):
            output.append(node)
        elif node["entry"] in entries:
            output.extend((entries[node["entry"]]["markdown"], node["ending"]))
    for row in book["entries"]:
        if row["doc"] == doc and row.get("render_details"):
            detail = [row["kind"], *row["tags"], *row["aliases"], row["subtitle_style"], row["voice_traits"], row["homophone_alert"],
                      row.get("handoff_note","")]
            output.append(f"\n- **{row['source']}**　{'　'.join(x for x in [row['target'], *detail] if x)}\n")
            if row.get("watch_khrap"):
                output.append("  遇到 ครับ 时复核发言归属、转述与模仿。\n")
    return "".join(output)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            pending.unlink(missing_ok=True)
            raise
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def write_views(directory, book):
    for doc in DOCS:
        result = render(book, doc).encode("utf-8")
        path = directory / (doc + ".md")
        if not path.exists() or path.read_bytes() != result:
            atomic(path, result)


def commit(directory, book):
    with LOCK:
        marker = directory / ".knowledge-sync-pending"
        atomic(marker, b"1")
        atomic(directory / FILENAME, (json.dumps(book, ensure_ascii=False, indent=2)+"\n").encode("utf-8"))
        cached.cache_clear()
        write_views(directory, book)
        marker.unlink(missing_ok=True)


@lru_cache(maxsize=4)
def cached(path, mtime, size):
    book = json.loads(path.read_text(encoding="utf-8"))
    if book.get("schema_version") != 1:
        raise ValueError("未知知识库版本")
    return book


def load(directory):
    with LOCK:
        path = directory / FILENAME
        if not path.exists():
            return None
        stat = path.stat()
        book = cached(path, stat.st_mtime_ns, stat.st_size)
        marker = directory / ".knowledge-sync-pending"
        if marker.exists():
            write_views(directory, book)
            marker.unlink()
        return book
