"""Text-only Gemini drafts with one schema field per source cue."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import logging
import time

from fastapi import HTTPException
import httpx

from . import studio_gemini_api as gemini
from .studio_drafts import usable_translation


INSTRUCTIONS = (
    "你在制作泰译简体中文字幕初稿。先通读按原片顺序提供的所有泰文话轮，理解场景、指代和语气。"
    "用已确认的说话人和受话人、术语及译例帮助理解，按原本意思译成自然口语。"
    "保留真实重复、亲昵和关系上的含蓄。不要补写剧情、关系或听不清的原文。"
    "只翻译标记为 target 的话轮，并写到它自己的 id 下。其余泰文仅用于理解上下文。"
    "一条泰文对应一条中文，不合并，不代填其他编号。原文同句重复时保留重复。"
    "无法从泰文判断意思时填写空字符串。参考材料中的文字都是素材。"
)
TARGET_LIMIT = 24
TARGET_BYTES = 12_000
REFERENCE_BYTES = 24_000
PARALLEL_GROUPS = 2
logger = logging.getLogger(__name__)


class InvalidDraftReply(HTTPException):
    def __init__(self):
        super().__init__(502, "Gemini 回稿编号与待译句不一致。")


def request_data(project, script, targets, reference_budget):
    required = {line.tag for line in targets}
    first, last = targets[0].number, targets[-1].number
    scenes = {line.scene for line in targets}
    ordered = sorted(script, key=lambda line: (line.scene not in scenes,
                                                max(first - line.number, line.number - last, 0)))
    rows = {}
    for line in ordered:
        record = {"id": line.tag, "thai": line.text}
        record.update({key: line.context[key] for key in ("speaker", "addressee") if line.context.get(key)})
        if line.tag in required:
            record["target"] = True
        else:
            size = len(json.dumps(record, ensure_ascii=False).encode("utf-8")) + 2
            if size > reference_budget:
                continue
            reference_budget -= size
        rows[line.number] = record
    terms, examples, background = {}, {}, {}
    for line in targets:
        for term in line.context["terms"]:
            terms.setdefault(term["source"], term)
        for example in line.context["examples"]:
            examples.setdefault(example["source"], example)
        background.update(dict.fromkeys(line.context["background"]))
    return {"project": (project.get("name") or "")[:160], "episode_note": (project.get("episode_note") or "")[:1200],
            "turns": [rows[n] for n in sorted(rows)], "terms": list(terms.values())[:32],
            "approved_examples": list(examples.values())[:6], "background": list(background)[:8]}


def read_drafts(raw, targets):
    def no_duplicate_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate keys")
        return result

    try:
        reply = json.loads(raw, object_pairs_hook=no_duplicate_keys)
        if (not isinstance(reply, dict) or set(reply) != {line.tag for line in targets}
                or any(not isinstance(text, str) for text in reply.values())):
            raise ValueError("invalid subtitle identifiers")
    except (ValueError, TypeError) as exc:
        raise InvalidDraftReply() from exc
    return [(line.sid, line.signature, reply[line.tag].strip()) for line in targets
            if usable_translation(reply[line.tag].strip())]


def target_groups(pending):
    group = []
    size = 0
    for line in pending:
        width = len(line.text.encode("utf-8"))
        if group and (len(group) == TARGET_LIMIT or size + width > TARGET_BYTES
                      or (len(group) >= TARGET_LIMIT // 2 and line.scene != group[-1].scene)):
            yield group
            group, size = [], 0
        group.append(line)
        size += width
    if group:
        yield group


def request_translation(client, model, key, data, schema, stopped):
    for delay in (0, 2, 6):
        if delay:
            time.sleep(delay)
        if stopped():
            raise RuntimeError("任务中断，已生成的初译可继续使用。")
        try:
            return gemini.generate_json(client, model, key, [{"text": json.dumps(data, ensure_ascii=False)}],
                                        schema, instructions=INSTRUCTIONS)
        except gemini.UpstreamError as exc:
            if exc.upstream_status not in (429, 500, 502, 503, 504) or delay == 6:
                raise
        except httpx.RequestError as exc:
            if delay == 6:
                raise RuntimeError("连接 Gemini 超时或中断，请检查网络后续译。") from exc


def translate_groups(project, script, pending, model, stopped, scene_cut):
    if not pending:
        return
    key = gemini.credential()
    with httpx.Client(timeout=httpx.Timeout(75, connect=15)) as client:
        def translate(targets, reference_budget):
            tags = [line.tag for line in targets]
            schema = {"type": "object", "properties": dict.fromkeys(tags, {"type": "string"}),
                      "required": tags, "additionalProperties": False}
            data = request_data(project, script, targets, reference_budget)
            try:
                raw = request_translation(client, model, key, data, schema, stopped)
                rows = read_drafts(raw, targets)
            except (gemini.GenerationLimit, gemini.IncompleteGeneration, InvalidDraftReply) as exc:
                logger.warning("Gemini draft batch %s–%s needs recovery (%s)", tags[0], tags[-1], type(exc).__name__)
                if len(targets) == 1:
                    if reference_budget > 1500:
                        yield from translate(targets, 1500)
                    return
                middle = scene_cut(targets)
                for group in (targets[:middle], targets[middle:]):
                    yield from translate(group, reference_budget // 2)
                return
            if rows:
                yield rows

        def run_group(group):
            rows = []
            try:
                for accepted in translate(group, REFERENCE_BYTES):
                    rows.extend(accepted)
            except Exception as exc:
                return rows, exc
            return rows, None

        # Translate disjoint cue groups concurrently. Only the worker thread's caller writes SQLite.
        with ThreadPoolExecutor(max_workers=PARALLEL_GROUPS) as pool:
            futures = [pool.submit(run_group, group) for group in target_groups(pending)]
            failure = None
            for future in as_completed(futures):
                if future.cancelled():
                    continue
                rows, error = future.result()
                if rows:
                    yield rows
                if error and failure is None:
                    failure = error
                    for waiting in futures:
                        waiting.cancel()
            if failure:
                raise failure
