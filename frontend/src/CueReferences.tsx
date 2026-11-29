import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { Project, Segment } from './types';
import { api, parseTime, timecode } from './ui';
import './cue-references.css';

type Status = 'verified'|'corrected'|'disputed';
type Evidence = {start_ms:number;end_ms:number;source_text:string};
type Audit = {status:Status;note:string;created_at:string};
type Reference = {track_id:string;filename:string;language:string;source_type:string;source_note:string;
  official_thai:boolean;same_media:boolean;rows:Evidence[];nearby:Evidence[];hints:string[];
  decision:Audit|null;stale:boolean;signature:string};
type Report = {revision:number;audio_available:boolean;working_thai:boolean;tracks:Reference[]};
type Missing = Evidence & {track_id:string;filename:string;index:number};
type Props = {project:Project;cue:Segment;save:()=>Promise<boolean>;onProject:(p:Project)=>void;onSeek?:(ms:number)=>void};

const sources:Record<string,string>={official:'官方发布',platform_regular:'平台普通字幕 · 出处待核',platform_auto:'平台自动识别',
  auto_translation:'自动翻译',external_asr:'外部识别',local_asr:'本地识别',human_import:'人工导入',unknown:'来源待核'};
const languages:Record<string,string>={th:'泰文',tha:'泰文',en:'英文',eng:'英文',zh:'中文',zho:'中文',unknown:'语言待核'};
const decisions:Record<Status,string>={verified:'已听原声确认',corrected:'已按原声修正',disputed:'存疑待查'};

function Reading({row,onSeek}:{row:Evidence;onSeek?:Props['onSeek']}) {
  return <div className="reference-reading">
    {onSeek?<button type="button" className="text-button" title="跳到原片起点" onClick={()=>onSeek(row.start_ms)}>
      {timecode(row.start_ms)} → {timecode(row.end_ms)}</button>:<small>{timecode(row.start_ms)} → {timecode(row.end_ms)}</small>}
    <p>{row.source_text}</p>
  </div>;
}

function ReviewForm({track,cue,busy,submit}:{track:Reference;cue:Segment;busy:boolean;
  submit:(tid:string,body:Record<string,unknown>)=>Promise<void>}) {
  const previous = track.stale ? undefined : track.decision?.status;
  const [status,setStatus]=useState<Status>(previous || (track.rows.length ? 'verified' : 'disputed'));
  function handle(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    const body:Record<string,unknown>={status,note:form.get('note')||'',base_revision:cue.revision,signature:track.signature};
    if(status==='corrected')body.corrected_thai=form.get('thai');
    void submit(track.track_id,body);
  }
  return <form onSubmit={handle} className="official-reference-form">
    <label>本句原声核对<select value={status} onChange={e=>setStatus(e.target.value as Status)}>
      {!!track.rows.length&&<option value="verified">听原声后确认当前泰文</option>}
      <option value="corrected">按原声修正或补漏</option><option value="disputed">存疑待查</option>
    </select></label>
    {status==='corrected'&&<label>原声支持的泰文<textarea name="thai" defaultValue={cue.source_text} required maxLength={16000}/></label>}
    <label>{status==='verified'?'听校备注（可选）':'修正依据或待查问题'}<textarea name="note" defaultValue={track.decision?.note||''}
      required={status!=='verified'} maxLength={1000}/></label>
    <button type="submit" disabled={busy}>保存本句听校结论</button>
  </form>;
}

