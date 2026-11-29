import { useEffect, useRef, useState } from 'react';
import { api, parseTime, timecode } from './ui';
import type { Project } from './types';

export type LayoutVersion={id:string;width:number;height:number;version_id:string;origin:string;count:number;
  start_ms:number;end_ms:number;created:string};
type Props={project:Project;versionId:string;save:()=>Promise<boolean>;onProject:(p:Project)=>void};
type Progress={done:number;total:number;layout_id:string};

export function StudioTypesetting({project,versionId,save,onProject}:Props) {
  const base='/studio/projects/'+encodeURIComponent(project.project_id);
  const endpoint=base+'/gemini/reviews/'+encodeURIComponent(versionId);
  const [size,setSize]=useState(''),[step,setStep]=useState(5000);
  const [start,setStart]=useState('00:00:00.000'),[end,setEnd]=useState('');
  const [versions,setVersions]=useState<LayoutVersion[]>([]),[id,setId]=useState('');
  const [progress,setProgress]=useState<Progress|null>(null),[busy,setBusy]=useState(false);
  const [error,setError]=useState(''),[proof,setProof]=useState('00:00:00.000');
  const token=useRef(0);
  useEffect(()=>{
    let live=true;
    api<LayoutVersion[]>(base+'/production-layouts').then(all=>{if(live){
      const own=all.filter(l=>l.version_id===versionId);
      setVersions(own);setId(prev=>own.some(l=>l.id===prev)?prev:own.at(-1)?.id||'');
    }}).catch(e=>{if(live)setError(e.message);});
    return ()=>{live=false;};
  },[base,versionId,project.document_revision]);
  useEffect(()=>{setBusy(false);setError('');setProgress(null);return ()=>{token.current++;};},[base,versionId]);
  function settings() {
    const start_ms=parseTime(start),end_ms=end.trim()?parseTime(end):0;
    if(start_ms===null||end_ms===null||(end_ms>0&&end_ms<=start_ms))throw Error('请选择有效的原片起止时间。');
    const [width,height]=size?size.split('x').map(Number):[0,0];
    return {start_ms,end_ms,width,height,step_ms:step};
  }
  async function refresh(newId:string) {
    const rows=await api<LayoutVersion[]>(base+'/production-layouts');
    setVersions(rows.filter(l=>l.version_id===versionId));setId(newId);
    onProject(await api<Project>('/projects/'+encodeURIComponent(project.project_id)));
  }
  async function run(generate:boolean){
    const turn=++token.current;
    setBusy(true);setError('');
    try {
      if(!await save())return;
      const body=JSON.stringify(settings());
      do{
        const p=await api<Progress>(endpoint+(generate?'/layout-advance':'/layout-plan'),{method:'POST',body});
        if(turn!==token.current)return;
        setProgress(p);
        if(p.layout_id){await refresh(p.layout_id);break;}
        if(!generate)break;
      }while(turn===token.current);
    }catch(e){if(turn===token.current)setError((e as Error).message);}
    finally{if(turn===token.current)setBusy(false);}
  }
  const proofMs=parseTime(proof);
  return <details open><summary>Codex 花字与译注制版</summary>
    <div className="form-grid">
      <label>目标画布<select value={size} disabled={busy} onChange={e=>{setSize(e.target.value);setProgress(null);}}>
        <option value="">沿用原片</option>{['1920x1080','2560x1440','3840x2160','1080x1920'].map(s=><option key={s}>{s}</option>)}</select></label>
      <label>原画抽样间隔<select value={step} disabled={busy} onChange={e=>{setStep(Number(e.target.value));setProgress(null);}}>
        {[1000,2000,5000,10000,30000].map(ms=><option value={ms} key={ms}>{ms/1000} 秒</option>)}</select></label>
      <label>检查起点<input value={start} disabled={busy} onChange={e=>{setStart(e.target.value);setProgress(null);}}/></label>
      <label>检查终点<input value={end} disabled={busy} placeholder="留空至片尾" onChange={e=>{setEnd(e.target.value);setProgress(null);}}/></label>
    </div><p className="fine-print">每批通过本机 Codex CLI 发送最多六张原帧及该段合稿。检查时读取转场与静默记录，给短镜头、无对白段及已标记花字补帧。闪字可缩短区间，调密抽样。</p>
    <button disabled={busy} onClick={()=>void run(false)}>查看抽样批次</button>
    <button disabled={busy} onClick={()=>void run(true)}>发送本范围原帧并制作 ASS</button>
    {busy&&<button onClick={()=>{token.current++;setBusy(false);}}>本批后暂停</button>}
    {progress&&<span role="status"> 已保存 {progress.done} / {progress.total} 批</span>}
    <form onSubmit={async e=>{e.preventDefault();const body=new FormData(e.currentTarget);setError('');
      try{if(await save()){const r=await api(endpoint+'/import-layout',{method:'POST',body});await refresh(r.layout_id);}}
      catch(e){setError((e as Error).message);}
    }}><label>外部制版 ASS<input name="file" required type="file" accept=".ass"/></label><button disabled={busy}>保存外部版本</button></form>
    {versions.length>0&&<><label className="form-field">已保存的制版<select value={id} onChange={e=>setId(e.target.value)}>
      {[...versions].reverse().map(l=><option key={l.id} value={l.id}>{l.width}×{l.height} · {l.origin==='external'?'外部 ASS':l.count+' 个画面事件'} · {timecode(l.start_ms)} — {timecode(l.end_ms)} · {l.created}</option>)}</select></label>
      {id&&<><a href={'/api'+base+'/production-layouts/'+id+'/ass'}>下载制版 ASS</a>{' · '}
        <a href={'/api'+base+'/production-layouts/'+id+'/document'}>查看布局、疑点与实际抽帧记录</a>{' · '}
        <a href={'/api'+base+'/export-station-kit?layout_id='+encodeURIComponent(id)}>导出 SE 校对套件</a>
        <label>试烧起点<input value={proof} onChange={e=>setProof(e.target.value)}/></label>
        {proofMs!==null&&<a href={'/api'+base+'/production-layouts/'+id+'/preview?ms='+proofMs}>下载 4 秒原画试烧 MP4</a>}</>}
    </>}{error&&<p role="alert">{error}</p>}</details>;
}
