import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { api, parseTime, timecode } from './ui';
import { StudioCodexRun } from './StudioCodexRun';
import { StudioTypesetting } from './StudioTypesetting';
import type { LayoutVersion } from './StudioTypesetting';
import './production-review.css';
import type { Project } from './types';

type Props = {project:Project; save:()=>Promise<boolean>; onProject:(p:Project)=>void; onSeek?:(ms:number)=>void};
type Role = 'gemini'|'codex'|'merged'|'special';
type Version = {id:string;role:Role;model:string;created:string;count:number;links:Partial<Record<Role,string>>};
type Line = {start_ms:number;end_ms:number;sid?:string;th?:string;zh:string;grade?:string;note?:string;reason?:string;kind?:string;position?:string;legacy?:boolean;speaker?:string;addressee?:string;literal?:string};
type Group = Record<'initial'|Role,Line[]> & {start_ms:number;end_ms:number;flags:string[];
  special_questions:{question:string;start_ms:number;package_id?:string}[];adopted:{zh_text:string;manual_zh:boolean}[]};
type Report = {id:string;role:Role;initial_model:string;groups:Group[];stale:boolean};
type Job = {job_id:string;status:string;completed:number;total:number;error?:string};
type Observation = {id:string;start_ms:number;end_ms:number;original:string;position:string;note:string};
const names:Record<Role,string>={gemini:'Gemini 精翻',codex:'Codex 独译',merged:'合稿建议',special:'特别审查回稿'};
const labels:Record<string,string>={missing_thai:'缺听校泰文',coverage_gap:'覆盖空档',draft_divergence:'中文措辞差异',low_confidence:'疑点或低置信度',
  speaker_conflict:'说话人分歧',number_or_year_mismatch:'数字／年份待核',negation_mismatch:'否定待核'};
const projectBase=(p:Project)=>'/studio/projects/'+encodeURIComponent(p.project_id);

async function downloadFile(path:string, filename:string, options:RequestInit={}) {
  const r=await fetch('/api'+path,options);
  if (!r.ok) {
    const value=await r.json().catch(()=>({}));
    throw new Error(typeof value.detail==='string'?value.detail:'导出失败（'+r.status+'）');
  }
  const url=URL.createObjectURL(await r.blob());
  const link=document.createElement('a');
  link.href=url;link.download=filename;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}

