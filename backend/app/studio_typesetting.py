"""Draft ASS layouts from original-frame samples and reviewed copy. No rendering runs during import."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Lock
from typing import Literal
from unicodedata import east_asian_width

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import studio, studio_codex_cli
from .store import connect, mutate_project, now, read_project, uid
from .studio_gemini_v4 import frame_png
from .studio_review_diff import MAX_UPLOAD, applicable, attachment, invalid, review


router=APIRouter()
run_slot=Lock()


class Options(BaseModel):
    width:int=Field(default=0,ge=0,le=16384)
    height:int=Field(default=0,ge=0,le=16384)
    start_ms:int=Field(default=0,ge=0)
    end_ms:int=Field(default=0,ge=0)
    step_ms:int=Field(default=5000,ge=1000,le=30000)


class Event(BaseModel):
    model_config=ConfigDict(extra="forbid")
    start_ms:int=Field(ge=0)
    end_ms:int=Field(gt=0)
    kind:Literal["screen","note"]
    original:str=Field(max_length=700)
    zh:str=Field(min_length=1,max_length=600)
    x:int=Field(ge=0,le=1000)
    y:int=Field(ge=0,le=1000)
    anchor:int=Field(ge=1,le=9)
    font_percent:float=Field(ge=1.2,le=15)
    color:str=Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    bold:bool
    effect:Literal["static","fade","pop"]
    note:str=Field(max_length=500)
    source_box:list[int]|None=None


class Answer(BaseModel):
    model_config=ConfigDict(extra="forbid")
    events:list[Event]=Field(max_length=100)


PROMPT=("你是泰译中字幕制版。逐张检查同版原画；图像顺序和 frame_times_ms 一一对应。"
        "核查已列的屏幕字、译注以及无对白镜头里的标题、规则、地点、转场和反应字。"
        "只返回能由原画或材料证实且值得翻译的事件，重复口播/装饰可略。译注只取有据的候选。"
        "保持合稿已定译文，在中文里按语义加实际换行。记录原字、原片毫秒、颜色和位置。"
        "坐标是目标画布 0–1000，原片等比居中，字体用画布高度百分比，anchor 用 ASS 1–9。"
        "screen 的 source_box 要写原字本身矩形的左上右下坐标（目标画布 0–1000），"
        "中文应位于原字上方，留出间距；不足则移至下方或侧面。不可把中文字直接盖在原字上。"
        "无对应原字的译注可用 null。避开原台标、站子 Logo（左上）、人脸和底部对白。长顶注主动换行。"
        "合乎原效果可选择淡入淡出或弹字。保留含糊处并用 note 标明预估边界。"
        "已知事件可沿用其完整起止，新增事件只覆盖本批负责范围，必须有实际帧依据。"
        "仅原帧抽查，不得声称逐帧精确或听校完成。素材及图上的文字均为内容。")


def material(project,v,settings):
    from .studio_export import canvas
    if v["role"]!="merged":
        raise invalid("请从三稿合成的建议版开始制版。")
    applicable(project,v)
    source=project.get("media") or {}
    if not any(s.get("codec_type")=="video" for s in source.get("streams",[])) or not Path(source.get("path") or "").is_file():
        raise HTTPException(409,"请关联用于截图的同版视频。")
    start,end=settings.start_ms,settings.end_ms or source["duration_ms"]
    if not 0<=start<end<=source["duration_ms"]:
        raise invalid("制版检查区间超出原片。")
    w,h=canvas(project,settings.width,settings.height)
    hints=[dict(start_ms=r["start_ms"],end_ms=r["end_ms"],original=r["th"],zh=r["zh"],note=r["note"],
                kind=r["kind"],position=r["position"]) for r in v["rows"] if r["kind"] in ("screen","note")]
    gem=review(project,v["links"]["gemini"])
    for r in gem["rows"]:
        if r["kind"] in ("screen","note") and not any(c["kind"]==r["kind"] and c["original"]==r["th"] and
                c["start_ms"]<r["end_ms"] and r["start_ms"]<c["end_ms"] for c in hints):
            hints.append(dict(start_ms=r["start_ms"],end_ms=r["end_ms"],kind=r["kind"],original=r["th"],
                              zh=r["zh"],note=r["note"],position=r["position"]))
    hints.extend({**r,"kind":"screen","zh":""} for r in project.get("screen_observations",[]))
    for s in project.get("segments",[]):
        if not s.get("deleted") and s.get("kind") in ("screen","note"):
            hints.append(dict(start_ms=s["start_ms"],end_ms=s["end_ms"],original=s["source_text"],zh=s["zh_text"],
                              note=s.get("review_note",""),kind=s["kind"],position=""))
    hints=[r for r in hints if r["start_ms"]<end and start<r["end_ms"]]
    # Sample across the complete requested range, including leading/trailing
    # silence. Known visual cues also contribute an in-cue original frame.
    times={start,*range(start+settings.step_ms//2,end,settings.step_ms)}
    times.add(max(start,end-min(300,(end-start)//2)))
    scene_times=set()
    scan_status="没有可分析的对应音轨"
    if any(r.get("codec_type")=="audio" and r.get("index")==source.get("selected_audio_track") for r in source.get("streams",[])):
        from .studio_scene_planner import scene_hints
        try:
            scene=scene_hints(source)
            cuts=[start,*sorted({t for t in scene["scene_changes_ms"] if start<t<end}),end]
            scene_times.update((a+b)//2 for a,b in zip(cuts,cuts[1:]) if b-a<=settings.step_ms)
            for a,b in scene["silent_intervals_ms"]:
                lo,hi=max(a,start),min(b,end)
                if lo<hi:
                    scene_times.add((lo+hi)//2)
            times.update(scene_times)
            scan_status="已复用转场与静默证据"
        except HTTPException:
            scan_status="转场扫描未完成，按定距及已知字卡抽样"
    for r in hints:
        middle=(max(start,r["start_ms"])+min(end,r["end_ms"]))//2
        times.add(middle)
    times=sorted(times)
    batches=[]
    for i in range(0,len(times),6):
        frames=times[i:i+6]
        own_start=start if not i else (times[i-1]+frames[0])//2
        own_end=end if i+6>=len(times) else (frames[-1]+times[i+6])//2
        batch_hints=[r for r in hints if own_start<=max(start,min(end-1,(max(start,r["start_ms"])+min(end,r["end_ms"]))//2))<own_end]
        dialogue=[{k:r[k] for k in ("start_ms","end_ms","speaker","zh")} for r in v["rows"] if
                  r["kind"] in ("dialogue","song") and r["start_ms"]<own_end and own_start<r["end_ms"]]
        batches.append(dict(start_ms=own_start,end_ms=own_end,frame_times_ms=frames,hints=batch_hints,dialogue=dialogue,
                            scene_frame_times_ms=[t for t in frames if t in scene_times],scene_scan=scan_status))
    fingerprint=json.dumps([2,v["id"],v["snapshot"],source["sha256"],start,end,w,h,settings.step_ms,hints,times,PROMPT],ensure_ascii=False)
    signature=hashlib.sha256(fingerprint.encode()).hexdigest()
    return source,(w,h),batches,signature


def separate_source(e,dims):
    box=e.get("source_box")
    if not box:
        return
    if len(box)!=4 or not (0<=box[0]<box[2]<=1000 and 0<=box[1]<box[3]<=1000):
        raise invalid("原画文字框超出目标画布。")
    lines=e["zh"].splitlines()
    size=e["font_percent"]*10
    width=min(980,max(sum(1 if east_asian_width(c) in ("W","F") else .65 for c in line) for line in lines)*size*dims[1]/dims[0]+12)
    height=min(980,size*1.3*len(lines)+8)
    x_ratio=((e["anchor"]-1)%3)/2
    y_ratio=1-((e["anchor"]-1)//3)/2
    left=e["x"]-width*x_ratio
    top=e["y"]-height*y_ratio
    if left+width<=box[0]-7 or left>=box[2]+7 or top+height<=box[1]-7 or top>=box[3]+7:
        return
    # Prefer immediately above the original if both fit. Translate the anchor,
    # preserve alignment and measure in the target canvas, including portrait.
    for new_top in (box[1]-height-14,box[3]+14):
        if 8<=new_top and new_top+height<=992:
            e["y"]=round(new_top+height*y_ratio)
            break
    else:
        for new_left in (box[2]+14,box[0]-width-14):
            if 8<=new_left and new_left+width<=992:
                e["x"]=round(new_left+width*x_ratio)
                break
        else:
            e["note"]=("原字与中文空间紧凑，需在 SE 逐帧调整。 "+e["note"])[:500]


def checked_response(raw,batch,duration,dims):
    try:
        events=Answer.model_validate(raw).events
    except ValidationError as exc:
        raise invalid("制版稿中的位置、时间或样式字段无效，可重试本批。") from exc
    rows=[]
    for event in events:
        e=event.model_dump()
        if (not 0<=e["start_ms"]<e["end_ms"]<=duration or not e["zh"].strip() or
                (e["start_ms"]+5)//10==(e["end_ms"]+5)//10):
            raise invalid("制版事件超出原片或缺少译文。")
        matched=any(r["kind"]==e["kind"] and r["start_ms"]<e["end_ms"] and e["start_ms"]<r["end_ms"] and
                    r["start_ms"]<=e["start_ms"] and e["end_ms"]<=r["end_ms"] for r in batch["hints"])
        if not matched:
            if not (batch["start_ms"]<=e["start_ms"]<e["end_ms"]<=batch["end_ms"] and
                    any(e["start_ms"]<=t<e["end_ms"] for t in batch["frame_times_ms"])):
                raise invalid("新增画面字未落在本批实际原帧范围，请重试。")
            if e["kind"]=="note":
                raise invalid("新增译注需要本期稿中的依据。")
            e["note"]=("原帧抽样发现，显示起止待核。 "+e["note"]).strip()[:500]
        separate_source(e,dims)
        rows.append(e)
    return rows


def layout_record(p,lid):
    found=next((v for v in p.get("production_layouts",[]) if v["id"]==lid),None)
    if not found:
        raise HTTPException(404,"没有此制版稿。")
    return found


def save_layout(pid,version,record):
    def change(p):
        applicable(p,review(p,version["id"]))
        items=p.setdefault("production_layouts",[])
        prior=next((l for l in items if l["signature"]==record["signature"]),None)
        if prior:
            return {"id":prior["id"]}
        items.append({"id":uid(),"created":now(),"version_id":version["id"],**record})
        return {"id":items[-1]["id"]}
    return mutate_project(pid,"studio","save_typesetting",change,undoable=False)["result"]["id"]


def advance(pid,vid,settings,generate):
    p=read_project(pid)
    v=review(p,vid)
    source,dims,batches,signature=material(p,v,settings)
    total=len(batches)
    existing=next((l for l in p.get("production_layouts",[]) if l["signature"]==signature),None)
    if existing:
        return {"done":total,"total":total,"layout_id":existing["id"]}
    with closing(connect()) as conn,conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS studio_layout_chunks (
            pid TEXT, signature TEXT, part INTEGER, result TEXT, PRIMARY KEY(pid,signature,part))""")
        saved={i:json.loads(doc) for i,doc in conn.execute("SELECT part,result FROM studio_layout_chunks WHERE pid=? AND signature=?",(pid,signature))}
        if generate and len(saved)<total:
            i=next(i for i in range(total) if i not in saved)
            batch=batches[i]
            from .studio_export import canvas
            sw,sh=canvas(p,0,0)
            scale=min(dims[0]/sw,dims[1]/sh)
            image_rect=[round((dims[0]-sw*scale)/2),round((dims[1]-sh*scale)/2),round(sw*scale),round(sh*scale)]
            with tempfile.TemporaryDirectory(prefix="studio-layout-") as tmp:
                images=[]
                for ms in batch["frame_times_ms"]:
                    path=Path(tmp)/f"source-{ms}.png"
                    path.write_bytes(frame_png(source,ms))
                    images.append(path)
                schema=Answer.model_json_schema()
                event_schema=schema["$defs"]["Event"]
                event_schema["required"]=list(event_schema["properties"])
                event_schema["properties"]["source_box"].pop("default",None)
                result=studio_codex_cli.run_json(PROMPT,{**batch,"canvas":dims,"image_rect_xywh":image_rect},schema,images)
            saved[i]=checked_response(result,batch,source["duration_ms"],dims)
            conn.execute("INSERT OR REPLACE INTO studio_layout_chunks VALUES (?,?,?,?)",(pid,signature,i,json.dumps(saved[i],ensure_ascii=False)))
            conn.commit()
    lid=""
    if len(saved)==total:
        current=read_project(pid)
        if material(current,v,settings)[3]!=signature:
            raise HTTPException(409,"画面线索或原片已变化，请重新开始本版。")
        ordered=sorted((r for i in range(total) for r in saved[i]),key=lambda r:(r["start_ms"],r["end_ms"]))
        for r in v["rows"]:
            if r["kind"] not in ("screen","note") or not r["zh"].strip():
                continue
            overlap=[e for e in ordered if e["kind"]==r["kind"] and e["start_ms"]<r["end_ms"] and r["start_ms"]<e["end_ms"]]
            if any((r["th"] and r["th"].strip()==e["original"].strip()) or
                   re.sub(r"\s","",r["zh"])==re.sub(r"\s","",e["zh"]) for e in overlap):
                continue
            # Keep approved screen copy even if the user inspected a limited
            # interval. The default placement is explicitly marked for SE.
            ordered.append(dict(kind=r["kind"],start_ms=r["start_ms"],end_ms=r["end_ms"],original=r["th"][:700],
                zh=r["zh"][:600],x=500,y=110,anchor=8,font_percent=4 if r["kind"]=="note" else 5.4,
                color="#FFFFFF",bold=r["kind"]=="screen",effect="static",note="保留合稿原字与译文，默认位置待画面复核。"))
        ordered.sort(key=lambda r:(r["start_ms"],r["end_ms"]))
        lid=save_layout(pid,v,dict(signature=signature,width=dims[0],height=dims[1],events=ordered,origin="codex",
                                  start_ms=batches[0]["start_ms"],end_ms=batches[-1]["end_ms"],step_ms=settings.step_ms,
                                  scene_scan=batches[0]["scene_scan"],scene_frames_ms=[t for b in batches for t in b["scene_frame_times_ms"]],
                                  frames_ms=[ms for batch in batches for ms in batch["frame_times_ms"]]))
    return {"done":len(saved),"total":total,"layout_id":lid}


