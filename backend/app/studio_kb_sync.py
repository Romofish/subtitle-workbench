"""Version-checked local editorial edits. The JSON is authoritative across restarts."""
import copy
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import studio_kb_store as store, studio_knowledge as knowledge
from .store import mutate_project, read_project

router = APIRouter(prefix="/api/studio")


class Card(BaseModel):
    revision: int = Field(ge=1)
    doc: Literal["lenamiu","thai-chinese"]
    kind: Literal["person","term","lore","slang"]
    source: str = Field(min_length=1, max_length=1800)
    target: str = Field(default="", max_length=300)
    tags: list[str] = Field(default_factory=list, max_length=40)
    aliases: list[str] = Field(default_factory=list, max_length=120)
    subtitle_style: str = Field(default="", max_length=80)
    voice_traits: str = Field(default="", max_length=1500)
    homophone_alert: str = Field(default="", max_length=1500)
    handoff_note: str = Field(default="", max_length=600)
    watch_khrap: bool = False
    markdown: str = Field(min_length=1, max_length=16000)


def get_book():
    book = store.load(knowledge.KNOWLEDGE)
    if book is None:
        raise HTTPException(409, "请先运行项目的知识库迁移脚本")
    return book


def write(revision, edit):
    with store.LOCK:
        book = copy.deepcopy(get_book())
        if revision != book["revision"]:
            raise HTTPException(409, "总库已有更新，请刷新并核对当前条目")
        changed = edit(book)
        if changed is not False:
            book["revision"] += 1
            store.commit(knowledge.KNOWLEDGE, book)
        return {"revision":book["revision"]}


@router.get("/kb/entries")
def entries(q: str = "", kind: str = "", tag: str = ""):
    book = get_book()
    query = knowledge.normalize(q.strip())
    results = []
    for item in book["entries"]:
        if (kind and item["kind"] != kind) or (tag and tag not in item["tags"]):
            continue
        if query in knowledge.normalize(" ".join([item["source"],item["target"],item["section"],item["markdown"],*item["aliases"],item["voice_traits"], item["homophone_alert"]])):
            results.append({"watch_khrap":item["target"] in ("Lena","Miu")} | item | store.facts(item))
    return {"revision":book["revision"], "entries":results}


def card_fields(body):
    fields = body.model_dump(exclude={"revision"})
    for key in ("source","target","voice_traits","homophone_alert","handoff_note","subtitle_style","markdown"):
        fields[key] = fields[key].strip()
    for key in ("aliases", "tags"):
        if any("\n" in value or len(value)>300 for value in fields[key]):
            raise HTTPException(422, "标签或别名过长或含换行")
        fields[key] = list(dict.fromkeys(v.strip() for v in fields[key] if v.strip()))
    if not fields["source"] or not fields["markdown"] or "\n" in fields["source"]:
        raise HTTPException(422, "请填写单行原词与条目正文")
    return fields


def find(book, entry_id):
    for item in book["entries"]:
        if item["id"] == entry_id:
            return item
    raise HTTPException(404, "条目不存在")


@router.post("/kb/entries")
def add(body: Card):
    fields = card_fields(body)
    eid = uuid4().hex
    def edit(book):
        store.append_entry(book, fields | dict(id=eid, section="Studio 维护条目", anchor="", render_details=True))
    return write(body.revision, edit) | {"id":eid}


@router.put("/kb/entries/{entry_id}")
def update(entry_id: str, body: Card):
    fields = card_fields(body)
    def edit(book):
        item = find(book, entry_id)
        if item["doc"] != body.doc:
            raise HTTPException(422, "已归档条目的文档归属固定")
        if item["markdown"].startswith("|"):
            if not fields["markdown"].startswith("|") or fields["markdown"].count("|") != item["markdown"].count("|") or "\n" in fields["markdown"]:
                raise HTTPException(422, "表格条目须保留本行的列数")
            cells = fields["markdown"].strip("|").split("|")
            if item["source"] != fields["source"] and cells[0].strip() == item["source"]:
                cells[0] = " " + fields["source"] + " "
            if item["section"] == "固定译名":
                cells[1] = " " + fields["target"] + " "
            fields["markdown"] = "|" + "|".join(cells) + "|"
        if any(item.get(k) != v for k,v in fields.items()):
            item.update(fields, render_details=True)
        else:
            return False
    return write(body.revision, edit)


@router.delete("/kb/entries/{entry_id}")
def remove(entry_id: str, revision: int):
    def edit(book):
        item = find(book, entry_id)
        book["entries"].remove(item)
        layout = book["documents"][item["doc"]]
        layout[:] = [n for n in layout if isinstance(n,str) or n["entry"] != entry_id]
    return write(revision, edit)


class Promote(BaseModel):
    source: str
    revision: int = Field(ge=1)
    base_document_revision: int = Field(ge=1)
    doc: Literal["lenamiu","thai-chinese"] = "lenamiu"


@router.post("/projects/{pid}/glossary/promote")
def promote(pid: str, body: Promote):
    project = read_project(pid)
    if project["document_revision"] != body.base_document_revision:
        raise HTTPException(409, "本期词已变化，请重新核对")
    term = next((r for r in project.get("glossary", []) if r["source"] == body.source), None)
    if not term:
        raise HTTPException(404, "请先保存本期词")
    def edit(book):
        prior = [r for r in book["entries"] if r["target"] and knowledge.normalize(r["source"]) == knowledge.normalize(term["source"])]
        if any(r["target"] == term["target"] for r in prior):
            return False
        if prior:
            raise HTTPException(409, "总库已有另一译名，请在总库比较后编辑")
        store.append_entry(book,dict(id=uuid4().hex, doc=body.doc, section="Studio 维护条目", anchor="", kind="term",
            tags=["通用" if body.doc=="thai-chinese" else "LenaMiu"], source=term["source"], target=term["target"],
            aliases=[], subtitle_style="", voice_traits="", homophone_alert="", handoff_note="", render_details=True,
            markdown=f"- **{term['source']}**　{term['target']}　{term.get('note','')}".rstrip()))
    return write(body.revision, edit)


class Metadata(BaseModel):
    base_document_revision: int = Field(ge=1)
    kb_tags: list[str] = Field(max_length=40)
    episode_note: str = Field(default="", max_length=600)


@router.patch("/projects/{pid}/meta")
def metadata(pid: str, body: Metadata):
    def edit(project):
        if body.base_document_revision != project["document_revision"]:
            raise HTTPException(409, "本期项目已更新，请刷新")
        if any(not t.strip() or len(t)>80 or "\n" in t for t in body.kb_tags):
            raise HTTPException(422, "项目标签无效")
        project.update(kb_tags=list(dict.fromkeys(t.strip() for t in body.kb_tags)), episode_note=body.episode_note.strip())
    return mutate_project(pid,"human","update_project_knowledge",edit,undoable=False)
