import { useEffect, useState } from 'react';
import { ServiceSettings } from './ServiceSettings';
import { api, Icon } from './ui';
import type { Segment } from './types';

export type Provider = string;
export function DraftModelOptions({historical=false}:{historical?:boolean}) {
  const [models,setModels]=useState<Record<string,string>>({qwen_plus:'Qwen-MT Plus',qwen:'Qwen-MT Flash',qwen_lite:'Qwen-MT Lite'});
  useEffect(()=>{
    let live=true;
    function update(){void api<Record<string,string>>('/studio/draft-models').then(r=>{if(live)setModels(r);}).catch(()=>{});}
    update();
    window.addEventListener('studio-draft-models',update);
    return ()=>{live=false;window.removeEventListener('studio-draft-models',update);};
  },[]);
  return <><option value="off">跳过初翻</option>{Object.entries(models).map(([id,name])=>
    <option key={id} value={id}>千问 API · {name}</option>)}
    {historical&&<option value="local">混元历史译稿（只读）</option>}</>;
}
type DraftSet = {
  provider:Provider;model:string;state:string;error:string|null;total:number;historical:boolean;
  values:Record<string,{source:string;zh:string}>;legacy_values?:Record<string,{source:string;zh:string}>;
  fragments:Record<string,string>;old_turns?:Record<string,{signature:string;zh:string}[]>;
};
const active = (state?:string) => state==='queued'||state==='running';
export const engines = {whisper_th:'Typhoon Whisper Large v3',qwen17:'千问 Qwen3-ASR 1.7B',qwen:'千问 Qwen3-ASR 0.6B',typhoon:'Typhoon RNN-T'};
type Engine = keyof typeof engines;

export function DraftSettings() {
  return <ServiceSettings service="qwen" compact/>;
}

export function useReviewDrafts(pid:string|undefined,revision:number|undefined,initial:string|undefined) {
  const [choice,setChoice]=useState<Provider|null>(null);
  const [snapshot,setSnapshot]=useState<{pid:string;revision:number|undefined;data:DraftSet}|null>(null);
  const [refresh,setRefresh]=useState(0);
  const [err,setErr]=useState('');
  const [sending,setSending]=useState(false);
  useEffect(()=>{setChoice(null);setErr('');},[pid]);
  useEffect(()=>{
    if(!pid)return;
    let alive=true; let timer:number|undefined;
    async function read() {
      try {
        const path='/studio/projects/'+pid+'/drafts';
        const data=await api<DraftSet>(path+(choice?'?provider='+choice:''));
        if(!alive)return;
        setSnapshot({pid:pid!,revision,data}); setErr('');
        if(active(data.state)) timer=window.setTimeout(read,1700);
      } catch(e) {if(alive)setErr(String(e));}
    }
    void read();
    return ()=>{alive=false;clearTimeout(timer);};
  },[pid,choice,revision,refresh,initial]);
  const data=snapshot?.pid===pid&&snapshot?.revision===revision&&(!choice||snapshot?.data.provider===choice)?snapshot?.data:undefined;
  const provider=choice||data?.provider||'off';
  async function choose(value:Provider) {
    if(!pid)return;
    setSending(true);
    try {
      const updated=await api<DraftSet>('/studio/projects/'+pid+'/draft-choice',{method:'PUT',body:JSON.stringify({provider:value})});
      setChoice(value);setSnapshot({pid,revision,data:updated});setErr('');
    } catch(e){setErr(String(e));}finally{setSending(false);}
  }
  async function generate(){
    setSending(true);
    try {await api('/studio/projects/'+pid+'/drafts',{method:'POST',body:JSON.stringify({provider})});setRefresh(i=>i+1);}
    catch(e){setErr(String(e));}finally{setSending(false);}
  }
  function text(s:Segment, source=s.source_text) {
    if(data?.fragments[s.segment_id]===source)return '泰文只有单个字母或符号，请连前后句回听。';
    const value=data?.values[s.segment_id];
    if(value?.source===source)return value.zh;
    const previous=data?.legacy_values?.[s.segment_id];
    return previous?.source===source?'旧版初译（待更新）　'+previous.zh:'';
  }
  return {data, provider,choose, generate,text, err,sending};
}

export function DraftBar({controller}:{controller:ReturnType<typeof useReviewDrafts>}) {
  const {data,provider,choose,generate,err,sending}=controller;
  const done=Object.keys(data?.values||{}).length, fragments=Object.keys(data?.fragments||{}).length, pending=active(data?.state);
  return <section className="draft-bar panel" aria-label="说话人核对前的中文初译">
    <div className="draft-controls"><strong><Icon name="subtitle"/>认人用中文初译</strong>
      <select aria-label="初译模型" value={provider} disabled={pending||sending} onChange={e=>void choose(e.target.value as Provider)}>
        <DraftModelOptions historical={data?.historical||provider==='local'}/></select>
      <span>{data?'已初译 '+done+' / '+data.total+' 句':''}{fragments?' · '+fragments+' 句需连前后回听':''}{pending?' · 生成中':''}</span>
      <button type="button" disabled={!provider.startsWith('qwen')||sending||pending||(!!data&&done+fragments===data.total&&data.provider===provider)} onClick={()=>void generate()}>
        {pending?'正在初译':'发送泰文并初译'}</button></div>
    {provider.startsWith('qwen')&&<><p>泰文按原片顺序整批发送，附本期背景、已确认人物、相关术语和已审译例。遇到模型上限或回稿编号异常时，保留可对齐的结果，带着上下文补译缺句。由阿里云百炼按所选地域和模型计费。</p><DraftSettings/></>}
    {provider==='local'&&data?.old_turns&&<details><summary>各话轮历史译稿</summary>
      {Object.entries(data.old_turns).map(([id,versions])=><div key={id}><small>{id}</small>{versions.map(v=><p key={v.signature}>{v.zh}</p>)}</div>)}
    </details>}
    {(err||data?.error)&&<p role="alert">{err||data?.error}</p>}
  </section>;
}