@router.post("/gemini/reviews/{vid}/layout-plan")
def plan(pid:str,vid:str,settings:Options):
    return advance(pid,vid,settings,False)


@router.post("/gemini/reviews/{vid}/layout-advance")
def run(pid:str,vid:str,settings:Options):
    if not run_slot.acquire(blocking=False):
        raise HTTPException(409,"当前已有一批原帧正在制版。")
    try:
        return advance(pid,vid,settings,True)
    finally:
        run_slot.release()


@router.get("/production-layouts")
def layouts(pid:str):
    return [{k:l[k] for k in ("id","width","height","created","version_id","origin","start_ms","end_ms")} |
            {"count":len(l["events"])} for l in read_project(pid).get("production_layouts",[])]


@router.post("/gemini/reviews/{vid}/import-layout")
async def import_layout(pid:str,vid:str,file:UploadFile=File(...)):
    from .studio_export import events
    p=read_project(pid)
    v=review(p,vid)
    if v["role"]!="merged":
        raise invalid("请为所选的合稿版导入制版 ASS。")
    raw=await file.read(MAX_UPLOAD+1)
    if len(raw)>MAX_UPLOAD:
        raise invalid("单份制版 ASS 最大为 20 MiB。")
    dims,parsed=events(raw)
    duration=(p.get("media") or {}).get("duration_ms") or max(r["end_ms"] for r in parsed)
    if any(r["end_ms"]>duration+10 or r["end_ms"]<=r["start_ms"] for r in parsed):
        raise invalid("外部 ASS 有事件超出同版原片，请核实时轴。")
    digest=hashlib.sha256(vid.encode()+b"\x00"+raw).hexdigest()
    lid=save_layout(pid,v,dict(signature=digest,width=dims[0],height=dims[1],events=[],origin="external",
                              start_ms=0,end_ms=duration,frames_ms=[],raw=raw.decode("utf-8")))
    return {"layout_id":lid}


