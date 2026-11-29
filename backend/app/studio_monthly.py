"""Local, blinded comparison on frozen Thai programme excerpts."""
from contextlib import closing
from hashlib import sha256
import json
from secrets import SystemRandom
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .store import connect, now, uid
from .studio_mt import MODEL_PATTERN
from .thai_metrics import edit_distance, normalized

router = APIRouter(prefix="/api/studio/model-watch/monthly")
ERRORS = ("negation", "reference", "address", "omission", "readability")


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    genre: Literal["interview", "event", "bgm"]
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    track: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    thai: str = Field(min_length=1, max_length=1500)
    chinese: str = Field(min_length=1, max_length=1500)
    speaker: str = Field(max_length=100)
    enrolled: bool

    @model_validator(mode="after")
    def interval(self):
        if self.end_ms <= self.start_ms or not normalized(self.thai):
            raise ValueError("样片区间或泰文参考无效")
        return self


class Output(BaseModel):
    thai: str = Field(max_length=1500)
    speaker: str = Field(max_length=100)
    chinese: str = Field(max_length=1500)


class System(BaseModel):
    mt_model: str | None = Field(default=None, pattern=MODEL_PATTERN)
    version: str = Field(min_length=1, max_length=200)
    outputs: dict[str, Output]


class Trial(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    samples: list[Reference] = Field(min_length=3, max_length=100)
    systems: list[System] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def comparable(self):
        ids = {sample.id for sample in self.samples}
        if len(ids) != len(self.samples) or {s.genre for s in self.samples} != {"interview", "event", "bgm"}:
            raise ValueError("提供不重复的样片编号并覆盖访谈、活动和重配乐三种场景")
        if len({s.version for s in self.systems}) != len(self.systems):
            raise ValueError("请标明各候选与现用系统的不同模型版本")
        if any(set(system.outputs) != ids for system in self.systems):
            raise ValueError("每套系统须覆盖相同样片，漏句的输出留空")
        return self


class Verdict(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    marks: dict[str, dict[str, list[Literal["negation", "reference", "address", "omission", "readability"]]]]


def db():
    connection = connect()
    connection.execute("""CREATE TABLE IF NOT EXISTS studio_monthly_trials (
        id TEXT PRIMARY KEY, digest TEXT UNIQUE, created TEXT, document TEXT NOT NULL)""")
    return connection


def summary(record):
    return {key: record[key] for key in ("id", "month", "suite", "complete", "created")}


def public(record):
    value = dict(record)
    if not value["complete"]:
        value["systems"] = {label: {"outputs": system["outputs"]} for label, system in record["systems"].items()}
    return value


@router.get("")
def list_trials():
    with closing(db()) as conn:
        return [summary(json.loads(row[0])) for row in conn.execute(
            "SELECT document FROM studio_monthly_trials ORDER BY created DESC")]


def get_record(conn, trial_id):
    row = conn.execute("SELECT document FROM studio_monthly_trials WHERE id=?", (trial_id,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到月度盲评")
    return json.loads(row[0])


@router.get("/{trial_id}")
def get_trial(trial_id: str):
    with closing(db()) as conn:
        return public(get_record(conn, trial_id))


@router.post("")
def begin(body: Trial):
    samples = sorted((s.model_dump() for s in body.samples), key=lambda s: s["id"])
    def digest(value):
        return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    suite = digest(samples)
    systems = sorted((s.model_dump() for s in body.systems), key=lambda s: s["version"])
    run = digest([body.month, suite, systems])
    SystemRandom().shuffle(systems)
    record = dict(id=uid(), created=now(), month=body.month, suite=suite, samples=samples,
                  systems={chr(65+i): system for i, system in enumerate(systems)}, complete=False)
    with closing(db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO studio_monthly_trials VALUES (?,?,?,?)",
                     (record["id"], run, record["created"], json.dumps(record, ensure_ascii=False)))
        stored = conn.execute("SELECT document FROM studio_monthly_trials WHERE digest=?", (run,)).fetchone()
        return public(json.loads(stored[0]))


@router.post("/{trial_id}/score")
def finish(trial_id: str, body: Verdict):
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        record = get_record(conn, trial_id)
        if record["complete"]:
            return public(record)
        systems = record["systems"]
        ids = {sample["id"] for sample in record["samples"]}
        if set(body.marks) != set(systems) or any(set(scores) != ids for scores in body.marks.values()):
            raise HTTPException(422, "请核对每份候选在所有样片上的译文")
        for label, system in systems.items():
            totals = {key: 0 for key in ("edits", "chars", "missed", "speaker_errors", "known",
                                         "false_identifications", "strangers", *ERRORS)}
            for sample in record["samples"]:
                result = system["outputs"][sample["id"]]
                gold, actual = normalized(sample["thai"]), normalized(result["thai"])
                totals["chars"] += len(gold)
                totals["edits"] += edit_distance(gold, actual)
                totals["missed"] += not actual
                if sample["enrolled"]:
                    totals["known"] += 1
                    totals["speaker_errors"] += result["speaker"] != sample["speaker"]
                else:
                    totals["strangers"] += 1
                    totals["false_identifications"] += bool(result["speaker"])
                for flag in set(body.marks[label][sample["id"]]):
                    totals[flag] += 1
            system["totals"] = totals
        record.update(complete=True, reason=body.reason, marks=body.marks)
        conn.execute("UPDATE studio_monthly_trials SET document=? WHERE id=?",
                     (json.dumps(record, ensure_ascii=False), trial_id))
        return public(record)


@router.post("/{trial_id}/adopt/{label}")
def adopt_model(trial_id: str, label: str):
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        record = get_record(conn, trial_id)
        system = record["systems"].get(label, {})
        model = system.get("mt_model")
        if not record["complete"] or not model:
            raise HTTPException(422, "请先完成盲评，并在样片报告中提供该系统实测的百炼 MT 型号。")
        conn.execute("""CREATE TABLE IF NOT EXISTS studio_adopted_mt (
            model TEXT PRIMARY KEY, trial TEXT NOT NULL, reason TEXT NOT NULL)""")
        conn.execute("INSERT OR REPLACE INTO studio_adopted_mt VALUES (?,?,?)", (model,trial_id,record["reason"]))
        record["adopted_model"] = model
        conn.execute("UPDATE studio_monthly_trials SET document=? WHERE id=?", (json.dumps(record,ensure_ascii=False),trial_id))
        return public(record)