export function StationExport({project,save}:Pick<Props,'project'|'save'>) {
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [size,setSize]=useState('');
  const [layouts,setLayouts]=useState<LayoutVersion[]>([]);
  useEffect(()=>{
    let live=true;
    api<LayoutVersion[]>(projectBase(project)+'/production-layouts').then(items=>{if(live)setLayouts(items);}).catch(()=>{});
    return ()=>{live=false;};
  },[project.project_id,project.document_revision]);
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const body=new FormData(e.currentTarget);
    if(size && size!=='custom') {
      const [w,h]=size.split('x');body.set('width',w);body.set('height',h);
    }
    for(const k of ['manual_ass','manual_srt','ass_bookmarks','srt_bookmarks','baseline_ass','baseline_srt']) {
      if(!(body.get(k) as File)?.size) body.delete(k);
    }
    body.set('black_box',body.has('black_box')?'true':'false');
    body.set('use_episode_edits',body.has('use_episode_edits')?'true':'false');
    setError('');setBusy(true);
    try {
      if(await save()) await downloadFile(projectBase(project)+'/export-station-kit',project.name+'-SE校对套件.zip',{method:'POST',body});
    } catch(e) {setError(String((e as Error).message));} finally {setBusy(false);}
  }
  return <details className="station-export" open><summary>站子字幕 · Subtitle Edit</summary>
    <form onSubmit={submit}><div className="form-grid">
      <label className="form-field">目标画布<select value={size} onChange={e=>setSize(e.target.value)}>
        <option value="">沿用原片画幅</option>{['1920x1080','2560x1440','3840x2160','1080x1920'].map(s=><option key={s} value={s}>{s}</option>)}
        <option value="custom">自定义尺寸</option></select></label>
      {size==='custom'&&<><label className="form-field">宽度<input type="number" min={64} max={16384} name="width" required/></label>
        <label className="form-field">高度<input type="number" min={64} max={16384} name="height" required/></label></>}
      <label><input type="checkbox" name="black_box" defaultChecked/> 新建 ASS 使用半透黑框</label>
      <label><input type="checkbox" name="include_draft_zh" value="true"/> 空译行可含当前模型初稿</label>
      <label><input type="checkbox" name="use_episode_edits" defaultChecked/> 优先采用本期「字幕校对」中的手修文件</label>
      {layouts.length>0&&<label className="form-field">制版稿<select name="layout_id" defaultValue=""><option value="">当前项目基础样式</option>
        {[...layouts].reverse().map(l=><option key={l.id} value={l.id}>{l.width}×{l.height} · {l.origin} · {l.created}</option>)}</select></label>}
      <label className="form-field">Codex 制版或当前手修 ASS<input type="file" name="manual_ass" accept=".ass"/></label>
      <label className="form-field">对应的手修 SRT<input type="file" name="manual_srt" accept=".srt"/></label>
      <label className="form-field">已有 ASS 书签<input type="file" name="ass_bookmarks" accept=".bookmarks"/></label>
      <label className="form-field">已有 SRT 书签<input type="file" name="srt_bookmarks" accept=".bookmarks"/></label>
    </div><details><summary>向手修稿定向合入指定对白</summary>
      <label>上次交付 ASS 基线<input type="file" name="baseline_ass" accept=".ass"/></label>
      <label>上次交付 SRT 基线<input type="file" name="baseline_srt" accept=".srt"/></label>
      <label className="form-field">对白原片起点（每行一条）<textarea name="merge_times" placeholder="00:12:34.500"/></label></details>
    <p className="fine-print">手动选取的文件优先。定向合入会核对基线，保留人工改字和逐字排版。上传手修稿时请同时选取已有书签。</p>
    {error&&<p role="alert">{error}</p>}<button disabled={busy} className="primary">{busy?'正在导出…':'下载 ASS、SRT 与各自书签'}</button></form></details>;
}

function Branch({rows}:{rows:Line[]}) {
  return <>{rows.map((r,i)=><div key={i}>{r.zh||'（空译）'}{r.legacy&&<small> · 历史初稿</small>}
    {(r.speaker||r.addressee||r.grade)&&<small>{[r.speaker,r.addressee&&('对 '+r.addressee),r.grade&&('置信 '+r.grade)].filter(Boolean).join(' · ')}</small>}
    {r.literal&&<small>直译　{r.literal}</small>}
    {(r.reason||r.note)&&<small> {r.reason} {r.note}</small>}</div>)}</>;
}

