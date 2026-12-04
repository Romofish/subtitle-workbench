"""Production handoff, special-review evidence and the station's Subtitle Edit kit."""
from __future__ import annotations

import hashlib
import io
import json
import math
from bisect import bisect_left, bisect_right
from contextlib import closing
import re
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from . import studio, studio_drafts, studio_gemini, studio_typesetting
from .store import connect, data_dir, read_project, uid
from .studio_review_diff import (HEADERS, MAX_UPLOAD, attachment, comparison, independent, invalid, is_current,
                                 newest, review, source_signature, tsv)
from .subtitles import live_segments, parse_subtitles, timestamp


router = APIRouter(prefix="/api/studio/projects/{pid}")
ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "assets/subtitles/speaker-styles-1080p.ass"
STATION_RULES = ROOT / "docs/subtitle-workflow.md"
SPECIAL_ID = re.compile(r"R-[0-9a-f]{32}")
STATION_STYLES = {"Lena","Miu","Lumi","Default","Offscreen","Unconfirmed"}


def clock(ms):
    return timestamp(ms,"vtt")


def packed(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
        for name,data in files.items():
            z.writestr(name,data)
    return out.getvalue()


def json_bytes(value):
    return json.dumps(value,ensure_ascii=False,indent=2).encode("utf-8")


@router.get("/gemini/reviews/{rid}/independent-kit")
def blind_kit(pid:str,rid:str):
    sheet=independent(pid,rid)
    project=read_project(pid)
    source=project.get("media") or {}
    files={"听校泰文.tsv":sheet.body,
           "原片与交接.json":json_bytes({k:source.get(k) for k in ("sha256","selected_audio_track","duration_ms")} |
                                      {"gemini_version":rid}),
           "站子翻译规范.md":STATION_RULES.read_bytes(),
           "独译说明.txt":"仅用听校泰文、同版原片及站规独立译成中文。听校泰文为空的区间回到原片核对。请保存含原片时码的 UTF-8 TSV。\n"
                         +"\t".join(HEADERS.values())+"\n"}
    return attachment(packed(files),"Codex-独立泰译中.zip","application/zip")


@router.get("/gemini/reviews/{rid}/production-handoff")
def handoff(pid:str,rid:str):
    p=read_project(pid)
    v=review(p,rid)
    if v["role"]=="gemini":
        raise HTTPException(409,"请先保存 Codex 独译，再导出含其他中文的合稿材料。")
    report=comparison(p,v)
    files={"三稿逐段对照.json":json_bytes(report)}
    fields=["原片起点","原片终点","类别","说话人","受话人","听校泰文","简体中文","置信度","疑点与依据","画面位置","合稿理由"]
    for key,label in (("initial","初翻"),("gemini","Gemini精翻"),("codex","Codex独译"),
                      ("merged","合稿建议"),("special","特别审查回稿")):
        lines=[]
        for g in report["groups"]:
            for r in g[key]:
                lines.append([clock(r["start_ms"]),clock(r["end_ms"])]+
                             [r.get(k,"") for k in ("kind","speaker","addressee","th","zh","grade","note","position","reason")])
        if lines:
            files[label+".tsv"]=tsv(lines,fields)
    visual=[]
    for g in report["groups"]:
        for r in g["merged"] or g["gemini"]:
            if r["kind"] in ("screen","note"):
                visual.append([clock(r["start_ms"]),clock(r["end_ms"]),r["th"],r["zh"],r["position"],r["note"]])
    visual.extend([clock(s["start_ms"]),clock(s["end_ms"]),s["original"],"",s["position"],s["note"]]
                  for s in p.get("screen_observations",[]))
    files["画面字线索.tsv"]=tsv(visual,["原片起点","原片终点","原字","中文","位置","备注"])
    files["制作交接.txt"]=("对照三个独立版本，给出建议译文、疑点和逐项理由，等待审阅。\n"
        "定稿后用同版原画通查标题、闪字、画面字与无对白片段，逐帧核时和定位。把花字、译注、动画写入整片 ASS。\n"
        "既有 SE 人工稿和书签先原样归档，从人工文件合入选定修订。按目标画幅检查 Logo、脸部和原泰文。\n")
    files["原片.json"]=json_bytes({k:(p.get("media") or {}).get(k) for k in ("sha256","selected_audio_track","duration_ms")})
    return attachment(packed(files),"Codex-三稿与制版交接.zip","application/zip")


class SpecialPack(BaseModel):
    segment_ids:list[str]|None=None
    base_id:str=""
    context_ms:int=Field(default=3000,ge=0,le=15000)


def special_root(pid):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",pid):
        raise invalid("项目编号无效。")
    return studio_gemini.package_root(pid).parent/"Gemini特别审查"


def digest_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle,"sha256").hexdigest()


