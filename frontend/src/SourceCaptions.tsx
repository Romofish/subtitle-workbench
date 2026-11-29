import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { api, Icon } from './ui';
import './source-captions.css';

type Caption = {
  id: string; filename: string; language: string; source_type: string; source_note: string;
  count: number; origin: string;
};
type Stream = {index: number; language: string; codec: string; extractable: boolean};
type Inventory = {items: Caption[]; embedded: Stream[]};
export type CaptionChoice = {sid: string; ids: string[]};

const kinds: Record<string,string> = {
  official:'已确认官方', platform_regular:'平台普通轨 · 出处待核', platform_auto:'平台自动听写',
  auto_translation:'自动翻译', human_import:'人工导入', unknown:'出处待核',
};
const languages: Record<string,string> = {th:'泰文', en:'英文', zh:'中文', unknown:'语言待核'};
const languageName = (code: string) => languages[code] || code;
const isThai = (code: string) => /^(th|tha)(-|$)/i.test(code);

export function SourceCaptions({sid, audio, onChoice, open}: {
  sid: string; audio: number; onChoice: (choice:CaptionChoice)=>void; open: (id:string)=>void;
}) {
  const base = '/studio/sources/'+sid;
  const [inventory,setInventory] = useState<Inventory>();
  const [excluded,setExcluded] = useState<string[]>([]);
  const [chosenPrimary,setPrimary] = useState('');
  const [verifyId,setVerifyId] = useState('');
  const [note,setNote] = useState('');
  const [kind,setKind] = useState('unknown');
  const [streamLanguages,setStreamLanguages] = useState<Record<number,string>>({});
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');

  useEffect(()=>{
    let active=true;
    api<Inventory>(base+'/captions').then(result=>{if(active) setInventory(result);})
      .catch(e=>{if(active) setError(String(e));});
    return ()=>{active=false;};
  },[base]);
  useEffect(()=>{
    if (inventory || error) onChoice({sid,ids:(inventory?.items||[]).filter(t=>!excluded.includes(t.id)).map(t=>t.id)});
  },[sid,inventory,excluded,error,onChoice]);

  async function post<T>(path:string, body:BodyInit, done:(result:T)=>void) {
    setError(''); setBusy(true);
    try { done(await api<T>(base+path,{method:'POST',body})); }
    catch(e) { setError(String(e)); }
    finally { setBusy(false); }
  }
  function update(items: Caption[]) {
    setInventory(previous=>({items,embedded:previous?.embedded||[]}));
  }
  function upload(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    void post<Caption[]>('/captions',new FormData(form),items=>{update(items); form.reset(); setKind('unknown');});
  }
  function extract(stream: Stream) {
    const body=new FormData();
    body.set('language',streamLanguages[stream.index]||stream.language);
    void post<Caption[]>('/embedded-captions/'+stream.index,body,update);
  }
  const items=inventory?.items||[];
  const selected=items.filter(t=>!excluded.includes(t.id));
  const eligible=selected.filter(t=>isThai(t.language)&&t.source_type==='official');
  const primary=eligible.find(t=>t.id===chosenPrimary)||eligible[0];
  const thai=items.filter(t=>isThai(t.language));
  const embedded=inventory?.embedded||[];
  const available=[...items,...embedded];
  let summary='未找到字幕文件。可从原声听写，也可附入同版字幕。';
  if (thai.some(t=>t.source_type==='official')) summary='有已确认来源的官方泰文。可直接建立听校稿，逐句核实原声、时码和说话人。';
  else if (thai.length&&thai.every(t=>['platform_auto','auto_translation'].includes(t.source_type))) summary='泰文参考轨均为机器生成。请按泰语原声听写，保留所选轨供核对。';
  else if (thai.length) summary='泰文字幕的官方出处待核实。可先听写再对照，也可登记发布方依据后建稿。';
  else if (embedded.some(t=>isThai(t.language))) summary='检测到泰文内封轨。提取文字或回看原画后核实出处。';
  else if (available.length&&available.every(t=>t.language!=='unknown'&&!isThai(t.language))) summary='仅有外语参考轨。先按泰语原声听写，独译后可逐段查阅外语字幕。';
  else if (items.length||embedded.length) summary='已有字幕，需核实语言或从原片提取。可先从泰语原声听写。';
  return <section className="studio-panel source-captions">
    <h2><Icon name="subtitle"/>本片字幕来源</h2>
    <p role="status">{inventory ? summary : error ? '无法检查本片字幕。' : '正在检查同版字幕…'}</p>
    {items.length>0&&<fieldset disabled={busy}><legend>随项目保留的参考轨</legend>{items.map(t=><div key={t.id} className="source-caption-row">
      <label className="caption-checkbox"><input type="checkbox" checked={!excluded.includes(t.id)} onChange={e=>setExcluded(old=>e.target.checked?old.filter(id=>id!==t.id):[...old,t.id])}/>
        {languageName(t.language)} · {kinds[t.source_type]||t.source_type} · {t.count} 条 · {t.filename}</label>
      <small> {t.origin}{t.source_note?' · '+t.source_note:''}</small>
      {!['official','platform_auto','auto_translation'].includes(t.source_type)&&<button type="button" onClick={()=>{setVerifyId(verifyId===t.id?'':t.id);setNote('');}}>登记官方出处</button>}
      {verifyId===t.id&&<form className="studio-link" onSubmit={e=>{
        e.preventDefault(); void post<Caption[]>('/captions/'+t.id+'/official',JSON.stringify({source_note:note.trim()}),list=>{update(list);setVerifyId('');});
      }}><label>已核实的同版发布方或链接<input value={note} onChange={e=>setNote(e.target.value)} required maxLength={1000}/></label>
        <button disabled={!note.trim()}>确认此轨为同版官方字幕</button></form>}
    </div>)}</fieldset>}
    {embedded.map(t=><div key={t.index} className="studio-link">内封 #{t.index} · {t.codec}{' '}
      {t.extractable?<><label>字幕语言<select value={streamLanguages[t.index]||t.language}
        onChange={e=>setStreamLanguages(old=>({...old,[t.index]:e.target.value}))}>
          {Array.from(new Set([t.language,...Object.keys(languages)])).map(code=><option key={code} value={code}>{languageName(code)}</option>)}
        </select></label><button type="button" disabled={busy} onClick={()=>extract(t)}>提取文字作为参考</button></>:'图像字幕，请查看原画'}</div>)}
    <details><summary>附入同版字幕文件</summary><form onSubmit={upload}>
      <fieldset disabled={busy}><div className="studio-grid">
        <label>字幕文件<input name="subtitle" type="file" accept=".srt,.vtt" required/></label>
        <label>字幕语言<select name="language" defaultValue="th">{Object.entries(languages).map(([code,label])=><option key={code} value={code}>{label}</option>)}</select></label>
        <label>来源<select name="source_type" value={kind} onChange={e=>setKind(e.target.value)}>{Object.entries(kinds).map(([code,label])=><option key={code} value={code}>{label}</option>)}</select></label>
        <label>发布方或来源依据<input name="source_note" required={kind==='official'} maxLength={1000}/></label>
      </div><label className="caption-checkbox"><input type="checkbox" required/>已确认字幕对应当前版本原片</label>{' '}<button>附入参考轨</button></fieldset>
    </form></details>
    {primary&&<div className="studio-run">
      {eligible.length>1&&<label>听校底稿<select value={primary.id} onChange={e=>setPrimary(e.target.value)}>{eligible.map(t=><option key={t.id} value={t.id}>{t.filename}</option>)}</select></label>}
      <button type="button" className="primary" disabled={busy} onClick={()=>void post<{project_id:string}>('/caption-project',JSON.stringify({
        primary_id:primary.id,caption_ids:selected.map(t=>t.id),audio_track:audio,
      }),project=>open(project.project_id))}>以官方泰文建立待听校稿</button>
    </div>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
