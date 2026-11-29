"""Local registry for reports delivered by Dot. No scheduler or external calls."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .store import connect, now

router = APIRouter(prefix="/api/studio/model-watch")
PROMPT = Path(__file__).resolve().parents[2] / "docs/dot-model-watch.md"
BASELINE = [
    {"model": "Typhoon Whisper Large v3", "errors": [41, 14, 31], "usage": "整片听写"},
    {"model": "Typhoon RNN-T", "errors": [22, 20, 35], "usage": "疑句复查"},
    {"model": "Qwen3-ASR 1.7B INT8", "errors": [95, 156, 71], "usage": "备用"},
    {"model": "Qwen3-ASR 0.6B INT8", "errors": [146, 154, 56], "usage": "已退役"},
]


class Report(BaseModel):
    content: str = Field(min_length=1, max_length=64000)


def prepare(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_model_reports (
        digest TEXT PRIMARY KEY, created TEXT NOT NULL, content TEXT NOT NULL)""")


@router.get("")
def overview():
    with closing(connect()) as conn:
        prepare(conn)
        rows = conn.execute("SELECT created,content FROM studio_model_reports ORDER BY created DESC")
        return dict(prompt=PROMPT.read_text(encoding="utf-8"), baseline=BASELINE,
                    ref_chars=[289,343,272], reports=[dict(row) for row in rows])


@router.post("/reports")
def import_report(body: Report):
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "巡查记录为空")
    digest = sha256(content.encode("utf-8")).hexdigest()
    with closing(connect()) as conn, conn:
        prepare(conn)
        inserted = conn.execute("INSERT OR IGNORE INTO studio_model_reports VALUES (?,?,?)",
                                (digest, now(), content)).rowcount
    return {"imported": bool(inserted)}
