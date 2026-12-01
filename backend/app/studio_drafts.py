"""Machine glosses for speaker review, independent of subtitle revisions and final Chinese text."""
from bisect import bisect_right
from collections import Counter
from contextlib import closing
import hashlib
from html import escape, unescape
import json
import logging
import re
from typing import NamedTuple
from typing import Literal

from fastapi import APIRouter, HTTPException
import httpx
from pydantic import BaseModel, Field, SecretStr

from . import studio_knowledge, studio_mt
from .subtitles import has_thai_source
from .store import connect, read_project, now

router = APIRouter(prefix="/api/studio")
Provider = str
MT_TOKEN_BUDGET = 6000
MT_TARGET_LIMIT = 24
MT_REFERENCE_BUDGET = 1200
logger = logging.getLogger(__name__)
CUE_MARKER = re.compile(
    r"(?:(?:<|&lt;|＜)\s*(?P<xml_close>[/／]?)\s*[sSｓＳ]\s*(?P<xml_id>[0-9０-９]{1,10})\s*(?:>|&gt;|＞)"
    r"|[\[［【]\s*(?P<bracket_close>[/／]?)\s*[sSｓＳ]\s*(?P<bracket_id>[0-9０-９]{1,10})\s*[\]］】])"
)


class DraftLine(NamedTuple):
    number: int
    sid: str
    text: str
    context: dict
    signature: str
    scene: int

    @property
    def tag(self):
        return f"s{self.number:03d}"


def is_fragment(source):
    """Isolated Thai consonant or unattached Thai diacritics at a turn boundary."""
    return bool(re.fullmatch(r"[ก-ฮ]|[ัิ-ฺ็-๎]+", source.strip()))


def usable_translation(text):
    return bool(text and not CUE_MARKER.search(text) and "```" not in text
                and (not re.search(r"[\u0e01-\u0e4e]", text) or re.search(r"[\u3400-\u9fff]", text)))


