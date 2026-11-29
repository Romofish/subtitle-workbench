"""Search the editorial Markdown sources together with the current project's glossary."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata
from . import studio_kb_store as catalog


KNOWLEDGE = Path(__file__).resolve().parents[2] / "docs" / "knowledge"
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
WORD = re.compile(r"[ก-๙]{2,}|[A-Za-z][A-Za-z0-9'-]{2,}|[\u4e00-\u9fff]{2,}|\d{3,}")


def clean(value):
    return LINK.sub(r"\1", value).replace("**", "").replace("`", "").replace("<br>", " ").strip()


def normalize(value):
    return unicodedata.normalize("NFC", value).casefold()


@lru_cache(maxsize=32)
def read_entries(path, mtime, size):
    entries = []
    heading = path.stem
    lines = path.read_text(encoding="utf-8").splitlines()
    for number, raw in enumerate(lines, 1):
        if raw.startswith("#"):
            heading = raw.strip("# ")
            continue
        if not raw.strip() or raw.startswith("<"):
            continue
        if raw.startswith("|"):
            if number < len(lines) and re.fullmatch(r"[| :\-]+",lines[number]):
                continue
            cells = [clean(cell) for cell in raw.strip("|").split("|")]
            if len(cells) < 2 or re.fullmatch(r"[-: ]+", cells[0]):
                continue
            source = cells[0]
            note = "　".join(cells[1:])
        else:
            note = clean(raw.lstrip("- "))
            bold = re.match(r"(?:- )?\*\*(.+?)\*\*", raw)
            source = clean(bold[1]) if bold else heading
        refs = [url for _, url in LINK.findall(raw) if url.startswith("https://")]
        is_term = heading == "固定译名" and raw.startswith("|")
        target = cells[1] if is_term else ""
        if is_term:
            note = "　".join(cells[2:])
        entry = dict(source=source, target=target, note=note, kind="term" if is_term else "background", section=heading,
                     origin=f"docs/knowledge/{path.name}:{number}", links=refs)
        # Only the subject of each entry is an automatic match. Full article text is manually searchable.
        terms = tuple(dict.fromkeys(WORD.findall(normalize(source))))
        entries.append((entry, terms, normalize(" ".join((heading, source, target, note)))))
    return entries


def tagged(project, entry):
    tags = project.get("kb_tags", ["LenaMiu", "通用"])
    return not tags or bool(set(tags).intersection(entry["tags"]))


@lru_cache(maxsize=12)
def projected_entries(path, mtime, size, tags):
    book = catalog.cached(path, mtime, size)
    rows = []
    for entry in book["entries"]:
        if tagged({"kb_tags": tags}, entry):
            info = catalog.facts(entry)
            row = dict(source=entry["source"], target=entry["target"], note=info["note"], section=entry["section"],
                       origin=f"docs/knowledge/{entry['doc']}.md" + ("#"+entry["anchor"] if entry["anchor"] else ""),
                       links=[r["url"] for r in info["links"]])
            subjects = tuple(normalize(s) for s in [entry["source"], *entry["aliases"]] if s)
            hay = normalize(" ".join([*subjects, entry["target"], entry["section"], row["note"], entry["voice_traits"]]))
            if row["target"] and entry["kind"] in ("term", "person"):
                rows.append((row | {"kind": "term"}, subjects, hay))
            if row["note"] or entry["voice_traits"]:
                rows.append((row | {"kind": "background"}, subjects, hay))
    return rows


def document_entries(project=None):
    path = KNOWLEDGE / catalog.FILENAME
    if catalog.load(KNOWLEDGE) is not None:
        stat = path.stat()
        yield from projected_entries(path, stat.st_mtime_ns, stat.st_size, tuple((project or {}).get("kb_tags", ["LenaMiu","通用"])))
        return
    for path in sorted(KNOWLEDGE.glob("*.md")):
        if path.name == "README.md":
            continue
        info = path.stat()
        yield from read_entries(path, info.st_mtime_ns, info.st_size)


def project_terms(project):
    for term in project.get("glossary", []):
        if term.get("source") and term.get("target"):
            yield dict(source=term["source"], target=term["target"], note=term.get("note", ""),
                       kind="term", origin="项目术语表", section="本项目", links=[])


def search_knowledge(project, query):
    query = normalize(query.strip())
    terms = [row for row in project_terms(project) if query in normalize(" ".join((row['source'], row['target'], row['note'])))]
    matches = [(query in normalize(row['source']), row) for row, _, haystack in document_entries(project) if query in haystack]
    matches.sort(key=lambda item: not item[0])
    return (terms + [row for _, row in matches])[:50]


def relevant_knowledge(project, text, *, match_targets=False, people=()):
    text = normalize(text)
    background_text = " ".join([text, *(normalize(name) for name in people if name)])
    terms = [row for row in project_terms(project) if normalize(row['source']) in text or
             (match_targets and normalize(row['target']) in text)]
    overrides = {normalize(row["source"]) for row in terms}
    ranked = []
    for row, subjects, _ in document_entries(project):
        if row["kind"] == "term":
            source = normalize(row["source"])
            if source not in overrides and not overrides.intersection(subjects) and (any(s in text for s in subjects) or (match_targets and normalize(row["target"]) in text)):
                terms.append(row)
                overrides.add(source)
            continue
        hits = [token for token in subjects if token in background_text]
        if hits:
            ranked.append((max(map(len, hits)), row))
    ranked.sort(key=lambda item: -item[0])
    return terms + [row for _, row in ranked[:6]]


@lru_cache(maxsize=4)
def fallback_book(directory, stamps):
    return catalog.build(directory)


def available_book():
    book = catalog.load(KNOWLEDGE)
    if book is not None:
        return book
    try:
        stats = [(KNOWLEDGE/(name+".md")).stat() for name in catalog.DOCS]
    except FileNotFoundError:
        return None
    return fallback_book(KNOWLEDGE,tuple((s.st_mtime_ns,s.st_size) for s in stats))


def handoff_context(project):
    book = available_book()
    entries = [r for r in book["entries"] if tagged(project, r)] if book else []
    profiles = []
    terms = {}
    for r in entries:
        if r["kind"] in ("term", "person") and r["target"]:
            terms[normalize(r["source"])] = dict(source=r["source"], target=r["target"], note=r.get("handoff_note",""))
        if r["kind"] == "person" and (r.get("handoff_note") or r["voice_traits"] or r["homophone_alert"]):
            profiles.append(dict(name=r["target"] or r["source"], voice_traits=r["voice_traits"],
                homophone_alert=r["homophone_alert"], note=r.get("handoff_note","")))
    for r in project_terms(project):
        # Project notes can contain reviewed sentences. Only the explicit bilingual spelling travels.
        terms[normalize(r["source"])] = dict(source=r["source"],target=r["target"],note="")
    return dict(glossary=list(terms.values()), profiles=profiles, episode_note=project.get("episode_note", ""))


def thai_risks(project, cue):
    text = cue.get("source_text", "")
    if not text and not cue.get("zh_text"):
        return []
    risks = []
    book = available_book() if text else None
    if "ครับ" in text and cue.get("speaker"):
        if book:
            watch = any(r["kind"]=="person" and r.get("watch_khrap",r["target"] in ("Lena","Miu")) and tagged(project,r)
                        and cue["speaker"] in (r["source"], r["target"], *r["aliases"]) for r in book["entries"])
        else:
            watch = cue["speaker"] in ("Lena","Miu")
        if watch:
            risks.append("thai_particle_gender_mismatch")
    numbers = (text + " " + cue.get("zh_text", "")).translate(str.maketrans("๐๑๒๓๔๕๖๗๘๙","0123456789"))
    if "พ.ศ." in numbers or re.search(r"(?<!\d)25\d{2}(?!\d)", numbers):
        risks.append("buddhist_era_year")
    if not text:
        return risks
    for r in book["entries"] if book else ():
        if not r["homophone_alert"] or not tagged(project, r):
            continue
        if r["target"] == "Lena":
            found = "ลีน่า" in text and any(s in text for s in ("จีจี้", "แม่"))
        else:
            found = any(s in text for s in [r["source"], *r["aliases"]] if re.search("[ก-๙]", s))
        if found:
            risks.append("homophone_watch")
            break
    return risks