export function GeminiReviewDiff({project,save,onProject,onSeek}:Props) {
  const base=projectBase(project);
  const [versions,setVersions]=useState<Version[]>([]);
  const [id,setId]=useState('');
  const [report,setReport]=useState<Report|null>(null);
  const [role,setRole]=useState<Role>('gemini');
  const [parentVersion,setParentVersion]=useState('');
  const [pack,setPack]=useState('');
  const [job,setJob]=useState<Job|null>(null);
  const [apiReady,setApiReady]=useState(false);
  const [filter,setFilter]=useState('');
  const [focus,setFocus]=useState<number[]>([]);
  const [showDrafts,setShowDrafts]=useState(false);
  const [questionGroup,setQuestionGroup]=useState<number|null>(null);
  const [items,setItems]=useState<Observation[]>([]);
  const [busy,setBusy]=useState(false),[message,setMessage]=useState(''),[error,setError]=useState('');
  useEffect(()=>{
    let live=true;
    Promise.all([api<Version[]>(base+'/gemini/reviews'),api<Observation[]>(base+'/screen-observations')])
      .then(([v,o])=>{if(live){setVersions(v);setItems(o);setId(old=>v.some(r=>r.id===old)?old:([...v].reverse().find(r=>r.role==='merged')||v.at(-1))?.id||'');}})
      .catch(e=>{if(live)setError(e.message);});
    api('/studio/gemini/settings').then(r=>{if(live)setApiReady(r.configured);}).catch(()=>{});
    return ()=>{live=false;};
  },[base,project.document_revision]);
  useEffect(()=>{
    let live=true;
    setReport(null);setFocus([]);setQuestionGroup(null);
    if(id) api<Report>(base+'/gemini/reviews/'+id).then(r=>{if(live)setReport(r);}).catch(e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[base,id,project.document_revision]);
  useEffect(()=>{
    setPack(sessionStorage.getItem(base+':special-pack')||'');
    const last=sessionStorage.getItem(base+':special-job');
    if(last) api<Job>(base+'/gemini/api/jobs/'+last).then(setJob).catch(()=>{});
  },[base]);
  useEffect(()=>{
    if(!job||!['queued','running'].includes(job.status))return;
    let live=true;
    const interval=setInterval(async()=>{
      try {
        const updated=await api<Job>(base+'/gemini/api/jobs/'+job.job_id);
        if(!live)return;
        setJob(updated);
        if(updated.status==='complete')onProject(await api<Project>('/projects/'+encodeURIComponent(project.project_id)));
      }catch(e){if(live)setError((e as Error).message);}
    },1800);
    return ()=>{live=false;clearInterval(interval);};
  },[base,job?.job_id,job?.status,onProject,project.project_id]);

  async function perform(action:()=>Promise<void>) {
    setBusy(true);setError('');setMessage('');
    try {if(await save()) await action();} catch(e){setError((e as Error).message);} finally{setBusy(false);}
  }
  function upload(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();const form=new FormData(e.currentTarget);
    form.set('role',role);
    if(role==='special')form.set('package_id',pack);
    else if(parentVersion)form.set('base_id',parentVersion);
    void perform(async()=>{const r=await api(base+'/gemini/import-review',{method:'POST',body:form});
      onProject(r.project);setId(r.result.id);setMessage('已保存独立版本，可在版本列表回查。');});
  }
  const predecessor=role==='codex'?'gemini':'codex';
  const candidates=versions.filter(r=>r.role===predecessor).reverse();
  const groups=report?.groups||[];
  const specialIds=new Set(project.segments.filter(s=>!s.deleted&&s.special_review).map(s=>s.segment_id));
  const effective=(g:Group)=>!filter || (filter==='substantial'?g.flags.some(f=>f!=='draft_divergence'):
    filter==='special'?g.special_questions.length>0:g.flags.includes(filter));
  const canMerge=report&&['special','merged'].includes(report.role);
  const expanded=!canMerge||showDrafts;
  const options=versions.filter(v=>['codex','merged'].includes(v.role));

  return <section className="production-review">
    <form onSubmit={upload}><div className="form-grid"><label className="form-field">导入稿件<select value={role}
      onChange={e=>{setRole(e.target.value as Role);setParentVersion('');}}>{Object.entries(names).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      <label className="form-field">{role==='gemini'?'整片回稿（分段文件在切片页收齐）':'原片时码 TSV／SRT'}<input type="file" name="file" accept=".tsv,.srt" required/></label>
      <label className="form-field">译者或模型<input name="model" maxLength={160} placeholder={names[role]}/></label>
      {['codex','merged'].includes(role)&&<label className="form-field">依据版本<select value={parentVersion||candidates[0]?.id||''}
        onChange={e=>setParentVersion(e.target.value)}>{candidates.map(v=><option key={v.id} value={v.id}>{v.model||names[v.role]} · {v.created}</option>)}</select></label>}
      {role==='special'&&<label className="form-field">特别审查包编号<input value={pack} onChange={e=>setPack(e.target.value)} required/></label>}
    </div><button disabled={busy}>保存为新版本</button></form>
    <label className="form-field">查看版本<select value={id} onChange={e=>setId(e.target.value)}>
      <option value="">选择稿件</option>{[...versions].reverse().map(v=><option key={v.id} value={v.id}>{names[v.role]} · {v.model} · {v.count} 行 · {v.created}</option>)}</select></label>
    {report?.id===id&&<StudioCodexRun pid={project.project_id} versionId={id} role={report.role} onFinished={async(newId:string)=>{
      onProject(await api('/projects/'+encodeURIComponent(project.project_id)));setId(newId);
    }}/>}
    {report?.id===id&&report.role==='merged'&&<StudioTypesetting project={project} versionId={id} save={save} onProject={onProject}/>}
    {report&&<><div className="modal-actions">
      {report.role==='gemini'?<button disabled={busy} onClick={()=>void perform(()=>downloadFile(base+'/gemini/reviews/'+id+'/independent-kit','Codex-独立泰译中.zip'))}>给 Codex 的泰文独译包</button>:
        <button disabled={busy} onClick={()=>void perform(()=>downloadFile(base+'/gemini/reviews/'+id+'/production-handoff','三稿对照与制作交接.zip'))}>下载三稿、合稿依据与花字清单</button>}
      {canMerge&&<label><input type="checkbox" checked={showDrafts} onChange={e=>setShowDrafts(e.target.checked)}/> 展开三稿及全部原文差异</label>}
      <label>查看 <select value={filter} onChange={e=>setFilter(e.target.value)}><option value="">全部区间</option><option value="substantial">实质分歧与待核</option>
        <option value="special">特别审查</option>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>
      <p className="fine-print">初翻模型 {report.initial_model||'跳过'} · 全片 {groups.length} 个区间{report.stale?' · 原片或话轮已有变更':''}</p>
      <div className={'production-table'+(expanded?'':' compact')}><table><thead><tr>{['定位','听校泰文',...(expanded?['初翻','Gemini 精翻','Codex 独译']:[]),'合稿／特别审查','待核'].map(t=><th key={t}>{t}</th>)}</tr></thead>
        <tbody>{groups.map((g,i)=>effective(g)&&<tr key={i}>
          <td>{canMerge&&<input type="checkbox" aria-label={'采用 '+timecode(g.start_ms)} checked={focus.includes(i)} onChange={e=>setFocus(old=>e.target.checked?[...old,i]:old.filter(x=>x!==i))}/>}
            <button onClick={()=>onSeek?.(g.start_ms)}>{timecode(g.start_ms)}</button>
            <a href={'/api'+base+'/frame?ms='+g.start_ms} target="_blank" rel="noreferrer">原帧</a></td>
          <td>{(g.gemini.length?g.gemini:g.initial).map(r=>r.th||'（缺听校泰文）').join(' / ')}</td>{expanded&&<><td><Branch rows={g.initial}/></td>
          <td><Branch rows={g.gemini}/></td><td><Branch rows={g.codex}/></td></>}<td><Branch rows={[...g.merged,...g.special]}/>
            {g.adopted.map((r,j)=><small key={j}>{r.manual_zh?'已手修':'已采用'} · {r.zh_text}</small>)}</td><td>{g.flags.map(f=>labels[f]).join(' · ')}
            {[...new Set(g.special_questions.map(q=>q.question||'特别审查'))].map(q=><small key={q}>{q}</small>)}
            <button type="button" aria-expanded={questionGroup===i} onClick={()=>setQuestionGroup(questionGroup===i?null:i)}>勾选话轮与填写问题</button>
            {questionGroup===i&&project.segments.filter(s=>!s.deleted&&s.start_ms<g.end_ms&&g.start_ms<s.end_ms&&
              (['screen','note'].includes(s.kind||'dialogue')===['screen','note'].includes((g.gemini[0]||g.initial[0]||g.codex[0]||g.merged[0])?.kind||'dialogue'))).map(s=>
              <form key={s.segment_id+':'+s.revision} className="question-editor" onSubmit={e=>{
                e.preventDefault();const values=new FormData(e.currentTarget);
                void perform(async()=>{const result=await api<{project:Project}>('/projects/'+project.project_id+'/segments/'+s.segment_id,{
                  method:'PATCH',body:JSON.stringify({base_revision:s.revision,special_review:values.has('selected'),
                    special_review_note:String(values.get('question')||'')})});
                  onProject(result.project);setMessage('已保存特别审查问题。');});
              }}>
                <label><input name="selected" type="checkbox" defaultChecked={s.special_review}/> {timecode(s.start_ms)} {s.speaker||'未核人名'}</label>
                <small>{s.source_text}</small><label>审查问题<textarea name="question" maxLength={500} defaultValue={s.special_review_note}/></label>
                <button disabled={busy}>保存该话轮</button>
              </form>)}</td>
        </tr>)}</tbody></table></div>
      {canMerge&&<button disabled={busy||report.stale||!focus.length} onClick={()=>void perform(async()=>{
        const r=await api(base+'/gemini/reviews/'+id+'/apply',{method:'POST',body:JSON.stringify({base_revision:project.document_revision,groups:focus})});
        onProject(r.project);setMessage('本次采用 '+r.result.applied+' 行，留作人工核对 '+r.result.skipped.length+' 组。');
      })}>采用选中建议（{focus.length}）</button>}</>}
    <details><summary>特别审查 · {specialIds.size} 句</summary><p>在上表或主编辑器勾选话轮并填写问题。审查包包含前后文、选定版本及可用的音画证据。</p>
      <button disabled={busy||!specialIds.size||!options.length} onClick={()=>void perform(async()=>{
        const r=await api(base+'/gemini/special-review-pack',{method:'POST',body:JSON.stringify({base_id:options.find(v=>v.id===id)?.id||options.at(-1)?.id})});
        setPack(r.package_id);sessionStorage.setItem(base+':special-pack',r.package_id);
        onProject(await api('/projects/'+encodeURIComponent(project.project_id)));setMessage('审查包已保存至 '+r.path);
      })}>生成本地审查包</button>
      {pack&&<><a href={'/api'+base+'/gemini/special-review-pack/'+encodeURIComponent(pack)+'/download'}>下载 {pack}</a>
        <button disabled={busy||!apiReady||['queued','running'].includes(job?.status||'')} onClick={()=>void perform(async()=>{
          const r=await api<Job>(base+'/gemini/api/jobs',{method:'POST',body:JSON.stringify({role:'special',package_id:pack})});
          setJob(r);sessionStorage.setItem(base+':special-job',r.job_id);
        })}>确认发送特别审查包给 Gemini API</button></>}
      {job&&<p role="status">{job.status} · {job.completed}/{job.total} {job.error}
        {['failed','paused'].includes(job.status)&&<button disabled={busy} onClick={()=>void perform(async()=>setJob(await api(base+'/gemini/api/jobs/'+job.job_id+'/resume',{method:'POST'})))}>继续特别审查</button>}</p>}</details>
    <details><summary>画面字与原画记录 · {items.length}</summary>
      <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);
        void perform(async()=>{
          const start_ms=parseTime(String(f.get('start'))),end_ms=parseTime(String(f.get('end')));
          if(start_ms===null||end_ms===null)throw Error('时间格式应为 HH:MM:SS.mmm。');
          const r=await api(base+'/screen-observations',{method:'POST',body:JSON.stringify({start_ms,end_ms,original:f.get('original'),position:f.get('position'),note:f.get('note')})});
          onProject(r.project);setMessage('已保存画面字记录。');
        });}}><div className="form-grid">
        <label>原片起点<input name="start" placeholder="00:00:00.000" required/></label><label>原片终点<input name="end" placeholder="00:00:01.000" required/></label>
        <label>原字<input name="original"/></label><label>画面位置<input name="position" placeholder="如右上人物名牌"/></label><label>备注<input name="note"/></label>
      </div><button disabled={busy}>保存记录</button></form>{items.map(s=><p key={s.id}><button onClick={()=>onSeek?.(s.start_ms)}>{timecode(s.start_ms)}</button>
        {' '+s.original+' '+s.position+' '+s.note+' '}<a target="_blank" rel="noreferrer" href={'/api'+base+'/frame?ms='+s.start_ms}>查看原帧</a></p>)}</details>
    {message&&<p role="status">{message}</p>}{error&&<p role="alert">{error}</p>}
  </section>;
}