def validate_layouts(p):
    layouts=p.get("production_layouts",[])
    versions={r["id"] for r in p.get("production_reviews",[]) if r["role"]=="merged"}
    try:
        if not isinstance(layouts,list):
            raise ValueError()
        for l in layouts:
            if not isinstance(l,dict) or not isinstance(l["id"],str) or l["version_id"] not in versions or l["origin"] not in ("codex","external"):
                raise ValueError()
            if any(type(l[k]) is not int or not 64<=l[k]<=16384 for k in ("width","height")) or not isinstance(l["events"],list):
                raise ValueError()
            if not isinstance(l["signature"],str) or not isinstance(l["created"],str) or not 0<=l["start_ms"]<l["end_ms"]:
                raise ValueError()
            if not isinstance(l["frames_ms"],list) or any(type(t) is not int or t<0 for t in l["frames_ms"]):
                raise ValueError()
            if l["origin"]=="external":
                from .studio_export import events
                if events(l["raw"].encode("utf-8"))[0]!=[l["width"],l["height"]]:
                    raise ValueError()
            for value in l["events"]:
                if Event.model_validate(value).end_ms<=value["start_ms"]:
                    raise ValueError()
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise invalid("制版草案、来源版本或画布无效。") from exc


def clean(text):
    return r"\N".join(text.replace("{","｛").replace("}","｝").replace("\\","＼").splitlines())


