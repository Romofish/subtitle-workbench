import { useState } from 'react';
import type { FormEvent } from 'react';
import type { Project, ReferenceTrack, Segment } from './types';
import { api, timecode } from './ui';

export const sourceLabels: Record<string,string> = {
  unknown:'来源待核',official:'已确认官方发布',platform_regular:'平台普通字幕 · 出处待核',
  platform_auto:'平台自动识别',auto_translation:'自动翻译参考',human_import:'人工导入',
  external_asr:'外部语音识别',local_asr:'本地语音识别',
};

const languages: Record<string,string>={th:'泰语',tha:'泰语',en:'英语',eng:'英语',
  'zh-Hans':'简体中文','zh-Hant':'繁体中文',zh:'中文',unknown:'语言待确认'};
type Track=ReferenceTrack;
const cueText = (row: Segment & {text?:string}) => row.source_text || row.text || '';
const thai = (language?:string)=>['th','tha'].includes((language||'').toLowerCase().split(/[-_]/)[0]);

export function CaptionOriginFields({track,hasMedia=true}:{track?:Track;hasMedia?:boolean}){
  const [origin,setOrigin]=useState(track?.source_type||'unknown');
  return <>
    <label className="form-field">字幕来源<select name="source_type" value={origin} onChange={e=>setOrigin(e.target.value)}>
      {Object.entries(sourceLabels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
    <label className="form-field">发布方或出处<input name="source_note" defaultValue={track?.source_note||''} required={origin==='official'} maxLength={1200}
      placeholder="如节目官方频道、正片内挂字幕或发布页链接"/></label>
    {origin==='official'&&hasMedia&&<label><input type="checkbox" name="same_edition" value="true"
      defaultChecked={!!track?.media_sha256}/> 已确认字幕对应本期同版原片</label>}
  </>;
}

export function captionSummary(project:Project){
  const types=(project.reference_tracks||[]) as Track[];
  const official=types.filter(t=>t.source_type==='official');
  if(official.some(t=>thai(t.language)&&t.media_sha256&&t.media_sha256===project.media?.sha256))return '同版官方泰文 · 按原声听校';
  if(official.some(t=>thai(t.language)))return '官方泰文 · 待核版本';
  if(official.some(t=>t.language&&!['und','unknown'].includes(t.language)))return '官方译轨 · 译后对照';
  return types.some(t=>thai(t.language))?'有泰文参考 · 官方出处待核':'尚无已确认的官方泰文';
}

function TrackDetails({project,track,save,onProject}:{project:Project;track:Track;save:()=>Promise<boolean>;onProject:(p:Project)=>void}){
  const [open,setOpen]=useState(false),[edit,setEdit]=useState(false),[busy,setBusy]=useState(false),[message,setMessage]=useState('');
  const [page,setPage]=useState(0);
  const rows=track.segments||[], pages=Math.max(1,Math.ceil(rows.length/15));
  const base='/projects/'+encodeURIComponent(project.project_id)+'/reference-tracks/'+encodeURIComponent(track.track_id);
  const bound=!!track.media_sha256&&track.media_sha256===project.media?.sha256;
  const canStart=!project.segments.length&&project.media?.status==='available'&&project.media.selected_audio_track!=null&&bound&&track.source_type==='official'&&thai(track.language);
  async function update(path:string,method:string,body:object){
    setBusy(true);setMessage('');
    try{
      if(!await save())return;
      const r=await api<{project:Project}>(base+path,{method,body:JSON.stringify({...body,base_revision:project.document_revision})});
      onProject(r.project);setEdit(false);setMessage(method==='POST'?'已建立待听校泰文稿':'已保存字幕出处');
    }catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
  }
  function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();const data=new FormData(e.currentTarget);
    void update('/provenance','PATCH',{source_type:data.get('source_type'),language:data.get('language'),
      source_note:data.get('source_note'),same_edition:data.has('same_edition')});
  }
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>{track.filename||track.name||"参考轨"} · {languages[track.language||'unknown']||track.language} · {sourceLabels[track.source_type]||'来源待核'} · {track.segments?.length||0} 条</summary>
    {open&&<>
      {track.source_note&&<p>出处　{track.source_note}</p>}
      {track.source_type==='official'&&<p>{bound?'已绑定本期原片':'尚未核对原片版本'} · {thai(track.language)?'回听原声后可逐句记录取舍':'仅作译后人工对照'}</p>}
      <button type="button" onClick={()=>setEdit(!edit)}>核对来源与版本</button>
      {canStart&&<button disabled={busy} onClick={()=>void update('/start-thai-draft','POST',{})}>从此官方泰文建立待听校稿</button>}
      {edit&&<form onSubmit={submit} className="form-grid">
        <label className="form-field">字幕语言<select name="language" defaultValue={track.language||'unknown'}>
          {Object.entries({...languages,...(track.language&&!languages[track.language]?{[track.language]:track.language}:{})})
            .map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <CaptionOriginFields track={{...track,media_sha256:bound?track.media_sha256:''}} hasMedia={!!project.media}/>
        <button disabled={busy}>保存来源与版本</button>
      </form>}
      {message&&<p role="status">{message}</p>}
      <div className="reference-cues">{rows.slice(page*15,page*15+15).map((s,i)=><p key={s.segment_id||i}>
        <span>{Number.isFinite(s.start_ms)&&Number.isFinite(s.end_ms)?timecode(s.start_ms)+' → '+timecode(s.end_ms):'时码待核'}</span>{cueText(s)}</p>)}</div>
      {pages>1&&<nav className="pagination" aria-label="参考轨分页"><button disabled={page===0} onClick={()=>setPage(page-1)}>上一页</button>
        <span>{page+1} / {pages}</span><button disabled={page>=pages-1} onClick={()=>setPage(page+1)}>下一页</button></nav>}
    </>}
  </details>;
}

export function CaptionLibrary({project,save,onProject,add}:{project:Project;save:()=>Promise<boolean>;onProject:(p:Project)=>void;add:()=>void}){
  return <section className="reference-list panel"><h3>字幕参考轨 <span>{project.reference_tracks.length}</span></h3><button type="button" onClick={add}>添加同版参考轨</button>
    {(project.reference_tracks as Track[]).map(t=><TrackDetails key={t.track_id} project={project} track={t} save={save} onProject={onProject}/>)}
  </section>;
}
