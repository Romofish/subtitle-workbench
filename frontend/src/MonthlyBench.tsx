import { useEffect, useState } from 'react';
import { api, timecode } from './ui';

type Sample = {id:string;genre:string;sha256:string;track:number;start_ms:number;end_ms:number;thai:string;chinese:string;speaker:string;enrolled:boolean};
type Utterance = {thai:string;speaker:string;chinese:string};
type Run = {id:string;month:string;suite:string;complete:boolean;created:string};
type Marks = Record<string,Record<string,string[]>>;
type Trial = Run & {samples:Sample[];systems: Record<string,{version?:string;mt_model?:string;outputs:Record<string,Utterance>;totals?:Record<string,number>}>;reason?:string;marks?:Marks;adopted_model?:string};
const base = '/studio/model-watch/monthly';
const labels:Record<string,string> = {negation:'否定',reference:'指代',address:'称呼',omission:'漏译',readability:'可读性'};

function template(samples?:Sample[]) {
  const rows = samples??['interview','event','bgm'].map(genre=>({
    id:genre+'-01',genre,sha256:'填写原片 SHA-256',track:0,start_ms:0,end_ms:3000,
    thai:'填写核实泰文',chinese:'填写核实中文',speaker:'',enrolled:false,
  }));
  const outputs = Object.fromEntries(rows.map(s=>[s.id,{thai:'',chinese:'',speaker:''}]));
  const data={month:new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Hong_Kong'}).slice(0,7),
    samples:rows,systems:['现用系统及版本','候选系统及版本'].map(version=>({version,mt_model:null,outputs}))};
  const link=document.createElement('a');
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  link.href=url;link.download='月度同片盲评.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export function MonthlyBench() {
  const [runs,setRuns]=useState<Run[]>([]);
  const [trial,setTrial]=useState<Trial|null>(null);
  const [marks,setMarks]=useState<Marks>({});
  const [reason,setReason]=useState('');
  const [message,setMessage]=useState('');
  const [busy,setBusy]=useState(false);
  async function refresh(){setRuns(await api<Run[]>(base));}
  useEffect(()=>{void refresh().catch(e=>setMessage(String(e)));},[]);
  function open(t:Trial){setTrial(t);setMarks(t.marks??{});setReason(t.reason??'');}
  async function action(fn:()=>Promise<void>){
    setBusy(true);setMessage('');
    try{await fn();}catch(e){setMessage(String(e));}finally{setBusy(false);}
  }
  function setFlags(label:string,id:string,flags:string[]|undefined) {
    const group={...marks[label]};
    if(flags)group[id]=flags;else delete group[id];
    setMarks({...marks,[label]:group});
  }
  return <section className="monthly-bench"><h3>月度固定样片盲评</h3>
    <p>用相同原片、音轨和时段测试现用模型与候选模型。导入输出后匿名核对每句话，提交后显示模型版本和统计。</p>
    <div className="compare-actions"><button onClick={()=>template(trial?.samples)}>下载{trial?'同组样片':'样片'}模板</button>
      <label>导入本月结果 <input type="file" accept=".json" disabled={busy} onChange={e=>{
        const file=e.currentTarget.files?.[0];e.currentTarget.value='';
        if(file)void action(async()=>{if(file.size>8_000_000)throw Error('文件超过 8 MB');
          open(await api<Trial>(base,{method:'POST',body:JSON.stringify(JSON.parse((await file.text()).replace(/^\uFEFF/,'')))}));await refresh();});
      }}/></label></div>
    {runs.length>0&&<label>历史实测 <select value={trial?.id??''} disabled={busy} onChange={e=>{
      const id=e.target.value;if(id)void action(async()=>open(await api<Trial>(base+'/'+id)));
    }}><option value="">选择月份与样片组</option>{runs.map(r=><option key={r.id} value={r.id}>
      {r.month} · {r.suite.slice(0,8)} · {r.complete?'已评':'待盲评'}</option>)}</select></label>}
    {trial&&<>{trial.samples.map(s=><details key={s.id}><summary>{s.id} · {timecode(s.start_ms)} – {timecode(s.end_ms)}</summary>
      <p lang="th">{s.thai}</p><p>参考译文　{s.chinese}</p>
      {Object.entries(trial.systems).map(([label,sys])=>{
        const flags=marks[label]?.[s.id];
        return <fieldset key={label} disabled={trial.complete||busy}><legend>{sys.version??('候选 '+label)}</legend>
          <p>{sys.outputs[s.id].chinese||'（缺译）'}</p>
          {Object.entries(labels).map(([key,title])=><label key={key}><input type="checkbox" checked={flags?.includes(key)??false}
            onChange={e=>setFlags(label,s.id,e.target.checked?[...(flags??[]),key]:(flags??[]).filter(f=>f!==key))}/>{title} </label>)}
          <label><input type="checkbox" checked={flags!==undefined} onChange={e=>setFlags(label,s.id,e.target.checked?flags??[]:undefined)}/>已核对</label>
        </fieldset>;
      })}</details>)}
      <label>采用理由 <textarea value={reason} maxLength={2000} disabled={trial.complete||busy} onChange={e=>setReason(e.target.value)}/></label>
      {trial.complete?<table><thead><tr>{['模型','错字／字符','漏话轮','已知人物错分','陌生人误认','翻译问题／项'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{Object.entries(trial.systems).map(([key,sys])=>{const v=sys.totals!;return <tr key={key}><td>{sys.version}{sys.mt_model&&<button disabled={busy||trial.adopted_model===sys.mt_model} onClick={()=>void action(async()=>{
          open(await api<Trial>(base+'/'+trial.id+'/adopt/'+key,{method:'POST'}));
          window.dispatchEvent(new Event('studio-draft-models'));setMessage('初翻列表已更新');
        })}>{trial.adopted_model===sys.mt_model?'已采用':'采用 '+sys.mt_model}</button>}</td><td>{v.edits}/{v.chars}</td><td>{v.missed}</td><td>{v.speaker_errors}/{v.known}</td><td>{v.false_identifications}/{v.strangers}</td><td>{Object.keys(labels).map(k=>labels[k]+' '+v[k]).join('、')}</td></tr>;})}</tbody></table>:
        <button disabled={!reason.trim()||busy} onClick={()=>void action(async()=>{
          open(await api<Trial>(base+'/'+trial.id+'/score',{method:'POST',body:JSON.stringify({reason,marks})}));await refresh();
        })}>提交盲评并查看型号</button>}
    </>}{message&&<p role="status">{message}</p>}
  </section>;
}