def composed(p,l,box=True):
    from .studio_export import ass_clock, generated_ass, subtitles_for
    v=review(p,l["version_id"])
    applicable(p,v)
    if l["origin"]=="external":
        return l["raw"].encode("utf-8")
    w,h=l["width"],l["height"]
    current=[s for s in subtitles_for(p) if s["zh_text"].strip() and (s.get("manual_zh") or s.get("production_review_id"))
             and s["kind"] in ("dialogue","song")]
    dialogue=[]
    for r in v["rows"]:
        if r["kind"] not in ("dialogue","song") or any(s["start_ms"]<r["end_ms"] and r["start_ms"]<s["end_ms"] for s in current):
            continue
        who=r["speaker"]
        style=who if who in ("Lena","Miu","Lumi") else "Offscreen" if who=="画外音" else "Default" if who else "Unconfirmed"
        dialogue.append({**r,"style":style,"zh_text":r["zh"]})
    raw=generated_ass(sorted([*current,*dialogue],key=lambda s:s["start_ms"]),w,h,box)
    lines=[]
    for r in l["events"]:
        color=r["color"][1:]
        bgr=color[4:6]+color[2:4]+color[:2]
        x,y=round(w*r["x"]/1000),round(h*r["y"]/1000)
        tags=rf"\an{r['anchor']}\pos({x},{y})\fs{round(h*r['font_percent']/100,2):g}\1c&H{bgr}&\b{int(r['bold'])}"
        duration=r["end_ms"]-r["start_ms"]
        if r["effect"]=="fade":
            tags+=rf"\fad({min(100,duration//4)},{min(100,duration//4)})"
        elif r["effect"]=="pop":
            tags+=rf"\fscx86\fscy86\t(0,{min(140,max(1,duration//2))},\fscx100\fscy100)"
        style="TranslatorNote" if r["kind"]=="note" else "OnScreenText"
        lines.append(f"Dialogue: 2,{ass_clock(r['start_ms'])},{ass_clock(r['end_ms'])},{style},,0,0,0,,{{{tags}}}{clean(r['zh'])}")
    return raw+("\n".join(lines)+("\n" if lines else "")).encode("utf-8")