function MissingTurns({project,save,onProject,onSeek,audio,onUndo}:Omit<Props,'cue'> & {
  audio:boolean;onUndo:(id:string)=>void
}){
  const base='/studio/projects/'+project.project_id+'/reference-audit/unmatched';
  const [opened,setOpened]=useState(false),[page,setPage]=useState(0);
  const [data,setData]=useState<{rows:Missing[];revision:number;total:number}|null>(null);
  const [editing,setEditing]=useState<Missing|null>(null);
  const [error,setError]=useState(''),[busy,setBusy]=useState(false);
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  useEffect(()=>{
    let live=true;
    if(opened)void api<{rows:Missing[];revision:number;total:number}>(base+'?offset='+page*25)
      .then(r=>{if(live){if(!r.rows.length&&page)setPage(0);else setData(r);}})
      .catch(e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[base,opened,page,project.document_revision]);
  async function add(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(!editing||!data||busy)return;
    const form=new FormData(e.currentTarget);
    const start=parseTime(String(form.get('start'))),end=parseTime(String(form.get('end')));
    if(start===null||end===null||end<=start){setError('请核对原片起止时码。');return;}
    setBusy(true);setError('');
    try{
      if(!await save()||!mounted.current)return;
      const reply=await api<{project:Project;result:{transaction_id:string}}>(base+'/'+encodeURIComponent(editing.track_id),{
        method:'POST',body:JSON.stringify({base_revision:data.revision,index:editing.index,start_ms:start,end_ms:end,
          thai:form.get('thai'),note:form.get('note')})});
      if(mounted.current){setEditing(null);onUndo(reply.result.transaction_id);onProject(reply.project);}
    }catch(e){if(mounted.current)setError((e as Error).message);}finally{if(mounted.current)setBusy(false);}
  }
  return <details onToggle={e=>setOpened(e.currentTarget.open)}>
    <summary>整片官方字幕中未对应的话轮</summary>
    {data&&<><p>共 {data.total} 条与工作话轮没有相交时段。请回原声区分漏话、字幕偏时和画面字。</p>
      {data.rows.map(r=><div key={r.track_id+':'+r.index}><small>{r.filename}</small><Reading row={r} onSeek={onSeek}/>
        {audio&&<button type="button" onClick={()=>{setEditing(r);setError('');}}>听校后补录</button>}
        {editing?.track_id===r.track_id&&editing.index===r.index&&editing.start_ms===r.start_ms&&
          editing.end_ms===r.end_ms&&editing.source_text===r.source_text&&<form onSubmit={add} className="official-reference-form">
          <label>原声起点<input name="start" defaultValue={timecode(r.start_ms)} required/></label>
          <label>原声终点<input name="end" defaultValue={timecode(r.end_ms)} required/></label>
          <label>听到的泰文<textarea name="thai" required maxLength={16000}/></label>
          <label>补录依据<textarea name="note" required maxLength={1000}/></label>
          <button type="submit" disabled={busy}>保存核实的话轮</button>
        </form>}
      </div>)}
      {page>0&&<button type="button" onClick={()=>setPage(page-1)}>上一页</button>}
      {(page+1)*25<data.total&&<button type="button" onClick={()=>setPage(page+1)}>下一页</button>}
    </>}{error&&<p role="alert">{error}</p>}
  </details>;
}

export function CueReferences({project,cue,save,onProject,onSeek}:Props) {
  const [report,setReport]=useState<Report|null>(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [undoId,setUndoId]=useState('');
  const mounted=useRef(false);
  const hasTracks=!!project.reference_tracks?.length;
  const base='/studio/projects/'+encodeURIComponent(project.project_id)+'/segments/'+encodeURIComponent(cue.segment_id)+'/reference-audit';
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  useEffect(()=>{
    let live=true;
    setError('');
    if(hasTracks)void api<Report>(base).then(r=>{if(live)setReport(r);}).catch(e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[base,hasTracks,project.document_revision]);

  async function mutate(tid:string,body:Record<string,unknown>,undo=false){
    if(busy)return;
    setBusy(true);setError('');
    try {
      if(!await save()||!mounted.current)return;
      const path=undo?'/projects/'+project.project_id+'/undo':base+'/'+encodeURIComponent(tid);
      const result=await api<{project:Project;result:{transaction_id:string}}>(path,{
        method:undo?'POST':'PUT',body:JSON.stringify(body)});
      if(mounted.current){setUndoId(undo?'':result.result.transaction_id);onProject(result.project);}
    }catch(e){if(mounted.current)setError((e as Error).message);}
    finally{if(mounted.current)setBusy(false);}
  }
  if(!hasTracks)return null;
  return <section className="same-audio cue-references" aria-label="字幕参考与原声核对">
    {report?.tracks.map((track,i)=>{
      const lang=track.language.toLowerCase().split(/[-_]/)[0];
      return <details key={track.track_id||i} open={track.official_thai||undefined}>
        <summary>{languages[lang]||track.language} · {sources[track.source_type]||'来源待核'} · {track.filename}
          {track.official_thai&&<> · {track.stale?'须重新听校':track.decision?decisions[track.decision.status]:'待听原声'}</>}
        </summary>
        {track.source_note&&<p>出处　{track.source_note}</p>}
        {lang==='en'||lang==='eng'?<p>仅在原声仍有疑问或独译后的质检中对照英文。</p>:
          (lang==='zh'||lang==='zho'||track.source_type==='auto_translation')&&<p>译文参考仅用于译后质检。</p>}
        {track.rows.map((r,n)=><Reading key={n} row={r} onSeek={onSeek}/>)}
        <p>{track.hints.join(' ')}</p>
        {track.nearby.length>0&&<details><summary>相邻两秒内的字幕</summary>
          {track.nearby.map((r,n)=><Reading key={n} row={r} onSeek={onSeek}/>)}</details>}
        {track.official_thai&&<>
          {track.decision&&<p>{track.stale?'上次结论已过期 · ':''}{decisions[track.decision.status]}
            {track.decision.note&&' · '+track.decision.note}</p>}
          {!track.same_media?<p>待确认与当前原片同版。</p>:!report.working_thai?<p>本条仅供时轴对照，原声听校在泰语对白或歌词话轮中记录。</p>:
            !report.audio_available?<p>请先关联同版原片及泰语音轨，再记录听校结论。</p>:
            <ReviewForm key={track.signature+':'+(track.decision?.created_at||'')} track={track} cue={cue} busy={busy} submit={mutate}/>}
        </>}
      </details>;
    })}
    {report?.working_thai&&report.tracks.some(t=>t.official_thai&&t.same_media)&&
      <MissingTurns project={project} audio={report.audio_available} save={save} onProject={onProject} onSeek={onSeek} onUndo={setUndoId}/>}
    {undoId&&<button type="button" disabled={busy} onClick={()=>void mutate('',{transaction_id:undoId},true)}>撤销本次参考审核</button>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