type Results = {rows:Partial<Record<Engine,{th:string;zh:string;audio_sha256:string}>>;errors?:Record<string,string>};
export function SameAudio({pid,cue,save,adopt}:{pid:string;cue:Segment;save:()=>Promise<boolean>;adopt:(text:string)=>void}) {
  const [opened,setOpen]=useState(false);
  const [selected,setSelected]=useState<Engine[]>(['whisper_th','typhoon']);
  const [track,setTrack]=useState<'original'|'stem'>('original');
  const [result,setResult]=useState<Results>({rows:{}});
  const [busy,setBusy]=useState(false);
  const [err,setErr]=useState('');
  const url='/studio/projects/'+pid+'/segments/'+cue.segment_id+'/comparison';
  const ev=cue.voice_evidence;
  useEffect(()=>{
    let alive=true;setResult({rows:{}});setErr('');
    if(opened)void api<Results>(url+'?track='+track).then(r=>{if(alive)setResult(r);}).catch(e=>{if(alive)setErr(String(e));});
    return ()=>{alive=false;};
  },[track,opened,url,cue.start_ms,cue.end_ms]);
  async function compare(models:Engine[]=selected){
    if(!await save())return;
    setBusy(true);setErr('');
    try {setResult(await api<Results>(url,{method:'POST',body:JSON.stringify({models,track,start_ms:cue.start_ms,end_ms:cue.end_ms})}));}
    catch(e){setErr(String(e));}finally{setBusy(false);}
  }
  return <details className="same-audio" onToggle={e=>setOpen(e.currentTarget.open)}><summary>同段听写对比</summary>
    <fieldset disabled={busy}><div className="engine-choices">{(['whisper_th','typhoon','qwen17'] as Engine[]).map(k=><label key={k}><input type="checkbox" checked={selected.includes(k)} onChange={e=>setSelected(v=>e.target.checked?[...v,k]:v.filter(id=>id!==k))}/>{engines[k]}</label>)}</div>
    <div className="compare-actions"><select aria-label="对比音频" value={track} onChange={e=>setTrack(e.target.value as 'original'|'stem')}><option value="original">同一段原声</option>{ev?.stem&&ev.start_ms===cue.start_ms&&ev.end_ms===cue.end_ms&&<option value="stem">同一段分轨 {ev.stem}</option>}</select>
    <button onClick={()=>void compare(['typhoon'])}>用 RNN-T 复查这句</button>
    <button disabled={selected.length<2} onClick={()=>void compare()}>{busy?'正在听写…':'运行对比'}</button></div></fieldset>
    {err&&<p role="alert">{err}</p>}
    {(Object.keys(engines) as Engine[]).map(k=>{const r=result.rows[k];return r?<article key={k}><strong>{engines[k]}{k==='qwen'?' · 历史结果':''}</strong><p lang="th">{r.th||'未识别出文字'}</p>
      {r.zh&&<p>中文初译　{r.zh}</p>}{r.th&&<button className="text-button" onClick={()=>adopt(r.th)}>采用这版泰文</button>}</article>:
      result.errors?.[k]?<p key={k} role="alert">{engines[k]} · {result.errors[k]}</p>:null;})}
    {result.errors?.translation&&<p role="status">{result.errors.translation}</p>}
  </details>;
}

type KnowledgeEntry = {source:string;target:string;note:string;section:string;origin:string;links:string[]};
export function KnowledgeSearch({pid}:{pid:string}) {
  const [query,setQuery] = useState('');
  const [entries,setEntries] = useState<KnowledgeEntry[]>([]);
  const [message,setMessage] = useState('');
  useEffect(()=>{
    let active=true;
    setEntries([]);setMessage('');
    const term=query.trim();
    if(!term)return;
    const timer=window.setTimeout(()=>{
      api<{entries:KnowledgeEntry[]}>('/studio/projects/'+pid+'/knowledge?q='+encodeURIComponent(term))
        .then(data=>{if(active){setEntries(data.entries);setMessage(data.entries.length?'':'未找到匹配词条');}})
        .catch(e=>{if(active)setMessage(String(e));});
    },180);
    return ()=>{active=false;window.clearTimeout(timer);};
  },[pid,query]);
  return <section className="knowledge-search">
    <label>检索项目术语和站子知识库<input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="人名、泰文原词、作品或昵称"/></label>
    {message&&<p role="status">{message}</p>}
    {!!entries.length&&<div style={{maxHeight:'34vh',overflowY:'auto'}}>
      {entries.map(row=><details key={row.origin+row.source}><summary>{row.source}{row.target?' → '+row.target:''} · {row.section}</summary>
        <p>{row.note}</p><small>{row.origin}</small>
        {row.links.map((url,i)=><span key={i}> · <a href={url} target="_blank" rel="noreferrer">依据 {i+1}</a></span>)}
      </details>)}
    </div>}
  </section>;
}
