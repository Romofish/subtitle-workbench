import { useEffect, useState } from 'react';
import { api } from './ui';
import { ServiceSettings } from './ServiceSettings';
import type { ServiceConfig } from './ServiceSettings';

type Job = {job_id: string; package_id:string; model: string; current: string; role: string; completed: number; total: number; status: string; error: string; rejected_parts:string[];
  parts:{code:string;done:boolean;mode?:string;model?:string}[]};
type Part = {code: string; chapters: string[]; prompt: string; files: {name: string; bytes: number}[]};

function ManualParts({job,base,onUpdated}:{job:Job;base:string;onUpdated:()=>Promise<void>}){
  const [timebase,setTimebase]=useState('original');
  const [model,setModel]=useState('');
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const blocked=busy||['queued','running'].includes(job.status);
  async function upload(file:File,code:string){
    setBusy(true);setError('');
    const form=new FormData();
    form.set('file',file);form.set('timebase',timebase);form.set('model',model);
    try{
      await api(base+'/api/jobs/'+job.job_id+'/parts/'+code,{method:'POST',body:form});
      await onUpdated();
    }catch(e){setError(e instanceof Error?e.message:String(e));}finally{setBusy(false);}
  }
  return <details><summary>逐段收稿与下载</summary>
    {job.completed<job.total&&<><label>手动回稿时码 <select value={timebase} onChange={e=>setTimebase(e.target.value)}>
      <option value="original">原片绝对时码</option><option value="local">片内时码（计入前余量）</option></select></label>
      <label>手动精翻使用的模型 <input value={model} maxLength={128} onChange={e=>setModel(e.target.value)} placeholder="可选"/></label></>}
    <ul>{job.parts.map(p=><li key={p.code}>{p.code}　
      {p.done?<>{p.mode==='manual'?'手动收稿':'API 回稿'}　{p.model}　
        <a href={'/api'+base+'/api/jobs/'+job.job_id+'/parts/'+p.code} download>下载 TSV</a></>:
        <label>补入 TSV / SRT <input disabled={blocked} type="file" accept=".tsv,.srt"
          onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void upload(f,p.code);}}/></label>}
    </li>)}</ul>
    {error&&<p role="alert">{error}</p>}
  </details>;
}

