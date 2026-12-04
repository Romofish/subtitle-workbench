import { useEffect, useId, useRef, useState } from 'react';
import { ServiceSettings } from './ServiceSettings';
import { api, ApiError, Icon } from './ui';
import type { Segment } from './types';

export type Provider = string;
export function DraftModelOptions({historical=false, allowOff=true}:{historical?:boolean;allowOff?:boolean}) {
  const [models,setModels]=useState<Record<string,string>>({qwen_plus:'Qwen-MT Plus',qwen:'Qwen-MT Flash',qwen_lite:'Qwen-MT Lite'});
  useEffect(()=>{
    let live=true;
    function update(){void api<Record<string,string>>('/studio/draft-models').then(r=>{if(live)setModels(r);}).catch(()=>{});}
    update();
    window.addEventListener('studio-draft-models',update);
    return ()=>{live=false;window.removeEventListener('studio-draft-models',update);};
  },[]);
  return <>{allowOff&&<option value="off">跳过初翻</option>}{Object.entries(models).map(([id,name])=>
    <option key={id} value={id}>千问 API · {name}</option>)}
    {historical&&<option value="local">混元历史译稿（只读）</option>}</>;
}
type DraftSet = {
  provider:Provider;model:string;state:string;error:string|null;total:number;historical:boolean;
  values:Record<string,{source:string;zh:string;model?:string;number?:number}>;legacy_values?:Record<string,{source:string;zh:string;model?:string}>;
  local_available?:number;gemini_model?:string|null;running_model?:string|null;
  qwen_configured?:boolean;default_provider?:Provider;remaining_numbers?:number[];
  fragments:Record<string,string>;old_turns?:Record<string,{signature:string;zh:string}[]>;
};
type DraftMode = 'primary'|'gemini'|'local';
type DraftService = Exclude<DraftMode,'local'>;
const active = (state?:string) => state==='queued'||state==='running';
const errorMessage = (error:unknown) => error instanceof Error ? error.message : String(error);
export const engines = {whisper_th:'Typhoon Whisper Large v3',qwen17:'千问 Qwen3-ASR 1.7B',qwen:'千问 Qwen3-ASR 0.6B',typhoon:'Typhoon RNN-T'};
type Engine = keyof typeof engines;

export function DraftSettings({showModel = true}: {showModel?: boolean}) {
  return <ServiceSettings service="qwen" compact showModel={showModel}/>;
}