def special_index(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS studio_special_packs (
        pid TEXT NOT NULL, pack_id TEXT NOT NULL, manifest_sha TEXT NOT NULL,
        PRIMARY KEY(pid,pack_id))""")


def special_folder(pid,pack_id):
    if not SPECIAL_ID.fullmatch(pack_id):
        raise invalid("特别审查包编号无效。")
    folder=special_root(pid)/pack_id
    with closing(connect()) as conn:
        special_index(conn)
        row=conn.execute("SELECT manifest_sha FROM studio_special_packs WHERE pid=? AND pack_id=?",(pid,pack_id)).fetchone()
    index=folder/"manifest.json"
    if not row or not index.is_file():
        raise HTTPException(404,"未找到特别审查包。")
    if folder.is_symlink() or index.is_symlink() or digest_file(index)!=row[0]:
        raise HTTPException(409,"特别审查清单已变化，请重新生成审查包。")
    return folder


def special_manifest(pid,pack_id):
    folder=special_folder(pid,pack_id)
    manifest=json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
    for name,digest in manifest["hashes"].items():
        path=folder/name
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()) or digest_file(path)!=digest:
            raise HTTPException(409,"审查包文件缺失或已改变，请重新生成。")
    return manifest


def special_api_inputs(pid,pack_id):
    manifest=special_manifest(pid,pack_id)
    folder=special_folder(pid,pack_id)
    return [dict(code=r["code"],prompt=r["prompt"],files=[folder/n for n in r["files"]],has_thai=True,
                 target_start_ms=r["start_ms"],target_end_ms=r["end_ms"],clip_start_ms=r["clip_start_ms"],
                 start_ms=r["clip_start_ms"],end_ms=r["clip_end_ms"],labels={str(folder/n):n for n in r["files"]},
                 hashes={str(folder/n):manifest["hashes"][n] for n in r["files"]}) for r in manifest["items"]]


@router.post("/gemini/special-review-pack")
def make_special(pid:str,body:SpecialPack):
    from .studio_gemini_v4 import frame_png, encode_video
    project=read_project(pid)
    base=review(project,body.base_id) if body.base_id else newest(project,"merged") or newest(project,"codex")
    if not base or base["role"] not in ("merged","codex"):
        raise HTTPException(409,"先保存 Codex 独译或合稿。")
    if not is_current(project,base):
        raise HTTPException(409,"项目时轴已变化，请导入对应的新稿。")
    source,cues=studio_gemini.media_and_rows(project)
    if not source.get("path") or not Path(source["path"]).is_file():
        raise HTTPException(409,"特别审查需要重新关联同版原片。")
    selected=set(body.segment_ids) if body.segment_ids is not None else {s["segment_id"] for s in cues if s.get("special_review")}
    items=[s for s in cues if s["segment_id"] in selected]
    if not items or len(items)!=len(selected):
        raise invalid("请选择本片现有的特别审查话轮。")
    root=special_root(pid)
    root.mkdir(parents=True,exist_ok=True)
    pack_id="R-"+uid().replace("-","")
    report=comparison(project,base)
    groups={r["sid"]:g for g in report["groups"] for r in g["initial"]}
    links={**base["links"],base["role"]:base["id"]}
    manifest=dict(id=pack_id,snapshot=source_signature(project),links=links,items=[])
    vocal=data_dir()/"projects"/pid/"vocals.flac"
    video=any(s.get("codec_type")=="video" for s in source.get("streams",[]))
    listing=[]
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage=Path(tmp)/"pack"
        stage.mkdir()
        for i,s in enumerate(items,1):
            code=f"R{i:03}"
            part=stage/code
            part.mkdir()
            start=max(0,s["start_ms"]-body.context_ms)
            end=min(source["duration_ms"],s["end_ms"]+body.context_ms)
            raw=part/(code+"_orig.flac")
            studio_gemini.encode_audio(source,start,end,raw)
            studio.encode(["-i",str(raw),"-af","atempo=0.8","-map_metadata","-1"],part/(code+"_08x.wav"))
            if vocal.is_file():
                studio_gemini.encode_audio({"path":str(vocal),"selected_audio_track":0},start,end,part/(code+"_vocals.flac"))
            if video:
                encode_video(source,start,end,part/(code+"_clip.mp4"))
                (part/(code+"_frame.png")).write_bytes(frame_png(source,(s["start_ms"]+s["end_ms"])//2))
            group=groups.get(s["segment_id"]) or next((g for g in report["groups"] if
                 g["start_ms"]<s["end_ms"] and s["start_ms"]<g["end_ms"]),{})
            drafts={k:" / ".join(r.get("zh","") for r in group.get(k,[])) for k in ("initial","gemini","codex","merged")}
            start_text,end_text=clock(s["start_ms"]),clock(s["end_ms"])
            prompt=(f"精查 {code}。负责原片 {start_text} 至 {end_text}；片内零点对应原片 {clock(start)}。"
                    f"目标泰文：{s['source_text']}。审查问题：{s.get('special_review_note','')}。"
                    f"对照稿：{json.dumps(drafts,ensure_ascii=False)}。请从原声复核，输出 UTF-8 TSV，"
                    f"时码均为原片绝对时码。表头：{chr(9).join(HEADERS.values())}。")
            names=[p.relative_to(stage).as_posix() for p in sorted(part.iterdir())]
            manifest["items"].append(dict(code=code,sid=s["segment_id"],start_ms=s["start_ms"],end_ms=s["end_ms"],clip_start_ms=start,
                clip_end_ms=end,files=names,prompt=prompt,question=s.get("special_review_note",""),source=s["source_text"],kind=s.get("kind","dialogue")))
            listing.append([code,start_text,end_text,s.get("speaker",""),s.get("addressee",""),s["source_text"],
                            *drafts.values(),",".join(group.get("flags",[])),s.get("special_review_note","")," | ".join(names)])
        (stage/"特别审查清单.tsv").write_bytes(tsv(listing,["编号","原片起点","原片终点","说话人","受话人","泰文","初翻",
                                    "Gemini精翻","Codex独译","合稿建议","分歧","审查问题","文件"]))
        (stage/"给Gemini的特别审查提示词.txt").write_text("\n\n".join(r["prompt"] for r in manifest["items"]),encoding="utf-8")
        manifest["hashes"]={p.relative_to(stage).as_posix():digest_file(p) for p in stage.rglob("*") if p.is_file()}
        (stage/"manifest.json").write_bytes(json_bytes(manifest))
        manifest_sha=digest_file(stage/"manifest.json")
        stage.rename(root/pack_id)
    with closing(connect()) as conn,conn:
        special_index(conn)
        conn.execute("INSERT INTO studio_special_packs VALUES (?,?,?)",(pid,pack_id,manifest_sha))
    from .project_removal import register_package
    register_package(pid, root/pack_id)
    from .store import mutate_project
    snapshot={**manifest,"items":[{k:v for k,v in r.items() if k!="prompt"} for r in manifest["items"]]}
    def record(p):
        if source_signature(p)!=snapshot["snapshot"]:
            raise HTTPException(409,"生成期间话轮有变化，请按新话轮重建特别审查包。")
        p.setdefault("production_special_requests",[]).append(snapshot)
    mutate_project(pid,"studio","special_review_request",record,undoable=False)
    return {"package_id":pack_id,"count":len(items),"path":str(root/pack_id)}


@router.get("/gemini/special-review-pack/{pack_id}/download")
def download_special(pid:str,pack_id:str):
    manifest=special_manifest(pid,pack_id)
    folder=special_folder(pid,pack_id)
    def write(target):
        with zipfile.ZipFile(target,"w",allowZip64=True) as z:
            for name in ["manifest.json",*manifest["hashes"]]:
                z.write(folder/name,name)
    return studio.temporary_response(write,pack_id+".zip","application/zip")


def canvas(project,width,height):
    if bool(width)!=bool(height) or any(v and not 64<=v<=16384 for v in (width,height)):
        raise invalid("请同时指定 64 至 16384 范围内的画布宽高，或两者都留空。")
    if width and height:
        return width,height
    stream=next((s for s in (project.get("media") or {}).get("streams",[]) if s.get("codec_type")=="video"),{})
    w,h=stream.get("width",1920),stream.get("height",1080)
    ratio=(stream.get("sample_aspect_ratio") or "1:1").split(":")
    if len(ratio)==2 and all(x.isdigit() and int(x)>0 for x in ratio):
        w=round(w*int(ratio[0])/int(ratio[1]))
    rotation=next((s["rotation"] for s in stream.get("side_data_list",[]) if "rotation" in s),
                  (stream.get("tags") or {}).get("rotate",0))
    try:
        if int(float(rotation))%180==90:
            w,h=h,w
    except (ValueError,TypeError):
        pass
    return w,h


def station_header(w,h,box):
    header=TEMPLATE.read_text(encoding="utf-8-sig").rstrip()
    header=re.sub(r"PlayResX: \d+",f"PlayResX: {w}",header)
    header=re.sub(r"PlayResY: \d+",f"PlayResY: {h}",header)
    scale=min(w/1920,h/1080)
    def style(match):
        cells=match[1].split(",")
        for i in (2,12,16,17,19,20,21):
            cells[i]=f"{float(cells[i])*scale:.3f}".rstrip("0").rstrip(".")
        for i in (19,20,21):
            cells[i]=str(round(float(cells[i])))
        if not box and cells[0] in STATION_STYLES:
            cells[15],cells[17]="1","0"
        return "Style: "+",".join(cells)
    return re.sub(r"^Style: (.+)$",style,header,flags=re.MULTILINE)


def ass_clock(ms):
    h,remaining=divmod((ms+5)//10,360000)
    m,remaining=divmod(remaining,6000)
    s,cs=divmod(remaining,100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def ass_ms(text):
    if not re.fullmatch(r"\d+:[0-5]\d:[0-5]\d\.\d\d",text):
        raise invalid("ASS 含无效起止时码。")
    h,m,s,cs=map(int,re.split("[:.]",text))
    return ((h*60+m)*60+s)*1000+cs*10


def events(raw):
    try:
        data=raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise invalid("请在 SE 另存 UTF-8 ASS。") from exc
    dims=[]
    for dim in ("X","Y"):
        m=re.search(r"(?im)^PlayRes"+dim+r"\s*:\s*(\d+)\s*$",data)
        if not m or not int(m[1]):
            raise invalid("ASS 缺少有效的 PlayResX / PlayResY。")
        dims.append(int(m[1]))
    section=None
    fields=[]
    rows=[]
    for line in data.splitlines():
        if line.strip().startswith("["):
            section=line.strip().lower()
        if section!="[events]":
            continue
        if line.lower().startswith("format:"):
            fields=[k.strip().lower() for k in line.split(":",1)[1].split(",")]
        if line.lower().startswith("dialogue:"):
            if not {"start","end","style","text"}<=set(fields) or fields[-1]!="text":
                raise invalid("ASS Events 的 Format 无法辨认。")
            r=dict(zip(fields,line.split(":",1)[1].lstrip().split(",",len(fields)-1)))
            if "text" not in r:
                raise invalid("ASS 事件列数不完整。")
            r.update(start_ms=ass_ms(r["start"]),end_ms=ass_ms(r["end"]))
            rows.append(r)
    if not rows:
        raise invalid("手修 ASS 没有可供核对的对白或特效事件。")
    return dims,rows


OFFICIAL_BOOKMARKS = {"official_pending":"官方泰文待回听", "official_gap":"此段缺官方泰文",
                      "official_disputed":"官方泰文仍有分歧", "official_stale":"官方泰文需重新核对"}


def subtitles_for(project,additional_flags=None,drafts=None):
    rows=[]
    for s in live_segments(project):
        kind=s.get("kind","dialogue")
        who=s.get("speaker") or ""
        style={"note":"TranslatorNote","screen":"OnScreenText"}.get(kind) or (
            who if who in ("Lena","Miu","Lumi") else "Offscreen" if who=="画外音" else "Default" if who else "Unconfirmed")
        notes=[s.get("special_review_note") or ("特别审查" if s.get("special_review") else ""),s.get("review_note","")]
        if s.get("confidence_grade") in ("C","D"):
            notes.append(s["confidence_grade"]+" 级")
        notes.extend(f for f in s.get("risk_flags",[]) if f in {"unclear","speaker_overlap","overlap","homophone_watch","buddhist_era_year","thai_particle_gender_mismatch"})
        notes.extend(OFFICIAL_BOOKMARKS[f] for f in s.get("risk_flags",[]) if f in OFFICIAL_BOOKMARKS)
        notes.extend((additional_flags or {}).get(s["segment_id"],[]))
        zh=s["zh_text"] or (drafts or {}).get(s["segment_id"],{}).get("zh","")
        if zh and not s["zh_text"]:
            notes.append("机器初稿待核")
        if not zh:
            notes.append("缺译 "+clock(s["start_ms"]))
        rows.append({**s,"zh_text":zh,"style":style,"kind":kind,"bookmark":" · ".join(dict.fromkeys(n for n in notes if n))})
    return rows


def generated_ass(rows,w,h,box):
    lines=[station_header(w,h,box)]
    for s in rows:
        if not s["zh_text"].strip():
            continue
        if ass_clock(s["start_ms"])==ass_clock(s["end_ms"]):
            raise invalid("某条字幕短于 ASS 的厘秒精度，请先调整时轴。")
        # Model/user dialogue is plain text. Formatting and vector drawing are
        # accepted only from a separately supplied authored ASS.
        text=s["zh_text"].replace("{","｛").replace("}","｝").replace("\\","＼")
        text=r"\N".join(text.splitlines())
        layer=1 if s["kind"] in ("screen","note") else 0
        who=s.get("speaker","").replace(",","，")
        lines.append(f"Dialogue: {layer},{ass_clock(s['start_ms'])},{ass_clock(s['end_ms'])},{s['style']},{who},0,0,0,,{text}")
    return ("\n".join(lines)+"\n").encode("utf-8-sig")


def rows_from_srt(srt,project_rows):
    projected=[s for s in project_rows if s["kind"] in ("screen","note")]
    dialogue=[s for s in project_rows if s["kind"] in ("dialogue","song")]
    for r in srt:
        candidates=[(min(s["end_ms"],r["end_ms"])-max(s["start_ms"],r["start_ms"]),s) for s in dialogue
                    if s["start_ms"]<r["end_ms"] and r["start_ms"]<s["end_ms"]]
        peak=max((n for n,_ in candidates),default=0)
        options={s["style"] for n,s in candidates if n==peak}
        chosen=next((s for n,s in candidates if n==peak),{}) if len(options)==1 else {}
        projected.append({**r,"zh_text":r["source_text"],"style":chosen.get("style","Unconfirmed"),
                          "speaker":chosen.get("speaker",""),"kind":chosen.get("kind","dialogue")})
    return sorted(projected,key=lambda s:(s["start_ms"],s["end_ms"]))


def manual_marks(raw,target,diagnostics=None,label=""):
    if not raw:
        return {"bookmarks":[],"forced":[]}
    try:
        marks=json.loads(raw.decode("utf-8-sig")) if isinstance(raw,bytes) else raw
        if not isinstance(marks,dict) or not isinstance(marks.get("bookmarks"),list) or not isinstance(marks.get("forced",[]),list):
            raise ValueError()
        ordered=sorted((r["start_ms"],i) for i,r in enumerate(target))
        starts=[ms for ms,_ in ordered]
        result={**marks}
        for key in ("bookmarks","forced"):
            items=marks.get(key,[])
            assigned={}
            taken=set()
            for item in items:
                if not isinstance(item,dict) or not isinstance(item.get("txt",""),str):
                    raise ValueError()
                if "idx" in item and type(item["idx"]) is not int:
                    raise ValueError()
                ms=item.get("ms")
                if ms is not None and (type(ms) not in (int,float) or not -2**53<=ms<=2**53 or not math.isfinite(ms)):
                    raise ValueError()
            # SE 5.3.0 makes three global passes and reserves each chosen line.
            # Resolve exact marks before a nearby mark can take their line.
            for tolerance in (0.5,100):
                for n,item in enumerate(items):
                    ms=item.get("ms")
                    if n in assigned or ms is None:
                        continue
                    window=ordered[bisect_left(starts,ms-tolerance):bisect_right(starts,ms+tolerance)]
                    best=min(((abs(t-ms),i) for t,i in window if i not in taken),default=None)
                    if best is not None:
                        assigned[n]=best[1]
                        taken.add(best[1])
            resolved=[]
            for n,item in enumerate(items):
                original_idx=item.get("idx")
                i=assigned.get(n)
                if i is None and type(original_idx) is int and 0<=original_idx<len(target) and original_idx not in taken:
                    i=original_idx
                    taken.add(i)
                if i is None:
                    if diagnostics is not None:
                        diagnostics.append((label,key,item.get("ms",""),original_idx,"","无可对应字幕行",item.get("txt","")))
                    continue
                ms=target[i]["start_ms"]
                same=ordered[bisect_left(starts,ms):bisect_right(starts,ms)]
                if len(same)>1 and diagnostics is not None:
                    lines=" / ".join(f"第 {idx+1} 行 {target[idx].get('style','')} {target[idx].get('name','')} 至 {clock(target[idx]['end_ms'])}" for _,idx in same)
                    diagnostics.append((label,key,ms,original_idx,i+1,lines,item.get("txt","")))
                value={**item,"idx":i,"ms":ms}
                if key=="bookmarks":
                    value["txt"]=item.get("txt","")
                resolved.append(value)
            result[key]=resolved
        return result
    except (ValueError,AttributeError,KeyError,TypeError,UnicodeError) as exc:
        raise invalid("请选择与本次手修字幕对应的有效 SE 书签。") from exc


def sync_manual(rows,raw,baseline,start_times,is_ass):
    # Modify only explicitly selected, unique, unedited lines from a known
    # same-format baseline. Structural changes and multi-layer effects stay intact.
    if not baseline:
        raise invalid("定向合入需要上次交付的同格式基线文件。")
    def read(data):
        return events(data)[1] if is_ass else parse_subtitles(data,"review.srt")
    previous,current=read(baseline),read(raw)
    text=raw.decode("utf-8-sig")
    lines=text.splitlines(keepends=True)
    if is_ass:
        offsets=[i for i,l in enumerate(lines) if l.lower().startswith("dialogue:")]
    else:
        offsets=[i for i,l in enumerate(lines) if "-->" in l and re.match(r"^\s*\d",l)]
    skipped=[]
    for ms in sorted(start_times,reverse=True):
        cues=[s for s in rows if s["start_ms"]==ms and s["kind"] in ("dialogue","song")]
        if len(cues)!=1:
            skipped.append([clock(ms),"多话轮或无对白"])
            continue
        s=cues[0]
        start=((ms+5)//10)*10 if is_ass else ms
        end=((s["end_ms"]+5)//10)*10 if is_ass else s["end_ms"]
        def options(collection):
            return [(i,r) for i,r in enumerate(collection) if (r["start_ms"],r["end_ms"])==(start,end)
                    and (not is_ass or r["style"]==s["style"])]
        old,active=options(previous),options(current)
        if len(old)!=1 or len(active)!=1 or not s["zh_text"].strip():
            skipped.append([clock(ms),"行或样式无法唯一匹配"])
            continue
        old_r=old[0][1]
        i,active_r=active[0]
        if i>=len(offsets):
            raise invalid("文件的事件顺序无法映射，请在 SE 中核对。")
        line=offsets[i]
        if is_ass:
            value=active_r["text"]
            if old_r["text"]!=value or not re.fullmatch(r"(?:\{[^{}]*\})*[^{}]*",value):
                skipped.append([clock(ms),"当前已有手改文字或逐字排版"])
                continue
            lead=re.match(r"(?:\{[^{}]*\})*",value)[0]
            replacement=s["zh_text"].replace("{","｛").replace("}","｝").replace("\\","＼")
            core=lines[line].rstrip("\r\n")
            if not value or not core.endswith(value):
                skipped.append([clock(ms),"事件文本格式无法无损更新"])
                continue
            lines[line]=core[:-len(value)]+lead+r"\N".join(replacement.splitlines())+lines[line][len(core):]
        else:
            if old_r["source_text"]!=active_r["source_text"]:
                skipped.append([clock(ms),"SRT 已有人工文字"])
                continue
            stop=line+1
            while stop<len(lines) and lines[stop].strip():
                stop+=1
            newline="\r\n" if "\r\n" in lines[line] else "\n"
            terminal=newline if stop<len(lines) or lines[-1].endswith("\n") else ""
            lines[line+1:stop]=[newline.join(s["zh_text"].splitlines())+terminal]
    return "".join(lines).encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"),skipped


def episode_edits(project):
    media=project.get("media") or {}
    if not media.get("path") or not Path(media["path"]).is_file():
        return {}
    folder=studio_gemini.package_root(project["project_id"]).parent.parent/"字幕校对"
    if not folder.is_dir():
        return {}
    result={}
    for ext in ("ass","srt"):
        matches=[p for p in folder.iterdir() if p.is_file() and p.suffix.lower()=="."+ext]
        if len(matches)>1:
            raise HTTPException(409,"本期校对目录有多份 "+ext.upper()+"，请明确选取当前手修稿。")
        if matches:
            path=matches[0]
            marks=path.with_name(path.name+".SE.bookmarks")
            for name,file in [(ext,path),(ext+"_bookmarks",marks)]:
                if not file.is_file():
                    continue
                if file.is_symlink() or file.stat().st_size>MAX_UPLOAD:
                    raise invalid("当前字幕校对文件无法安全读取，请手动选取。")
                result[name]=file.read_bytes()
    return result


def station_kit(p,width,height,black_box,manual_ass=b"",manual_srt=b"",*,ass_bookmarks=b"",srt_bookmarks=b"",
                include_draft_zh=False,baseline_ass=b"",baseline_srt=b"",merge_times="",use_episode_edits=True,layout_id=""):
    if use_episode_edits and not manual_ass and not manual_srt:
        prior=episode_edits(p)
        manual_ass,manual_srt=prior.get("ass",b""),prior.get("srt",b"")
        ass_bookmarks=ass_bookmarks or prior.get("ass_bookmarks",b"")
        srt_bookmarks=srt_bookmarks or prior.get("srt_bookmarks",b"")
    layout=studio_typesetting.layout_record(p,layout_id) if layout_id else None
    uses_layout=bool(layout and not manual_ass)
    if uses_layout:
        manual_ass=studio_typesetting.composed(p,layout,black_box)
        if not width and not height:
            width,height=layout["width"],layout["height"]
    w,h=canvas(p,width,height)
    if manual_ass and not width and not height and not any(s.get("codec_type")=="video" for s in (p.get("media") or {}).get("streams",[])):
        w,h=events(manual_ass)[0]
    flags={}
    latest=newest(p,"merged") or newest(p,"codex")
    if latest and is_current(p,latest):
        for g in comparison(p,latest)["groups"]:
            for item in g["initial"]:
                flags[item["sid"]]=[f for f in g["flags"] if f!="draft_divergence"]
    drafts=studio_drafts.project_drafts(p) if include_draft_zh else {}
    rows=subtitles_for(p,flags,{**drafts.get("legacy_values",{}),**drafts.get("values",{})})
    if layout:
        for r in layout["events"]:
            if r["note"]:
                rows.append({**r,"style":"TranslatorNote" if r["kind"]=="note" else "OnScreenText","zh_text":r["zh"],
                             "bookmark":r["note"],"source_text":r["original"]})
    sync_notes=[]
    if merge_times.strip():
        from .studio_review_diff import TIME
        from .subtitles import time_ms
        fields=merge_times.split()
        if not manual_ass or any(not TIME.fullmatch(t) for t in fields):
            raise invalid("定向合入请提供当前 ASS、上次基线和须改的对白起点 HH:MM:SS.mmm。")
        times={time_ms(t) for t in fields}
        manual_ass,remarks=sync_manual(rows,manual_ass,baseline_ass,times,True)
        sync_notes.extend(("[ASS] "+a,b) for a,b in remarks)
        if manual_srt:
            manual_srt,remarks=sync_manual(rows,manual_srt,baseline_srt,times,False)
            sync_notes.extend(("[SRT] "+a,b) for a,b in remarks)
    if not (manual_ass or manual_srt) and not any(s["zh_text"].strip() for s in rows):
        raise invalid("请选择现有 ASS，或先明确采用本期中文稿。")
    manual_srt_rows=parse_subtitles(manual_srt,"manual.srt") if manual_srt else []
    raw_ass=manual_ass or generated_ass(rows_from_srt(manual_srt_rows,rows) if manual_srt_rows else rows,w,h,black_box)
    dims,ass_rows=events(raw_ass)
    if manual_ass and abs(dims[0]/dims[1]-w/h)>0.015:
        raise invalid("手修 ASS 与目标画幅不同，请为此画幅单独排版并选用对应 ASS。")
    discrepancies=[]
    if manual_srt:
        raw_srt=manual_srt
        srt_rows=manual_srt_rows
    elif manual_ass:
        # Authored files can contain arbitrary layer/style names. Extract only
        # station dialogue styles and never flatten raw effects into SRT.
        srt_rows=[]
        for r in ass_rows:
            if r["style"] not in STATION_STYLES:
                continue
            text=re.sub(r"\{[^}]*\}","",r["text"]).replace(r"\N","\n").replace(r"\n","\n").replace(r"\h"," ")
            if text.strip():
                srt_rows.append({**r,"source_text":text})
        if not srt_rows and any(s["kind"] in ("song","dialogue") for s in rows):
            raise invalid("此 ASS 使用自定义对白样式，请同时选取与之对应的手修 SRT。")
    else:
        srt_rows=[{**s,"source_text":s["zh_text"]} for s in rows if s["kind"] in ("song","dialogue") and s["zh_text"].strip()]
    if not manual_srt:
        raw_srt=("\n\n".join(f"{i}\n{timestamp(r['start_ms'],'srt')} --> {timestamp(r['end_ms'],'srt')}\n{r['source_text']}"
                            for i,r in enumerate(srt_rows,1))+"\n").encode("utf-8-sig")
    if manual_ass or manual_srt:
        for s in rows:
            if s["kind"] not in ("dialogue","song"):
                continue
            matched=[r for r in srt_rows if r["start_ms"]<s["end_ms"] and s["start_ms"]<r["end_ms"]]
            text=" / ".join(r["source_text"] for r in matched)
            ass_matched=[r for r in ass_rows if r["style"] in STATION_STYLES and r["start_ms"]<s["end_ms"] and s["start_ms"]<r["end_ms"]]
            ass_text=" / ".join(re.sub(r"\{[^}]*\}","",r["text"]).replace(r"\N","\n") for r in ass_matched)
            if s["zh_text"]!=text or s["zh_text"]!=ass_text:
                discrepancies.append([clock(s["start_ms"]),clock(s["end_ms"]),s["zh_text"],text,ass_text])
    mark_locations=[]
    def bookmarks(target,ass,prior):
        label="ASS" if ass else "SRT"
        original=manual_marks(prior,target,mark_locations,label)
        entries={item["idx"]:dict(item) for item in original["bookmarks"]}
        for s in rows:
            if not s["bookmark"] or (not ass and s["kind"] in ("screen","note")):
                continue
            matches=[(abs(t["start_ms"]-s["start_ms"]),i,t) for i,t in enumerate(target)
                     if t["start_ms"]<s["end_ms"] and s["start_ms"]<t["end_ms"]]
            if ass:
                style_matches=[item for item in matches if item[2]["style"]==s["style"]]
                matches=style_matches or matches
            near=False
            if not matches and target:
                matches=[(abs(t["start_ms"]-s["start_ms"]),i,t) for i,t in enumerate(target)]
                near=True
            if matches:
                _,idx,r=min(matches)
                entry=entries.setdefault(idx,dict(ms=r["start_ms"],idx=idx,txt=""))
                note=(("原片 "+clock(s["start_ms"])+" ") if near else "")+s["bookmark"]
                if note not in entry["txt"]:
                    entry["txt"]=(entry["txt"]+" · "+note).strip(" ·")
        combined={**original,"bookmarks":list(entries.values())}
        # Newly generated marks can also address one of several simultaneous
        # ASS layers. Report both its intended idx and SE's resolved line.
        manual_marks(combined,target,mark_locations,label)
        # SE writes compact UTF-8. Keep its exact bytes only if every original
        # index, timestamp and note still equals the validated final mapping.
        if isinstance(prior,bytes) and prior and combined == json.loads(prior.decode("utf-8-sig")):
            return prior
        return json_bytes(combined).decode().encode("utf-8-sig")
    stem=re.sub(r'[<>:"/\\|?*\x00-\x1f]',"_",p["name"]).strip(". ")[:100] or "中文字幕"
    stem+=".zh-Hans"
    files={stem+".ass":raw_ass,stem+".srt":raw_srt,stem+".ass.SE.bookmarks":bookmarks(ass_rows,True,ass_bookmarks),
           stem+".srt.SE.bookmarks":bookmarks(srt_rows,False,srt_bookmarks)}
    manifest=dict(project_id=p["project_id"],revision=p["document_revision"],canvas=[w,h],ass_playres=dims,
                  manual_ass=bool(manual_ass) and not uses_layout,manual_srt=bool(manual_srt),initial_model=drafts.get("model",""),
                  requested_layout=layout_id,used_layout=layout_id if uses_layout else "",
                  sha256={k:hashlib.sha256(v).hexdigest() for k,v in files.items()})
    files["manifest.json"]=json_bytes(manifest)
    if mark_locations:
        files["工作稿/SE书签定位.tsv"]=tsv(dict.fromkeys(mark_locations),["格式","标记数组","起点毫秒","原idx（从0）","SE定位行（从1）","同起点候选行及样式／情况","书签文字"])
    files["B站投稿选项.md"]=(f"# {p['name']} · B 站投稿选项\n\n"
        f"- 标题建议：{p['name']}｜中文字幕\n- 简介：字幕为大模型翻译，欢迎随时纠错。\n"
        "- 来源与声明：补入原作者和可核实的原片链接。第三方素材加字幕时建议选转载。\n"
        "- 分区：按节目主题选择。标签可使用已核实的人物、节目名及「中文字幕」。\n"
        "- AI 标识按实际使用填写。默认普通发布，合集和活动按本期实际情况确认。\n")
    unresolved=[(clock(s["start_ms"]),clock(s["end_ms"]),s["source_text"],s["bookmark"]) for s in rows if s["bookmark"]]
    if unresolved:
        files["工作稿/待核书签原片时码.tsv"]=tsv(unresolved,["原片起点","原片终点","泰文","待核"])
    if sync_notes:
        files["工作稿/定向合入待处理.tsv"]=tsv(sync_notes,["原片起点","原因"])
    if discrepancies:
        files["工作稿/手修稿与项目差异.tsv"]=tsv(discrepancies,["起点","终点","Studio 当前中文","本次 SRT","本次 ASS"])
    return packed(files)


@router.get("/export-station-kit")
def get_kit(pid:str,width:int=0,height:int=0,black_box:bool=True,include_draft_zh:bool=False,use_episode_edits:bool=True,layout_id:str=""):
    return attachment(station_kit(read_project(pid),width,height,black_box,include_draft_zh=include_draft_zh,
                                  use_episode_edits=use_episode_edits,layout_id=layout_id),"SE-校对套件.zip","application/zip")


@router.post("/export-station-kit")
async def post_kit(pid:str,width:int=Form(0),height:int=Form(0),black_box:bool=Form(True),
                   include_draft_zh:bool=Form(False),use_episode_edits:bool=Form(True),merge_times:str=Form(""),layout_id:str=Form(""),manual_ass:UploadFile|None=File(None),
                   manual_srt:UploadFile|None=File(None),ass_bookmarks:UploadFile|None=File(None),
                   srt_bookmarks:UploadFile|None=File(None),baseline_ass:UploadFile|None=File(None),baseline_srt:UploadFile|None=File(None)):
    files=[await f.read(MAX_UPLOAD+1) if f else b"" for f in (manual_ass,manual_srt,ass_bookmarks,srt_bookmarks,baseline_ass,baseline_srt)]
    if any(len(f)>MAX_UPLOAD for f in files):
        raise invalid("单份字幕文件需在 20 MiB 以内。")
    return attachment(station_kit(read_project(pid),width,height,black_box,*files[:2],ass_bookmarks=files[2],
                      srt_bookmarks=files[3],baseline_ass=files[4],baseline_srt=files[5],merge_times=merge_times,
                      include_draft_zh=include_draft_zh,use_episode_edits=use_episode_edits,layout_id=layout_id),"SE-校对套件.zip","application/zip")


router.include_router(studio_typesetting.router)
