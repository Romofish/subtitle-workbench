"""Versioned production reviews, blind Thai handoff and full timeline comparison."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from contextlib import closing
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from . import studio_drafts
from .store import connect, mutate_project, now, read_project, uid
from .studio_gemini_reference import thai_reference
from .subtitles import has_thai_source, live_segments, new_segment, parse_subtitles, time_ms, timestamp


router = APIRouter(prefix="/api/studio/projects/{pid}")
Role = Literal["gemini", "codex", "merged", "special"]
Kind = Literal["dialogue", "song", "screen", "note"]
MAX_UPLOAD = 20 * 1024 * 1024
TIME = re.compile(r"\d{1,4}:[0-5]\d:[0-5]\d[.,]\d{3}")
HEADERS = {"start_ms":"原片起点", "end_ms":"原片终点", "kind":"类别", "speaker":"说话人",
           "addressee":"受话人", "th":"听校泰文", "literal":"直译锚点", "zh":"简体中文",
           "grade":"置信度", "note":"疑点与依据", "position":"画面位置", "reason":"合稿理由"}


class Row(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    kind: Kind = "dialogue"
    speaker: str = Field(default="", max_length=100, pattern=r"^[^\r\n]*$")
    addressee: str = Field(default="", max_length=100, pattern=r"^[^\r\n]*$")
    th: str = ""
    literal: str = ""
    zh: str = ""
    grade: Literal["", "A", "B", "C", "D"] = ""
    note: str = ""
    position: str = ""
    reason: str = ""


def invalid(message):
    return HTTPException(422, message)


def parse_rows(raw, filename, duration=None):
    if not raw or len(raw) > MAX_UPLOAD:
        raise invalid("请选择 20 MiB 以内的 UTF-8 TSV 或 SRT。")
    if filename.lower().endswith(".srt"):
        rows = [Row(start_ms=s["start_ms"], end_ms=s["end_ms"], zh=s["source_text"]).model_dump()
                for s in parse_subtitles(raw, filename)]
    else:
        try:
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter="\t", strict=True)
            headers = reader.fieldnames or []
            if not {"原片起点","原片终点"} <= set(headers) or not ({"简体中文","中文"} & set(headers)):
                raise invalid("TSV 必须有原片起点、原片终点及简体中文（或中文）列。")
            rows = []
            for i, line in enumerate(reader, 2):
                if None in line or any(value is None for value in line.values()):
                    raise invalid(f"第 {i} 行列数不匹配。")
                values = {k:line[h].strip() for k,h in HEADERS.items() if h in line}
                values["zh"] = (line.get("简体中文") or line.get("中文") or "").strip()
                values["th"] = (line.get("听校泰文") or line.get("泰文") or line.get("原话") or line.get("原字") or "").strip()
                values["note"] = (line.get("疑点与依据") or line.get("疑点") or line.get("备注") or line.get("排版建议") or "").strip()
                if "原字" in line and "类别" not in line:
                    values["kind"]="screen"
                for field in ("start_ms", "end_ms"):
                    if not TIME.fullmatch(values[field]):
                        raise invalid(f"第 {i} 行应使用原片时码 HH:MM:SS.mmm。")
                    values[field] = time_ms(values[field])
                try:
                    row = Row(**values).model_dump()
                except ValidationError as exc:
                    raise invalid(f"第 {i} 行的类别、说话人或置信度无效。") from exc
                rows.append(row)
        except (UnicodeDecodeError, csv.Error) as exc:
            raise invalid("回稿需要是列数一致的 UTF-8 TSV。") from exc
    if not rows or len(rows) > 50000 or any(r["end_ms"] <= r["start_ms"] or
            (duration and r["end_ms"] > duration) for r in rows):
        raise invalid("请核对稿件是否为空或原片时码超出范围。")
    return sorted(rows, key=lambda r:(r["start_ms"],r["end_ms"]))


def tsv(data, columns):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(data)
    return stream.getvalue().encode("utf-8-sig")


def attachment(raw, filename, mime):
    return Response(raw, media_type=mime, headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(filename)})


def newest(project, role):
    return next((r for r in reversed(project.get("production_reviews", [])) if r["role"] == role), None)


def review(project, rid):
    found = next((r for r in project.get("production_reviews", []) if r["id"] == rid), None)
    if not found:
        raise HTTPException(404, "未找到此版本。")
    return found


def source_signature(project):
    media = project.get("media") or {}
    turns = [(s["segment_id"],s["start_ms"],s["end_ms"],s["source_text"],s.get("speaker"),s.get("addressee"))
             for s in live_segments(project)]
    data = [media.get("sha256"),media.get("selected_audio_track"),turns]
    return hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()


def is_current(project,version):
    current=source_signature(project)
    return current==version["snapshot"] or current in project.get("production_timelines",{}).get(version["snapshot"],[])


def applicable(project, version):
    if not is_current(project,version):
        raise HTTPException(409, "原片、泰文、人物或话轮时轴已变更，请核对并重新导入回稿。")


def initial_snapshot(project):
    drafts = studio_drafts.project_drafts(project)
    selected = {**drafts.get("legacy_values",{}), **drafts["values"]}
    rows = [dict(sid=s["segment_id"], start_ms=s["start_ms"], end_ms=s["end_ms"], th=s["source_text"],
                 speaker=s.get("speaker","") if s.get("review_status")=="reviewed" else "",
                 kind=s.get("kind","dialogue"), zh=selected.get(s["segment_id"],{}).get("zh",""),
                 legacy=s["segment_id"] in drafts.get("legacy_values",{}) and s["segment_id"] not in drafts["values"])
            for s in live_segments(project)]
    base_model = drafts.get("model", "")
    used = set()
    for row in rows:
        if row["zh"]:
            model = selected[row["sid"]].get("model")
            if model:
                row["draft_model"] = model
            used.add(model or base_model)
    models = ([base_model] if base_model in used else []) + sorted(used - {base_model})
    return dict(model=" / ".join(models) if models else base_model, rows=rows)


def validate_production_reviews(project):
    versions = project.get("production_reviews", [])
    if not isinstance(versions,list):
        raise invalid("制作稿履历无效。")
    seen = set()
    try:
        requests=project.get("production_special_requests",[])
        if not isinstance(requests,list):
            raise ValueError()
        for request in requests:
            if (not isinstance(request,dict) or not isinstance(request["id"],str) or not isinstance(request["snapshot"],str)
                    or not isinstance(request["links"],dict) or not isinstance(request["hashes"],dict) or not isinstance(request["items"],list)):
                raise ValueError()
            for q in request["items"]:
                if not isinstance(q["question"],str) or not isinstance(q["sid"],str) or not 0<=q["clip_start_ms"]<=q["start_ms"]<q["end_ms"]<=q["clip_end_ms"]:
                    raise ValueError()
                if not isinstance(q["files"],list) or any(name not in request["hashes"] for name in q["files"]):
                    raise ValueError()
        timelines=project.get("production_timelines",{})
        if not isinstance(timelines,dict) or any(not isinstance(k,str) or not isinstance(v,list) or
                any(not isinstance(x,str) for x in v) for k,v in timelines.items()):
            raise ValueError()
        observations=project.get("screen_observations",[])
        if not isinstance(observations,list):
            raise ValueError()
        for item in observations:
            ScreenObservation.model_validate(item)
            if not isinstance(item["id"],str) or item["start_ms"]>=item["end_ms"]:
                raise ValueError()
        for v in versions:
            if not isinstance(v,dict) or not isinstance(v["id"],str) or v["id"] in seen or v["role"] not in ("gemini","codex","merged","special"):
                raise ValueError()
            if any(not isinstance(v.get(k),str) for k in ("snapshot","model","created","package_id")) or not isinstance(v["rows"],list) or not v["rows"]:
                raise ValueError()
            for item in v["rows"]:
                if Row.model_validate(item).end_ms <= item["start_ms"]:
                    raise ValueError()
            if not isinstance(v["links"],dict) or any(x not in seen for x in v["links"].values()):
                raise ValueError()
            if v["role"]=="gemini":
                snap = v["initial"]
                if not isinstance(snap["model"],str) or not isinstance(snap["rows"],list):
                    raise ValueError()
                for item in snap["rows"]:
                    if not isinstance(item.get("sid"),str) or Row.model_validate(item).end_ms <= item["start_ms"]:
                        raise ValueError()
            seen.add(v["id"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise invalid("制作稿履历、原始时码或关联版本无效。") from exc
    from .studio_typesetting import validate_layouts
    validate_layouts(project)


class ScreenObservation(BaseModel):
    start_ms:int=Field(ge=0)
    end_ms:int=Field(gt=0)
    original:str=Field(default="",max_length=2000)
    position:str=Field(default="",max_length=500)
    note:str=Field(default="",max_length=1000)


@router.get("/screen-observations")
def observations(pid:str):
    return read_project(pid).get("screen_observations",[])


@router.post("/screen-observations")
def add_observation(pid:str,body:ScreenObservation):
    def change(p):
        duration=(p.get("media") or {}).get("duration_ms")
        if body.end_ms<=body.start_ms or (duration and body.end_ms>duration) or not any((body.original,body.position,body.note)):
            raise invalid("请核对画面字起止时间，填写原字、位置或备注。")
        item=dict(id=uid(),**body.model_dump())
        p.setdefault("screen_observations",[]).append(item)
        return {"id":item["id"]}
    return mutate_project(pid,"human","screen_observation",change,undoable=False)


def find_chain(project, role, base_id=""):
    if role=="gemini":
        return {}
    predecessor = "gemini" if role=="codex" else "codex"
    base = review(project,base_id) if base_id else newest(project,predecessor)
    if base is None or base["role"] != predecessor:
        raise HTTPException(409, f"需要先保存{' Gemini 泰文底稿' if predecessor=='gemini' else ' Codex 独译'}。")
    applicable(project, base)
    return {**base["links"],predecessor:base["id"]}


def import_translation(pid, raw, model, package_id, *, role="gemini", filename="review.tsv", base_id="",expected_snapshot="",
                       expected_official_snapshot="", expected_official_draft=False):
    project = read_project(pid)
    if expected_official_draft:
        from .studio_gemini import check_official_draft
        check_official_draft(project)
    if expected_official_snapshot:
        from .studio_gemini_v4 import check_official_snapshot
        check_official_snapshot(project, expected_official_snapshot)
    if expected_snapshot and expected_snapshot!=source_signature(project):
        raise HTTPException(409,"原片、人物或泰文在外发后发生变化，请检查回稿对应版本。")
    if not has_thai_source(project) or role not in ("gemini","codex","merged","special"):
        raise invalid("请使用泰语项目和有效稿件类型。")
    rows = parse_rows(raw,filename,(project.get("media") or {}).get("duration_ms"))
    links = {} if role=="special" else find_chain(project,role,base_id)
    if role=="codex" and not any(thai_reference({"source_text":r["th"]}) for r in review(project,links["gemini"])["rows"]):
        raise invalid("Gemini 版本缺听校泰文，请先导入带泰文的回稿。")
    if role=="special":
        from .studio_export import special_manifest
        pack=next((s for s in project.get("production_special_requests",[]) if s["id"]==package_id),None)
        if not pack:
            pack=special_manifest(pid,package_id)
        if not is_current(project,pack):
            raise HTTPException(409,"特别审查包对应的原片或话轮已经变化。")
        for r in rows:
            if not any(t["start_ms"]<r["end_ms"] and r["start_ms"]<t["end_ms"] and
                       t["clip_start_ms"]<=r["start_ms"]<r["end_ms"]<=t["clip_end_ms"] for t in pack["items"]):
                raise invalid("特别审查答复含未选中或使用片内时码的区间。")
        if any(not any(r["start_ms"]<t["end_ms"] and t["start_ms"]<r["end_ms"] for r in rows) for t in pack["items"]):
            raise invalid("特别审查回稿没有覆盖全部所选话轮，未辨明处也请保留对应疑点。")
        links = pack["links"]
    digest = hashlib.sha256(raw).hexdigest()
    revision = project["document_revision"]
    version = dict(id=uid(), role=role, model=model[:160], package_id=package_id[:180], created=now(),
                   snapshot=source_signature(project), rows=rows,links=links,digest=digest)
    if expected_official_snapshot:
        version["official_thai_snapshot"] = expected_official_snapshot
    if role=="gemini":
        version["initial"] = initial_snapshot(project)
    def change(p):
        if p["document_revision"] != revision:
            raise HTTPException(409,"项目已更新，请重新导入。")
        versions = p.setdefault("production_reviews",[])
        duplicate = next((v for v in versions if all(v.get(k)==version.get(k) for k in
            ("digest","role","package_id","links","snapshot","model","initial"))),None)
        if duplicate:
            return {"id":duplicate["id"],"reused":True}
        versions.append(version)
        return {"id":version["id"],"rows":len(rows)}
    return mutate_project(pid,"studio","import_"+role,change,undoable=False)


@router.post("/gemini/import-review")
async def upload(pid:str, file:UploadFile=File(...), role:Role=Form("gemini"), model:str=Form(""),
                 package_id:str=Form(""), base_id:str=Form("")):
    return import_translation(pid,await file.read(MAX_UPLOAD+1),model,package_id,role=role,
                              filename=file.filename or "review.tsv",base_id=base_id)


@router.get("/gemini/reviews")
def versions(pid:str):
    read_project(pid)
    # A queryable SQLite relation over the portable project history keeps a
    # single authoritative record, including for restored project copies.
    with closing(connect()) as conn:
        conn.execute("""CREATE VIEW IF NOT EXISTS studio_gemini_reviews AS
            SELECT p.project_id AS pid, json_extract(r.value,'$.id') AS review_id,
                   json_extract(r.value,'$.created') AS created, r.value AS document
            FROM projects AS p, json_each(p.document,'$.production_reviews') AS r""")
        result=conn.execute("""SELECT review_id, created, json_extract(document,'$.role'),
                 json_extract(document,'$.model'), json_extract(document,'$.package_id'),
                 json_extract(document,'$.links'), json_array_length(document,'$.rows')
                 FROM studio_gemini_reviews WHERE pid=? ORDER BY created,review_id""",(pid,)).fetchall()
    return [dict(id=i,created=c,role=r,model=m,package_id=k,links=json.loads(links),count=n)
            for i,c,r,m,k,links,n in result]


@router.get("/gemini/reviews/{review_id}/independent-thai")
def independent(pid:str, review_id:str):
    p = read_project(pid)
    version = review(p,review_id)
    if version["role"]!="gemini":
        raise invalid("独译材料须取自 Gemini 听校泰文稿。")
    applicable(p,version)
    rows = [(timestamp(r["start_ms"],"vtt"),timestamp(r["end_ms"],"vtt"),r["kind"],
             thai_reference({"source_text":r["th"]})) for r in version["rows"]]
    if not any(r[-1] for r in rows):
        raise invalid("此版本没有听校泰文，请导入含泰文的 Gemini TSV。")
    return attachment(tsv(rows,["原片起点","原片终点","类别","听校泰文"]),
                      f"Codex-独译-{version['id']}.tsv","text/tab-separated-values")


def group_rows(tracks):
    # Screen text and simultaneous dialogue occupy separate comparison lanes.
    groups = []
    for screen in (False,True):
        ordered=sorted(((r["start_ms"],r["end_ms"],name,i,r) for name,rows in tracks.items()
                        for i,r in enumerate(rows) if (r.get("kind","dialogue") in ("screen","note"))==screen),
                       key=lambda v:(v[0],v[1],v[2],v[3]))
        group=None
        for start,end,name,index,row in ordered:
            if group is None or start>=group["end_ms"]:
                group={"start_ms":start,"end_ms":end,**{k:[] for k in tracks}}
                groups.append(group)
            group["end_ms"]=max(group["end_ms"],end)
            group[name].append({**row,"index":index})
    return sorted(groups,key=lambda g:(g["start_ms"],g["end_ms"]))


def diff_flags(group):
    initial, gemini = group["initial"],group["gemini"]
    branches = [group.get(k,[]) for k in ("initial","gemini","codex")]
    texts = [" ".join(r.get("zh","") for r in branch).strip() for branch in branches]
    flags=[]
    if any(r.get("kind","dialogue") in ("dialogue","song") and not r.get("th","").strip() for r in gemini):
        flags.append("missing_thai")
    thai=" ".join(r.get("th","") for r in gemini or initial)
    has_zh_neg=lambda t:bool(re.search("不|没|無|无|别|勿|未|莫",t))
    if (len({has_zh_neg(t) for t in texts if t})>1 or
            (re.search("ไม่|อย่า|ห้าม",thai) and texts[1] and not has_zh_neg(texts[1]))):
        flags.append("negation_mismatch")
    def numbers(text):
        return {str(int(x)-543) if 2400<=int(x)<=2699 else str(int(x))
                for x in re.findall(r"\d{1,10}",text)}
    num_sets=[numbers(t) for t in texts if t]
    if numbers(thai):
        num_sets.append(numbers(thai))
    if num_sets and any(s!=num_sets[0] for s in num_sets[1:]):
        flags.append("number_or_year_mismatch")
    speakers=lambda rows:{r["speaker"] for r in rows if r.get("speaker")}
    named=[speakers(r) for r in branches if speakers(r)]
    if named and any(s!=named[0] for s in named[1:]):
        flags.append("speaker_conflict")
    if (not gemini or not group.get("codex")) and (initial or gemini):
        flags.append("coverage_gap")
    if any(r.get("grade") in ("C","D") or r.get("note") for b in branches[1:] for r in b):
        flags.append("low_confidence")
    if len({t for t in texts if t})>1:
        flags.append("draft_divergence")
    return flags


def comparison(p,v):
    gemini=review(p,v["links"]["gemini"]) if "gemini" in v["links"] else v
    chain={k:review(p,rid) for k,rid in v["links"].items()} | {v["role"]:v}
    tracks={"initial":gemini["initial"]["rows"],"gemini":gemini["rows"],
            "codex":chain.get("codex",{}).get("rows",[]),"merged":chain.get("merged",{}).get("rows",[]),
            "special":chain.get("special",{}).get("rows",[])}
    groups=group_rows(tracks)
    pending=[{"sid":s["segment_id"],"start_ms":s["start_ms"],"end_ms":s["end_ms"],"kind":s.get("kind","dialogue"),
              "question":s.get("special_review_note","")}
             for s in live_segments(p) if s.get("special_review")]
    requests=[{"sid":q["sid"],"start_ms":q["start_ms"],"end_ms":q["end_ms"],"kind":q.get("kind","dialogue"),
               "question":q["question"],"package_id":req["id"]}
              for req in p.get("production_special_requests",[]) for q in req["items"]]
    taken=[s for s in live_segments(p) if s.get("production_review_id")]
    for g in groups:
        g["flags"]=diff_flags(g)
        visual=next(r for key in tracks for r in g[key]).get("kind","dialogue") in ("screen","note")
        intersects=lambda s:(s.get("kind","dialogue") in ("screen","note"))==visual and g["start_ms"]<s["end_ms"] and s["start_ms"]<g["end_ms"]
        g["special_questions"]=[q for q in [*pending,*requests] if intersects(q)]
        g["adopted"]=[{k:s.get(k) for k in ("segment_id","start_ms","end_ms","zh_text","manual_zh","production_review_id")}
                      for s in taken if intersects(s)]
    return {"id":v["id"],"role":v["role"],"initial_model":gemini["initial"]["model"],"groups":groups,
            "stale":not is_current(p,v)}


@router.get("/gemini/reviews/{review_id}")
def report(pid:str,review_id:str):
    project=read_project(pid)
    return comparison(project,review(project,review_id))


class Apply(BaseModel):
    base_revision:int
    groups:list[int] | None=None


@router.post("/gemini/reviews/{review_id}/apply")
def apply(pid:str,review_id:str,body:Apply):
    def change(p):
        from .main import invalidate_candidates
        if body.base_revision!=p["document_revision"]:
            raise HTTPException(409,"项目已更新，请重新查看差异。")
        version=review(p,review_id)
        if version["role"] not in ("merged","special"):
            raise HTTPException(409,"请先保存三稿对照后的合稿建议。")
        applicable(p,version)
        all_groups=comparison(p,version)["groups"]
        indices=set(range(len(all_groups)) if body.groups is None else body.groups)
        if any(i<0 or i>=len(all_groups) for i in indices):
            raise invalid("所选区间不在对照报告中。")
        live=live_segments(p)
        before_signature=source_signature(p)
        by_id={s["segment_id"]:s for s in p["segments"]}
        request=next((r for r in p.get("production_special_requests",[]) if r["id"]==version["package_id"]),{})
        target_ids={q["sid"] for q in request.get("items",[])}
        def belongs(s):
            todo=[s["segment_id"]]
            visited=set()
            while todo:
                sid=todo.pop()
                if sid in target_ids:
                    return True
                if sid not in visited:
                    visited.add(sid)
                    todo.extend(by_id.get(sid,{}).get("parent_ids",[]))
            return False
        applied, skipped=0,[]
        for index in sorted(indices):
            g=all_groups[index]
            chosen=g[version["role"]]
            if not chosen:
                continue
            visual=chosen[0]["kind"] in ("screen","note")
            items=[s for s in live if (s.get("kind","dialogue") in ("screen","note"))==visual and
                   g["start_ms"]<s["end_ms"] and s["start_ms"]<g["end_ms"]]
            # A targeted reply can amend one line in a larger overlapping group.
            if version["role"]=="special":
                items=[s for s in items if any(r["start_ms"]<s["end_ms"] and s["start_ms"]<r["end_ms"] for r in chosen)]
                if target_ids:
                    items=[s for s in items if belongs(s)]
                if not items:
                    skipped.append({"group":index,"reason":"无法对应原审查对象，保留回稿供手动合入"})
                    continue
            def aligned(row):
                overlaps=[s for s in items if s["start_ms"]<row["end_ms"] and row["start_ms"]<s["end_ms"]]
                if len(overlaps)>1 and row["speaker"]:
                    named=[s for s in overlaps if s.get("speaker")==row["speaker"]]
                    if named:
                        return named
                return overlaps
            origins_per_row=[aligned(r) for r in chosen]
            ambiguous=any(any(a["segment_id"]!=b["segment_id"] and a.get("speaker")!=b.get("speaker")
                               and a["start_ms"]<b["end_ms"] and b["start_ms"]<a["end_ms"]
                               for i,a in enumerate(origins) for b in origins[i+1:]) for origins in origins_per_row)
            if ambiguous:
                skipped.append({"group":index,"reason":"同时发言者无法唯一对应，请先厘清说话人"})
                continue
            covered={s["segment_id"] for origins in origins_per_row for s in origins}
            if any(s["segment_id"] not in covered for s in items):
                skipped.append({"group":index,"reason":"已保留回稿未覆盖的原话轮"})
            items=[s for s in items if s["segment_id"] in covered]
            if any(s.get("manual_zh") for s in items) or any(not r["zh"].strip() for r in chosen):
                skipped.append({"group":index,"reason":"人工手修或有空译，留作审阅"})
                continue
            if len(items)==len(chosen)==1:
                item,r=items[0],chosen[0]
                if (item["zh_text"]==r["zh"] and item.get("production_review_id")==review_id):
                    continue
                changes_source=bool(r["th"]) and r["th"]!=item["source_text"]
                if changes_source:
                    item.update(source_text=r["th"],source_revision=item["source_revision"]+1)
                item["timing_changed"]=(r["start_ms"],r["end_ms"])!=(item["start_ms"],item["end_ms"])
                role_notes=[]
                for key in ("speaker","addressee"):
                    if item.get("review_status")=="reviewed" and item.get(key) and r[key] and item[key]!=r[key]:
                        role_notes.append(f"已核{key} {item[key]}，回稿 {r[key]}")
                    elif r[key]:
                        item[key]=r[key]
                item.update(zh_text=r["zh"],confidence_grade=r["grade"],review_note=r["note"],
                            kind=r["kind"],start_ms=r["start_ms"],end_ms=r["end_ms"],
                            translation_stale=False,review_status="needs_review",production_review_id=review_id)
                item["review_note"]=" · ".join(n for n in [r["note"],*role_notes] if n)
                item["revision"]+=1
            else:
                if any(not r["th"] for r in chosen):
                    skipped.append({"group":index,"reason":"分合句或新增行需要泰文依据"})
                    continue
                if version["role"]=="special" and any(not any(r["start_ms"]<=s["start_ms"] and r["end_ms"]>=s["end_ms"]
                         for r in chosen) for s in items):
                    skipped.append({"group":index,"reason":"回稿只覆盖部分重叠话轮"})
                    continue
                for old in items:
                    old["deleted"]=True
                    old["revision"]+=1
                for r,origins in zip(chosen,origins_per_row):
                    item=new_segment(r["start_ms"],r["end_ms"],r["th"],r["zh"],[s["segment_id"] for s in origins])
                    item.update(kind=r["kind"],speaker=r["speaker"],addressee=r["addressee"],manual_zh=False,
                                review_status="needs_review",confidence_grade=r["grade"],review_note=r["note"],
                                production_review_id=review_id)
                    questions=[s for s in origins if s.get("special_review")]
                    if questions:
                        item["special_review"]=True
                        item["special_review_note"]=" / ".join(dict.fromkeys(s.get("special_review_note","") for s in questions))[:500]
                    matches=[s for s in origins if s.get("review_status")=="reviewed"]
                    for key in ("speaker","addressee"):
                        confirmed={s[key] for s in matches if s.get(key)}
                        if len(confirmed)==1:
                            name=next(iter(confirmed))
                            if item[key] and item[key]!=name:
                                item["review_note"]=(item["review_note"]+f" · 已核{key} {name}，回稿 {item[key]}").strip(" ·")
                            item[key]=name
                    p["segments"].append(item)
            applied+=len(chosen)
        if applied:
            invalidate_candidates(p)
            after_signature=source_signature(p)
            timelines=p.setdefault("production_timelines",{})
            for origin in {version["snapshot"],before_signature,*(k for k,values in timelines.items() if before_signature in values)}:
                values=timelines.setdefault(origin,[])
                if after_signature!=origin and after_signature not in values:
                    values.append(after_signature)
        return {"applied":applied,"skipped":skipped}
    return mutate_project(pid,"human","accept_production_review",change)