def tables(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS studio_draft_choices (pid TEXT PRIMARY KEY, provider TEXT NOT NULL)")
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_glosses (
        pid TEXT, model TEXT, source TEXT, zh TEXT NOT NULL, PRIMARY KEY(pid,model,source))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_gloss_jobs (
        pid TEXT PRIMARY KEY, provider TEXT, status TEXT, created TEXT, error TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_turn_drafts (
        pid TEXT, model TEXT, sid TEXT, signature TEXT, zh TEXT NOT NULL,
        PRIMARY KEY(pid, model, sid, signature))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_draft_supplements (
        pid TEXT, base_model TEXT, sid TEXT, signature TEXT, model TEXT NOT NULL, zh TEXT NOT NULL,
        PRIMARY KEY(pid, base_model, sid, signature))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_draft_gemini_jobs (
        pid TEXT PRIMARY KEY, model TEXT NOT NULL)""")


# Only project-scoped text is portable. Jobs, credentials and voice samples are local.
ARCHIVE_COLUMNS = {
    "studio_draft_choices": ("provider",),
    "studio_turn_drafts": ("model", "sid", "signature", "zh"),
    "studio_draft_supplements": ("base_model", "sid", "signature", "model", "zh"),
    "studio_glosses": ("model", "source", "zh"),
}


def portable_drafts(pid):
    with closing(connect()) as conn:
        tables(conn)
        conn.execute("BEGIN")
        return {table: [list(r) for r in conn.execute(
            f"SELECT {','.join(columns)} FROM {table} WHERE pid=? ORDER BY rowid", (pid,))]
            for table, columns in ARCHIVE_COLUMNS.items()}


def validate_archive(bundle):
    if not isinstance(bundle, dict) or set(bundle)-set(ARCHIVE_COLUMNS):
        raise HTTPException(422, "初译备份结构无效")
    for table, rows in bundle.items():
        columns = ARCHIVE_COLUMNS[table]
        if not isinstance(rows,list) or len(rows)>300000:
            raise HTTPException(422, "初译备份行数无效")
        seen = set()
        for row in rows:
            if (not isinstance(row,list) or len(row)!=len(columns) or
                    any(not isinstance(v,str) or len(v)>50000 for v in row)):
                raise HTTPException(422, "初译备份内容无效")
            if table=="studio_draft_choices" and row[0] != "off" and not studio_mt.model_id(row[0]):
                raise HTTPException(422, "未知初译模型")
            key=tuple(row[:3] if table == "studio_draft_supplements" else row[:-1])
            if key in seen:
                raise HTTPException(422, "初译备份包含重复记录")
            seen.add(key)


def restore_drafts(conn, pid, bundle):
    tables(conn)
    for table, rows in bundle.items():
        columns = ARCHIVE_COLUMNS[table]
        placeholders = ",".join("?" for _ in range(len(columns)+1))
        conn.executemany(f"INSERT INTO {table} (pid,{','.join(columns)}) VALUES ({placeholders})",
                         ((pid,*row) for row in rows))


def studio_project(pid):
    p = read_project(pid)
    track = p.get("track", {})
    supported = (track.get("asr") or {}).get("studio") or track.get("source_type") in {
        "human_import", "official", "platform_regular", "platform_auto", "external_asr", "local_asr"}
    if not supported or not has_thai_source(p):
        raise HTTPException(422, "请选择 Studio 听写项目或已确认为泰语的原文轨")
    return p


def cached(conn, pid, provider):
    return dict(conn.execute("SELECT source,zh FROM studio_glosses WHERE pid=? AND model=?",
                             (pid, studio_mt.model_id(provider))).fetchall())


def write_turn(conn, pid, provider, sid, signature, zh):
    write_turns(conn, pid, provider, [(sid, signature, zh)])


def write_turns(conn, pid, provider, rows):
    model = studio_mt.model_id(provider)
    with conn:
        conn.executemany("INSERT OR REPLACE INTO studio_turn_drafts VALUES (?,?,?,?,?)",
                         [(pid, model, sid, signature, zh) for sid, signature, zh in rows])


def live_turns(project):
    return sorted((s for s in project["segments"] if not s.get("deleted")),
                  key=lambda s: (s.get("start_ms", 0), s.get("end_ms", 0), s["segment_id"]))


def chapter_starts(project, turns):
    plan, media = project.get("gemini_plan"), project.get("media") or {}
    if not plan or not all(media.get(key) is not None for key in ("sha256","selected_audio_track","duration_ms")):
        return ()
    from .studio_gemini import source_snapshot
    if source_snapshot(media, turns) != plan.get("snapshot"):
        return ()
    return tuple(chapter["start_ms"] for chapter in plan["chapters"])


def turn_input(project, turns, position, source=None, starts=None):
    cue = turns[position]
    text = cue["source_text"] if source is None else source
    if starts is None:
        starts = chapter_starts(project, turns)
    speaker = cue.get("speaker", "") if cue.get("review_status") == "reviewed" else ""
    context = dict(speaker=speaker, before="", after="", terms=[], examples=[], background=[])
    if cue.get("review_status") == "reviewed" and cue.get("addressee"):
        context["addressee"] = cue["addressee"]
    for key, index in (("before", position-1), ("after", position+1)):
        if not 0 <= index < len(turns):
            continue
        neighbour = turns[index]
        if starts and bisect_right(starts, cue["start_ms"]) != bisect_right(starts, neighbour["start_ms"]):
            continue
        gap = max(cue.get("start_ms", 0) - neighbour.get("end_ms", 0),
                  neighbour.get("start_ms", 0) - cue.get("end_ms", 0))
        if gap > 8000:
            continue
        context[key] = neighbour["source_text"][:384]
        if context[key] and neighbour.get("review_status") == "reviewed" and neighbour.get("speaker"):
            context[f"{key}_speaker"] = neighbour["speaker"]
        if context[key] and neighbour.get("review_status") == "reviewed" and neighbour.get("addressee"):
            context[f"{key}_addressee"] = neighbour["addressee"]
        if (neighbour.get("manual_zh") and neighbour.get("review_status") == "reviewed"
                and not neighbour.get("translation_stale") and neighbour.get("zh_text") and context[key]):
            context["examples"].append(dict(source=context[key], target=neighbour["zh_text"][:384]))
    entries = studio_knowledge.relevant_knowledge(project, text, people=(speaker, context.get("addressee")))
    context["terms"] = [dict(source=e["source"], target=e["target"], note=e["note"][:160])
                        for e in entries if e["kind"]=="term"][:12]
    context["background"] = [(e["source"]+"　"+e["note"])[:240] for e in entries if e["kind"]=="background"][:2]
    signature = hashlib.sha256(json.dumps([1, text, context], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return text, context, signature


def saved_turns(conn, pid, provider):
    return {(r[0], r[1]):r[2] for r in conn.execute(
        "SELECT sid,signature,zh FROM studio_turn_drafts WHERE pid=? AND model=? ORDER BY rowid",
        (pid,studio_mt.model_id(provider)))}


def supplements(conn, pid, provider):
    return {(sid, signature): (model, zh) for sid, signature, model, zh in conn.execute(
        "SELECT sid,signature,model,zh FROM studio_draft_supplements WHERE pid=? AND base_model=? ORDER BY rowid",
        (pid, studio_mt.model_id(provider)))}


def write_supplements(conn, pid, provider, model, rows):
    conn.executemany("INSERT OR IGNORE INTO studio_draft_supplements VALUES (?,?,?,?,?,?)",
                     [(pid, studio_mt.model_id(provider), sid, signature, model, zh)
                      for sid, signature, zh in rows])


def draft_script(project):
    turns = live_turns(project)
    starts = chapter_starts(project, turns)
    script = []
    for i, cue in enumerate(turns):
        source = cue["source_text"]
        if source.strip() and not is_fragment(source):
            text, context, signature = turn_input(project, turns, i, starts=starts)
            script.append(DraftLine(i+1, cue["segment_id"], text, context, signature,
                                    bisect_right(starts, cue.get("start_ms", 0))))
    return script


def source_signature(cue):
    source = [cue.get("start_ms"), cue.get("end_ms"), cue["source_text"]]
    return hashlib.sha256(json.dumps(source, ensure_ascii=False).encode()).hexdigest()


def exact_drafts(rows):
    return {(sid, signature.partition(":")[0]): value for (sid, signature), value in rows.items()}


def previous_drafts(rows):
    # Older database rows and archives may only have the context signature.
    return {(sid, signature.partition(":")[2]): value for (sid, signature), value in rows.items()
            if ":" in signature}


def with_source_signatures(rows, sources):
    return [(sid, signature + ":" + sources[sid], zh) for sid, signature, zh in rows]


def pending_drafts(conn, pid, provider, script):
    saved = exact_drafts(saved_turns(conn, pid, provider))
    extra = exact_drafts(supplements(conn, pid, provider))
    return [line for line in script if (line.sid, line.signature) not in saved
            and (line.sid, line.signature) not in extra]


def batch_request(project, script, targets, repair=False):
    if repair:
        text = "\n".join(f"[{line.tag}]{escape(line.text.strip())}[/{line.tag}]" for line in targets)
        marker_guide = "Preserve both bracket markers [sNUMBER] and [/sNUMBER] exactly. "
    else:
        text = "\n".join(f"<{line.tag}>{escape(line.text.strip())}</{line.tag}>" for line in targets)
        marker_guide = "Preserve both XML markers <sNUMBER> and </sNUMBER> exactly. "
    wanted = {line.number for line in targets}
    terms, examples, backgrounds, people, scene_starts = {}, {}, {}, {}, {}
    for line in targets:
        context = line.context
        if context.get("speaker") or context.get("addressee"):
            who = f"{context.get('speaker') or '?'} → {context.get('addressee') or '?'}"
            people.setdefault(who, []).append(line.tag)
        scene_starts.setdefault(line.scene, line.tag)
        for term in context["terms"]:
            terms.setdefault(term["source"], term)
        for example in context["examples"]:
            examples.setdefault(example["source"], example)
        for background in context["background"]:
            backgrounds[background] = None

    # The tags are stable within the script, including between original and resumed runs.
    first, last = targets[0].number, targets[-1].number
    reference = [line for line in script if line.number not in wanted]
    reference.sort(key=lambda line: max(first - line.number, line.number - last, 0))
    guidance = [
        "Read the input lines in order as part of one Thai conversation before translating. "
        "Use the episode and surrounding turns to resolve pronouns and names. "
        "Write natural spoken Simplified Chinese subtitles, preserving tone, repetition and ambiguous relationships. "
        "Only translate dialogue between the supplied markers. " + marker_guide
        + "Keep one complete marked record per input line. Preserve each identifier, including gaps between identifiers. "
        "Never merge turns, add explanations, invent facts or return context-only lines.",
        "Project: " + project.get("name", "")[:160],
        "Episode notes: " + (project.get("episode_note") or "")[:1200],
        "Scene starts: " + ", ".join(scene_starts.values()),
        "Confirmed speaker → addressee by tag: " + "; ".join(
            f"{who} = {', '.join(tags)}" for who, tags in people.items()),
        "Relevant background: " + " | ".join(backgrounds)[:1600],
        "Term usage: " + " | ".join(t["source"] + " " + t["note"] for t in terms.values() if t["note"])[:640],
    ]
    context = {"terms": list(terms.values())[:24], "examples": list(examples.values())[:4]}
    guide = "\n".join(guidance)
    options = studio_mt.translation_options(context | {"batch_guide": guide})
    # Use the available window for read-only context, prioritizing the nearest turns.
    spare = min(MT_REFERENCE_BUDGET, MT_TOKEN_BUDGET
                - token_estimate(text + json.dumps(options, ensure_ascii=False)))
    if reference and spare > 80:
        selected = []
        for line in reference:
            speaker = line.context.get("speaker")
            addressee = line.context.get("addressee")
            people_hint = f" [{speaker or '?'} → {addressee or '?'}]" if speaker or addressee else ""
            item = f"{line.tag}{people_hint} {line.text.strip()}"
            spare -= token_estimate(item) + 4
            if spare < 0:
                break
            selected.append((line.number, item))
        if selected:
            guide += "\nRead-only Thai turns in original order, keyed by tag:\n"
            guide += "\n".join(item for _, item in sorted(selected))
    return text, context | {"batch_guide": guide}


def token_estimate(text):
    # Uncached tokenizer: estimate Thai/CJK at one token per character and Latin at four per token.
    wide = sum(not char.isascii() for char in text)
    return wide + (len(text) - wide + 3) // 4


def planned_targets(project, script, targets, repair=False):
    if len(targets) > MT_TARGET_LIMIT:
        yield from split_targets(project, script, targets, repair)
        return
    text, context = batch_request(project, script, targets, repair)
    options = studio_mt.translation_options(context)
    estimated_input = token_estimate(text + json.dumps(options, ensure_ascii=False))
    estimated_output = sum(13 + len(line.text) for line in targets)
    if len(targets) == 1 or max(estimated_input, estimated_output) <= MT_TOKEN_BUDGET:
        yield targets, text, context
        return
    yield from split_targets(project, script, targets, repair)


def scene_cut(targets):
    middle = len(targets) // 2
    boundaries = [i for i in range(max(1, middle * 2 // 3), min(len(targets), max(2, middle * 4 // 3 + 1)))
                  if targets[i-1].scene != targets[i].scene]
    return min(boundaries, key=lambda i: abs(i - middle), default=middle)


def split_targets(project, script, targets, repair=False):
    cut = scene_cut(targets)
    yield from planned_targets(project, script, targets[:cut], repair)
    yield from planned_targets(project, script, targets[cut:], repair)


def matched_drafts(response, targets):
    """Use unique, matching boundaries; never infer a missing subtitle ID from its position."""
    markers = []
    for marker in CUE_MARKER.finditer(response):
        family = "xml" if marker["xml_id"] else "bracket"
        number = int(marker[f"{family}_id"])
        closing = bool(marker[f"{family}_close"])
        markers.append((number, closing, family, marker))
    counts = Counter(number for number, _, _, _ in markers)
    wanted = {line.number for line in targets}
    matched = {}
    for left, right in zip(markers, markers[1:]):
        number, closing, family, start = left
        if counts[number] != 2 or closing or right[:3] != (number, True, family):
            continue
        if number not in wanted:
            # A complete unseen ID could mean the whole reply was silently renumbered.
            return {}
        subtitle = unescape(response[start.end():right[3].start()]).strip()
        if usable_translation(subtitle):
            matched[number] = subtitle
    return matched


def translate_single(line, translate):
    # Only one cue is sent as the translation target. Context stays in the MT options.
    try:
        response = translate(line.text.strip(), line.context)
    except studio_mt.TranslationLimit:
        response = translate(line.text.strip(), None)
    response = response.strip()
    named_terms = {term["target"].casefold() for term in line.context["terms"]}
    if (not usable_translation(response) or "\n" in response
            or (not re.search(r"[\u3400-\u9fff]", response)
                and response.casefold() not in named_terms | {line.text.strip().casefold()})):
        raise studio_mt.IncompleteTranslation("单句没有返回可用的中文译文。")
    return [(line.sid, line.signature, response)]


def translate_batch(project, script, batch, translate, stopped, repair=False):
    if stopped():
        raise RuntimeError("任务中断，已生成的初译可继续使用。")
    targets, text, context = batch
    try:
        response = translate(text, context)
    except studio_mt.TranslationLimit:
        if len(targets) == 1:
            yield translate_single(targets[0], translate)
            return
        for smaller in split_targets(project, script, targets, repair):
            try:
                yield from translate_batch(project, script, smaller, translate, stopped, repair)
            except studio_mt.IncompleteTranslation:
                continue
        return
    except studio_mt.IncompleteTranslation:
        response = ""
    matched = matched_drafts(response, targets)
    if matched:
        yield [(line.sid, line.signature, matched[line.number]) for line in targets if line.number in matched]
    missing = [line for line in targets if line.number not in matched]
    if not missing:
        return
    logger.warning("Qwen subtitle mapping: %s/%s valid (repair=%s)", len(matched), len(targets), repair)
    if len(targets) == 1:
        yield translate_single(targets[0], translate)
        return
    if repair:
        for line in missing:
            if stopped():
                raise RuntimeError("任务中断，已生成的初译可继续使用。")
            try:
                yield translate_single(line, translate)
            except studio_mt.IncompleteTranslation:
                continue
        return
    # A reply with mostly unusable IDs has already failed at this output size.
    # Keep the surrounding script and reduce the number of requested rows for the recovery pass.
    plan = split_targets if len(missing) > 1 and len(missing) * 2 > len(targets) else planned_targets
    for retry in plan(project, script, missing, repair=True):
        try:
            yield from translate_batch(project, script, retry, translate, stopped, repair=True)
        except studio_mt.IncompleteTranslation:
            continue


def queue(conn, pid, provider, gemini_model=None):
    if not studio_mt.enabled(provider):
        raise HTTPException(422,"请选择可用的初翻模型")
    tables(conn)
    row = conn.execute("""SELECT j.status,j.provider,g.model FROM studio_gloss_jobs j
        LEFT JOIN studio_draft_gemini_jobs g USING(pid) WHERE j.pid=?""", (pid,)).fetchone()
    if row and row[0] in ("running","queued"):
        if row[1] != provider or row[2] != gemini_model:
            raise HTTPException(409,"当前初译任务仍在进行，请等它完成再切换。")
        return
    conn.execute("INSERT OR REPLACE INTO studio_gloss_jobs VALUES (?,?,?,?,NULL)", (pid,provider,"queued",now()))
    if gemini_model:
        conn.execute("INSERT OR REPLACE INTO studio_draft_gemini_jobs VALUES (?,?)", (pid, gemini_model))
    else:
        conn.execute("DELETE FROM studio_draft_gemini_jobs WHERE pid=?", (pid,))


class Choose(BaseModel):
    provider: str
    mode: Literal["primary", "gemini", "local"] = "primary"


class DraftChoice(BaseModel):
    provider: Provider


class Credentials(BaseModel):
    region: Literal["beijing","singapore"] | None = None
    workspace: str | None = Field(default=None,max_length=80,pattern=r"^(?:[a-zA-Z0-9][a-zA-Z0-9-]*)?$")
    key: SecretStr = SecretStr("")
    model: str | None = Field(default=None, max_length=128)


@router.get("/draft-settings")
def settings():
    return studio_mt.settings()


@router.get("/draft-models")
def draft_models():
    return studio_mt.catalogue()


@router.put("/draft-settings")
def set_key(body: Credentials):
    key = body.key.get_secret_value().strip()
    if len(key) > 1024 or any(c.isspace() for c in key):
        raise HTTPException(422,"API Key 格式无效")
    studio_mt.store_credentials(body.region,body.workspace,key,body.model)
    return studio_mt.settings()


@router.post("/draft-settings/test")
def check_draft_connection():
    status = studio_mt.status()
    if not status["configured"]:
        raise HTTPException(422, "请先保存千问 API Key。")
    try:
        with studio_mt.translator(status["provider"]) as translate:
            translate("สวัสดี")
    except studio_mt.httpx.RequestError as exc:
        raise HTTPException(502, "无法连接阿里云百炼，请检查网络后重试。") from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, "千问未返回可读取的测试译文。") from exc
    return {"model": status["model"], "message": "千问已返回测试译文。Key、地域和所选模型可用。"}


@router.get("/projects/{pid}/drafts")
def drafts(pid: str, provider: Provider | None = None):
    return project_drafts(studio_project(pid), provider)


@router.get("/projects/{pid}/knowledge")
def knowledge(pid: str, q: str = ""):
    return {"entries": studio_knowledge.search_knowledge(read_project(pid), q[:300])}


def project_drafts(project, provider=None):
    from . import studio_gemini_api

    pid = project["project_id"]
    turns = live_turns(project)
    starts = chapter_starts(project, turns)
    settings = studio_mt.status()
    gemini_config = studio_gemini_api.settings()
    qwen_configured = settings.get("configured", settings.get("qwen", False))
    default_provider = settings.get("provider", studio_mt.DEFAULT_PROVIDER)
    services = dict(qwen_configured=qwen_configured, default_provider=default_provider,
                    gemini_model=gemini_config.get("model") if gemini_config.get("configured") else None)
    with closing(connect()) as conn:
        tables(conn)
        job = conn.execute("""SELECT j.provider,j.status,j.error,g.model FROM studio_gloss_jobs j
            LEFT JOIN studio_draft_gemini_jobs g USING(pid) WHERE j.pid=?""", (pid,)).fetchone()
        configured = ((project.get("track", {}).get("asr") or {}).get("studio") or {}).get("draft_provider")
        chosen = conn.execute("SELECT provider FROM studio_draft_choices WHERE pid=?", (pid,)).fetchone()
        historical = conn.execute("""SELECT 1 FROM studio_turn_drafts WHERE pid=? AND model=?
            UNION ALL SELECT 1 FROM studio_glosses WHERE pid=? AND model=? LIMIT 1""",
            (pid, studio_mt.MODEL["local"], pid, studio_mt.MODEL["local"])).fetchone() is not None
        selected = provider or (chosen[0] if chosen else job[0] if job else configured)
        if not studio_mt.model_id(selected) and selected != "off":
            selected = "local" if historical else default_provider if qwen_configured or services["gemini_model"] else "off"
        if selected == "off":
            sources = [(i, cue) for i, cue in enumerate(turns, 1) if cue["source_text"].strip()]
            fragments = {cue["segment_id"]: cue["source_text"] for _, cue in sources if is_fragment(cue["source_text"])}
            remaining = [i for i, cue in sources if cue["segment_id"] not in fragments]
            return dict(provider="off", model="", state="idle", values={}, legacy_values={}, fragments=fragments,
                        remaining_numbers=remaining, total=len(sources), historical=historical, error=None, **services)

        saved = saved_turns(conn,pid,selected)
        legacy = cached(conn,pid,selected)
        extra = supplements(conn,pid,selected)
        local_saved = saved_turns(conn,pid,"local") if historical and selected != "local" else {}
        old_turns = {}
        if selected == "local":
            for row in conn.execute("SELECT sid,signature,zh FROM studio_turn_drafts WHERE pid=? AND model=? ORDER BY rowid",
                                    (pid, studio_mt.MODEL["local"])):
                old_turns.setdefault(row["sid"], []).append(dict(signature=row["signature"], zh=row["zh"]))

    previous = previous_drafts(extra) | {key: (None, zh) for key, zh in previous_drafts(saved).items()}
    saved = exact_drafts(saved)
    extra = exact_drafts(extra)
    values, legacy_values, fragments = {}, {}, {}
    remaining = []
    total = local_available = 0
    for i, cue in enumerate(turns):
        sid, text = cue["segment_id"], cue["source_text"]
        if not text.strip():
            continue
        total += 1
        if is_fragment(text):
            fragments[sid] = text
            continue
        _, _, signature = turn_input(project, turns, i, starts=starts)
        key = (sid, signature)
        if key in saved:
            values[sid] = {"number":i+1,"source":text,"zh":saved[key]}
        elif key in extra:
            model, zh = extra[key]
            values[sid] = {"number":i+1,"source":text,"zh":zh,"model":model}
        else:
            remaining.append(i+1)
            local_available += bool(local_saved.get(key, "").strip())
            earlier = previous.get((sid, source_signature(cue)))
            if earlier:
                model, zh = earlier
                legacy_values[sid] = {"source":text,"zh":zh,"model":model or studio_mt.model_id(selected)}
            elif text in legacy:
                legacy_values[sid] = {"source":text,"zh":legacy[text]}
    current_job = job if job and job[0] == selected else None
    return dict(provider=selected,model=studio_mt.model_id(selected),values=values,legacy_values=legacy_values,
                historical=historical, old_turns=old_turns,
                fragments=fragments,total=total,local_available=local_available,remaining_numbers=remaining,**services,
                running_model=current_job[3] if current_job else None,
                state=current_job[1] if current_job else "idle",error=current_job[2] if current_job else None)


@router.put("/projects/{pid}/draft-choice")
def choose_provider(pid: str, body: DraftChoice):
    project = studio_project(pid)
    if body.provider not in ("off","local") and not studio_mt.enabled(body.provider):
        raise HTTPException(422,"此模型尚未完成月度采用登记")
    with closing(connect()) as conn, conn:
        tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("SELECT provider,status FROM studio_gloss_jobs WHERE pid=?", (pid,)).fetchone()
        if job and job["provider"] != body.provider and job["status"] in ("running", "queued"):
            raise HTTPException(409, "当前初译仍在运行。")
        conn.execute("INSERT OR REPLACE INTO studio_draft_choices VALUES (?,?)", (pid, body.provider))
    return project_drafts(project, body.provider)


@router.post("/projects/{pid}/drafts",status_code=202)
def start(pid: str, body: Choose):
    project = studio_project(pid)
    if not studio_mt.enabled(body.provider):
        raise HTTPException(422,"请选择已启用的初翻模型")
    gemini_model = None
    if body.mode == "gemini":
        from . import studio_gemini_api
        config = studio_gemini_api.settings()
        if not config["configured"]:
            raise HTTPException(503, "请先在「服务与设置」保存 Gemini API Key。")
        gemini_model = studio_gemini_api.selected_model(config["model"])
    elif body.mode == "primary":
        settings = studio_mt.status()
        if not settings.get(body.provider, settings.get("qwen", False)):
            raise HTTPException(503,"请先配置所选的初译模型")
    with closing(connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if body.mode == "local":
            apply_local(conn, pid, body.provider, project)
        else:
            queue(conn, pid, body.provider, gemini_model)
        conn.execute("INSERT OR REPLACE INTO studio_draft_choices VALUES (?,?)", (pid, body.provider))
    return drafts(pid,body.provider)


def apply_local(conn, pid, provider, project):
    tables(conn)
    if conn.execute("SELECT 1 FROM studio_gloss_jobs WHERE pid=? AND status IN ('running','queued')",
                    (pid,)).fetchone():
        raise HTTPException(409, "请等待当前初译完成后再使用本地初译。")
    pending = pending_drafts(conn, pid, provider, draft_script(project))
    if not pending:
        return
    local = saved_turns(conn, pid, "local")
    rows = [(line.sid, line.signature, local[line.sid, line.signature]) for line in pending
            if local.get((line.sid, line.signature), "").strip()]
    if not rows:
        raise HTTPException(409, "当前待译句没有同版本的本地初译。")
    sources = {cue["segment_id"]: source_signature(cue) for cue in live_turns(project) if cue["source_text"].strip()}
    write_supplements(conn, pid, provider, studio_mt.model_id("local"), with_source_signatures(rows, sources))
    remaining = len(pending) - len(rows)
    conn.execute("DELETE FROM studio_draft_gemini_jobs WHERE pid=?", (pid,))
    conn.execute("INSERT OR REPLACE INTO studio_gloss_jobs VALUES (?,?,?,?,?)",
                 (pid, provider, "partial" if remaining else "completed", now(),
                  f"还有 {remaining} 句待译。" if remaining else None))


def recover():
    with closing(connect()) as conn, conn:
        tables(conn)
        conn.execute("UPDATE studio_gloss_jobs SET status='retired',error=NULL WHERE status IN ('running','queued') AND provider='local'")
        conn.execute("""UPDATE studio_gloss_jobs SET status='failed',error='调用中断，已保存的逐句译文可继续使用。'
                        WHERE status='running' AND provider NOT IN ('off','local')""")


def run_one(stopped=lambda:False):
    with closing(connect()) as conn:
        tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT j.pid,j.provider,g.model FROM studio_gloss_jobs j
            LEFT JOIN studio_draft_gemini_jobs g USING(pid)
            WHERE j.status='queued' AND j.provider NOT IN ('off','local') ORDER BY j.created LIMIT 1""").fetchone()
        if not row:
            return False
        pid,provider,gemini_model = row
        conn.execute("UPDATE studio_gloss_jobs SET status='running' WHERE pid=?", (pid,))
        conn.commit()
        state,error = "completed",None
        try:
            project = studio_project(pid)
            script = draft_script(project)
            pending = pending_drafts(conn, pid, provider, script)
            sources = {cue["segment_id"]: source_signature(cue) for cue in live_turns(project) if cue["source_text"].strip()}
            if pending and gemini_model:
                from . import studio_draft_gemini
                for completed in studio_draft_gemini.translate_groups(project, script, pending, gemini_model, stopped, scene_cut):
                    with conn:
                        write_supplements(conn, pid, provider, gemini_model, with_source_signatures(completed, sources))
            elif pending:
                with studio_mt.translator(provider) as translate:
                    for batch in planned_targets(project, script, pending):
                        try:
                            for completed in translate_batch(project, script, batch, translate, stopped):
                                write_turns(conn, pid, provider, with_source_signatures(completed, sources))
                        except studio_mt.IncompleteTranslation:
                            continue
            latest = draft_script(studio_project(pid))
            remaining = pending_drafts(conn, pid, provider, latest)
            if remaining:
                state,error = "partial", f"还有 {len(remaining)} 句缺少可用译文。可续译，或按编号回听原声。"
        except HTTPException as exc:
            state,error = "failed",str(exc.detail)
        except httpx.RequestError:
            state,error = "failed", "无法连接阿里云百炼，请检查网络后续译。"
        except Exception as exc:
            state = "failed"
            error = str(exc) if isinstance(exc,RuntimeError) else "翻译服务暂时不可用，请检查配置和连接后续译。"
        conn.execute("UPDATE studio_gloss_jobs SET status=?,error=? WHERE pid=?", (state,error,pid))
        conn.commit()
    return True