export function GeminiApiPanel({base, packageId, manual=false}: {base:string; packageId?:string; manual?:boolean}) {
  const [config, setConfig] = useState<ServiceConfig|null>(null);
  const model = config?.model || '';
  const [jobs, setJobs] = useState<Job[]>([]);
  const [items, setItems] = useState<Part[]>([]);
  const [sending, setSending] = useState<{package_id:string;role:string;job_id?:string}|null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const data = await api<{jobs:Job[]}>(base+'/api/jobs');
    setJobs(data.jobs);
  }
  useEffect(()=>{
    let active = true;
    setItems([]); setJobs([]); setError('');
    api<{jobs:Job[]}>(base+'/api/jobs').then(history=>{
      if(active)setJobs(history.jobs);
    }).catch(e=>{if(active)setError(String(e));});
    return ()=>{active=false;};
  },[base]);
  useEffect(()=>{setItems([]);setSending(null);},[packageId, model, manual]);
  const activeJobs = jobs.some(j=>j.status==='running'||j.status==='queued');
  useEffect(()=>{
    if(!activeJobs)return;
    let active=true;
    const timer=window.setInterval(()=>{
      api<{jobs:Job[]}>(base+'/api/jobs').then(data=>{if(active)setJobs(data.jobs);})
        .catch(e=>{if(active)setError(String(e));});
    },3000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[base,activeJobs]);
  async function act(fn:()=>Promise<void>){
    setBusy(true);setError('');
    try{await fn();}catch(e){setError(e instanceof Error?e.message:String(e));}finally{setBusy(false);}
  }
  async function preview(target:{package_id:string;role:string;job_id?:string}){
    const result=await api<{parts:Part[]}>(base+'/api/preview',{method:'POST',body:JSON.stringify({...target,model})});
    if(!result.parts.length)throw Error('该运行已经收齐全部分段，可直接保存整片。');
    setSending(target);setItems(result.parts);
  }
  return <section aria-label={manual?'Gemini 分段收稿':'Gemini 音画精翻'}>
    <h3>{manual?'分段收稿':'音画精翻'}</h3>
    <fieldset disabled={busy}>
      {!manual&&<ServiceSettings service="gemini" compact onSaved={setConfig}/>}
      {manual&&packageId&&<button type="button" onClick={()=>void act(async()=>{
        await api(base+'/api/jobs/manual',{method:'POST',body:JSON.stringify({package_id:packageId})});await refresh();
      })}>打开本包分段收稿</button>}
      {!manual&&packageId&&<button type="button" disabled={!config?.configured||!model}
        onClick={()=>void act(()=>preview({package_id:packageId,role:'full'}))}>查看发给 Gemini 的文件与提示词</button>}
      {!manual&&sending&&items.length>0&&<>
        <p>计划发送 {items.length} 批，共 {items.reduce((count, item)=>count+item.chapters.length,0)} 段。素材将上传至 Google，使用 {model} 按账号计费。全片精翻优先同批发送，触及接口上限时缩小批次。</p>
        <div style={{maxHeight:240,overflow:'auto'}}>{items.map(p=><details key={p.code}><summary>{p.code} · {p.chapters.length} 段 · {p.files.length} 个附件</summary>
          <ul>{p.files.map(f=><li key={f.name}>{f.name}（{Math.ceil(f.bytes/1024)} KB）</li>)}</ul><pre style={{whiteSpace:'pre-wrap'}}>{p.prompt}</pre>
        </details>)}</div>
        <button type="button" onClick={()=>void act(async()=>{
          if(sending.job_id)await api(base+'/api/jobs/'+sending.job_id+'/resume?model='+encodeURIComponent(model),{method:'POST'});
          else await api(base+'/api/jobs',{method:'POST',body:JSON.stringify({...sending,model})});
          setItems([]);setSending(null);await refresh();
        })}>确认发送并精翻</button>
      </>}
      {jobs.length>0&&<ul>{jobs.map(j=><li key={j.job_id}>{j.role==='special'?'特别审查':'全片精翻'} · {j.model} · {j.completed}/{j.total} 段
        {j.current&&' · '+j.current} {({collecting:'收稿中',complete:'已保存整片',queued:'排队中',running:'处理中',failed:'待续跑',paused:'已暂停'} as Record<string,string>)[j.status]}
        {j.error&&<p>{j.error}</p>}
        {j.rejected_parts?.map(code=><a key={code} href={'/api'+base+'/api/jobs/'+j.job_id+'/rejected/'+code} download>下载 {code} 待修正原稿</a>)}
        <ManualParts job={j} base={base} onUpdated={refresh}/>
        {['running','queued'].includes(j.status)&&<button type="button" onClick={()=>void act(async()=>{
          await api(base+'/api/jobs/'+j.job_id+'/pause',{method:'POST'});await refresh();
        })}>本批完成后暂停</button>}
        {!manual&&config?.configured&&model&&j.completed<j.total&&['failed','paused','collecting'].includes(j.status)&&
          <button type="button" onClick={()=>void act(()=>preview({job_id:j.job_id,package_id:j.package_id,role:j.role}))}>查看待发送批次</button>}
        {j.completed===j.total&&j.status!=='complete'&&j.status!=='running'&&<button type="button" onClick={()=>void act(async()=>{
          await api(base+'/api/jobs/'+j.job_id+'/assemble',{method:'POST'});await refresh();
        })}>保存整片回稿到三稿对照</button>}
        {j.completed===j.total&&<a href={'/api'+base+'/api/jobs/'+j.job_id+'/tsv'} download>下载完整回稿 TSV</a>}
      </li>)}</ul>}
    </fieldset>
    {error&&<p role="alert">{error}</p>}
  </section>;
}