export function useReviewDrafts(pid:string|undefined,revision:number|undefined,initial:string|undefined) {
  const [choice,setChoice]=useState<Provider|null>(null);
  const [snapshot,setSnapshot]=useState<{pid:string;revision:number|undefined;data:DraftSet}|null>(null);
  const [refresh,setRefresh]=useState(0);
  const [err,setErr]=useState('');
  const [pollError,setPollError]=useState('');
  const [sending,setSending]=useState(false);
  const actionScope=useRef(0);
  useEffect(()=>{
    setChoice(null);setErr('');setPollError('');setSending(false);
    return ()=>{actionScope.current+=1;};
  },[pid]);
  useEffect(()=>{
    if(!pid)return;
    let alive=true; let timer:number|undefined;
    async function read() {
      try {
        const path='/studio/projects/'+pid+'/drafts';
        const data=await api<DraftSet>(path+(choice?'?provider='+encodeURIComponent(choice):''));
        if(!alive)return;
        setSnapshot({pid:pid!,revision,data}); setPollError('');
        if(active(data.state)) timer=window.setTimeout(read,1700);
      } catch {
        if(!alive)return;
        setPollError('暂时无法读取初译进度，正在重连。');
        timer=window.setTimeout(read,3500);
      }
    }
    void read();
    return ()=>{alive=false;clearTimeout(timer);};
  },[pid,choice,revision,refresh,initial]);
  const data=snapshot?.pid===pid&&snapshot?.revision===revision&&(!choice||snapshot?.data.provider===choice)?snapshot?.data:undefined;
  const provider=choice||data?.provider||'off';
  async function choose(value:Provider) {
    if(!pid)return;
    const scope=actionScope.current;
    setSending(true);
    try {
      const updated=await api<DraftSet>('/studio/projects/'+pid+'/draft-choice',{method:'PUT',body:JSON.stringify({provider:value})});
      if(scope!==actionScope.current)return;
      setChoice(value);setSnapshot({pid,revision,data:updated});setErr('');
    } catch(e){if(scope===actionScope.current)setErr(errorMessage(e));}
    finally{if(scope===actionScope.current)setSending(false);}
  }
  async function generate(mode:DraftMode, requestedProvider:Provider, save:()=>Promise<boolean>){
    if(!pid)return;
    const scope=actionScope.current;
    setSending(true);
    setErr('');
    try {
      if(!await save()||scope!==actionScope.current)return;
      const updated=await api<DraftSet>('/studio/projects/'+pid+'/drafts',{method:'POST',body:JSON.stringify({provider:requestedProvider,mode})});
      if(scope!==actionScope.current)return;
      setChoice(requestedProvider);
      setSnapshot({pid,revision,data:updated});setRefresh(i=>i+1);
    } catch(e){
      if(scope!==actionScope.current)return;
      if(e instanceof ApiError)setErr(errorMessage(e));
      if(!(e instanceof ApiError)||e.status>=500) {
        setChoice(null);
        setPollError('暂未收到初译提交结果，正在重新读取进度。');
        setRefresh(i=>i+1);
      }
    }
    finally{if(scope===actionScope.current)setSending(false);}
  }
  function text(s:Segment, source=s.source_text) {
    if(data?.fragments[s.segment_id]===source)return '泰文只有单个字母或符号，请连前后句回听。';
    const value=data?.values[s.segment_id];
    if(value?.source===source)return value.zh;
    const previous=data?.legacy_values?.[s.segment_id];
    return previous?.source===source?'旧版初译（待更新）　'+previous.zh:'';
  }
  return {data, provider,choose, generate,text, err,pollError,sending};
}