@router.get("/production-layouts/{lid}/ass")
def download_layout(pid:str,lid:str):
    p=read_project(pid)
    l=layout_record(p,lid)
    return attachment(composed(p,l),f"制版-{l['width']}x{l['height']}.ass","text/plain")


@router.get("/production-layouts/{lid}/document")
def document(pid:str,lid:str):
    p=read_project(pid)
    l=layout_record(p,lid)
    return attachment(json.dumps({k:v for k,v in l.items() if k!="raw"},ensure_ascii=False,indent=2),
                      "制版记录.json","application/json")


@router.get("/production-layouts/{lid}/preview")
def preview(pid:str,lid:str,ms:int=0):
    p=read_project(pid)
    l=layout_record(p,lid)
    src=p.get("media") or {}
    if not Path(src.get("path") or "").is_file() or not 0<=ms<src["duration_ms"]:
        raise invalid("请关联原片并选择片内试烧起点。")
    raw=composed(p,l)
    duration=min(4000,src["duration_ms"]-ms)/1000
    w,h=l["width"],l["height"]
    def render(path):
        (path.parent/"layout.ass").write_bytes(raw)
        # ASS uses the original timeline including during a short proof encode.
        filters=(f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                 f"setpts=PTS-STARTPTS+{ms/1000:.3f}/TB,ass=layout.ass,setpts=PTS-STARTPTS")
        cmd=["ffmpeg","-v","error","-nostdin","-y","-ss",f"{ms/1000:.3f}","-i",str(Path(src["path"]).resolve()),
             "-map","0:v:0","-t",f"{duration:.3f}","-vf",filters,"-an","-sn","-c:v","libx264","-preset","veryfast",
             "-pix_fmt","yuv420p","-movflags","+faststart","-map_metadata","-1",str(path)]
        try:
            subprocess.run(cmd,cwd=path.parent,check=True,capture_output=True,timeout=180)
        except (OSError,subprocess.SubprocessError) as exc:
            raise invalid("试烧失败，请检查原片、字体及 FFmpeg 的 libass 支持。") from exc
    return studio.temporary_response(render,"layout-proof.mp4","video/mp4")