export function DraftBar({controller,save,openSettings}:{
  controller:ReturnType<typeof useReviewDrafts>;save:()=>Promise<boolean>;openSettings:()=>void;
}) {
  const {data,provider,choose,generate,err,pollError,sending}=controller;
  const [preference,setPreference]=useState<DraftService>();
  const [optionsOpen,setOptionsOpen]=useState(false);
  const [historyReturn,setHistoryReturn]=useState<Provider>();
  const optionsId=useId();

  const done=Object.keys(data?.values||{}).length;
  const retained=Object.values(data?.legacy_values||{}).filter(row=>row.model).length;
  const fragments=Object.keys(data?.fragments||{}).length;
  const total=Math.max(0,(data?.total||0)-fragments);
  const missing=Math.max(0,total-done);
  const pending=active(data?.state);
  const gemini=!!data?.gemini_model;
  const qwen=data?.qwen_configured??provider.startsWith('qwen');
  const method=gemini&&(preference==='gemini'||!qwen)?'gemini':'primary';
  const methodLabel=(pending?data?.running_model:method==='gemini')?'Gemini':'千问';
  const ready=gemini||qwen;
  const draftProvider=provider.startsWith('qwen')?provider:data?.default_provider||'qwen_plus';
  const historical=provider==='local';
  const incomplete=data?.state==='partial'||data?.state==='failed';
  const failedNumbers=incomplete?data?.remaining_numbers||[]:[];
  const previousMethod=data?.running_model?'gemini':'primary';
  const switched=ready&&method!==previousMethod;
  const note=switched?`上次初译未完成，可用 ${methodLabel} 续译。`:data?.error;
  const issue=err||pollError||(incomplete&&missing>0?note:'');
  let actionLabel='开始初译';
  if(sending)actionLabel='正在提交';
  else if(pending)actionLabel=data?.state==='queued'?'等待初译':'正在初译';
  else if(!data)actionLabel='读取中';
  else if(!total)actionLabel='暂无待译泰文';
  else if(!historical&&!missing)actionLabel='初译完成';
  else if(!ready)actionLabel='配置服务';
  else if(!historical&&missing===retained)actionLabel=`更新 ${missing} 句初译`;
  else if(!historical&&(done>0||incomplete))actionLabel=`续译 ${missing} 句`;

  return <section className="draft-bar panel" aria-label="中文初译">
    <div className="draft-overview">
      <div className="draft-title"><Icon name="subtitle" size={17}/><strong>中文初译</strong></div>
      <div className="draft-meter" role="status">
        <span>{data?<><b>{done+retained}</b> / {total} 句{historical?'历史初译':'已初译'}</>:'正在读取进度…'}</span>
        {total>0&&<progress aria-label="初译进度" value={done+retained} max={total}/>}
      </div>
      {fragments>0&&<span className="draft-listening">{fragments} 句需回听</span>}
      <div className="draft-actions">
        <button type="button" className="text-button draft-options-toggle" aria-expanded={optionsOpen} aria-controls={optionsOpen?optionsId:undefined}
          aria-label={ready?`初译选项，当前使用 ${methodLabel}`:'初译选项'} onClick={()=>setOptionsOpen(!optionsOpen)}>
          {ready?methodLabel:'初译选项'} <Icon name="chevron" size={13}/>
        </button>
        <button type="button" className="primary" disabled={!data||pending||sending||(!historical&&!missing)||!total}
          onClick={()=>ready?void generate(method,draftProvider,save):openSettings()}>{actionLabel}</button>
      </div>
    </div>
    {issue&&<p className="draft-issue" role={pollError&&!err?'status':'alert'}><Icon name="alert" size={15}/>{issue}</p>}
    {optionsOpen&&<div className="draft-options" id={optionsId}>
      {ready&&<label>初译服务<select aria-label="初译服务" value={method} disabled={pending||sending}
        onChange={event=>{const value=event.target.value;if(value==='gemini'||value==='primary')setPreference(value);}}>
        {gemini&&<option value="gemini">Gemini · 按编号初译</option>}
        {qwen&&<option value="primary">千问 · 阿里云百炼</option>}
      </select></label>}
      {ready&&method==='primary'&&<label>千问模型<select aria-label="千问初译模型" value={draftProvider} disabled={pending||sending}
        onChange={event=>void choose(event.target.value)}><DraftModelOptions allowOff={false}/>
      </select></label>}
      {data?.historical&&<button type="button" className="text-button" disabled={pending||sending}
        onClick={()=>{
          if(historical)void choose(historyReturn||draftProvider);
          else {setHistoryReturn(provider);void choose('local');}
        }}>{historical?'返回当前初译':'查看混元历史初译'}</button>}
      {!!data?.local_available&&missing>0&&<button type="button" disabled={sending||pending} onClick={()=>void generate('local',draftProvider,save)}>
        采用本地初译 {data.local_available} 句</button>}
      <button type="button" className="text-button" onClick={openSettings}>服务与设置 <Icon name="chevron" size={13}/></button>
      {ready&&<p className="draft-option-note">{method==='gemini'?`Google Gemini（${data?.gemini_model}）`:'阿里云百炼'}接收泰文与相关上下文，按账号计费。</p>}
      {incomplete&&switched&&data?.error&&<p className="draft-option-note">{data.error}</p>}
      {failedNumbers.length>0&&<p className="draft-option-note">待补字幕 {failedNumbers.slice(0,8).map(number=>`#${number}`).join('、')}{failedNumbers.length>8?' 等':''}</p>}
      {historical&&data?.old_turns&&<details className="draft-history"><summary>各话轮历史译稿</summary>
        {Object.entries(data.old_turns).map(([id,versions])=><div key={id}><small>{id}</small>{versions.map(v=><p key={v.signature}>{v.zh}</p>)}</div>)}
      </details>}
    </div>}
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
