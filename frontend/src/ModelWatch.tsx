import { useEffect, useState } from 'react';
import { MonthlyBench } from './MonthlyBench';
import { api } from './ui';

type Watch = {
  baseline: {model:string;errors:number[];usage:string}[];
  ref_chars: number[];
  prompt: string;
  reports: {created:string;content:string}[];
};

export function ModelWatch() {
  const [watch,setWatch] = useState<Watch|null>(null);
  const [content,setContent] = useState('');
  const [message,setMessage] = useState('');
  const [busy,setBusy] = useState(false);
  const refresh = () => api<Watch>('/studio/model-watch').then(setWatch);
  useEffect(()=>{void refresh().catch(e=>setMessage(String(e)));},[]);
  async function record() {
    setBusy(true);
    try {
      const result = await api<{imported:boolean}>('/studio/model-watch/reports',
        {method:'POST',body:JSON.stringify({content})});
      await refresh(); setContent(''); setMessage(result.imported?'巡查记录已保存':'相同的记录已经保存');
    } catch(e) {setMessage(String(e));} finally {setBusy(false);}
  }
  return <section className="model-watch">
    {message && <p role="status">{message}</p>}
    {watch && <>
      <h3>本机泰语听写对比</h3>
      <p>三段泰语电视访谈，86.928 秒、904 个参考字符。各模型使用相同原声和参考稿，字符错误率越低越好。<a href="https://huggingface.co/datasets/typhoon-ai/TVSpeech" target="_blank" rel="noreferrer">TVSpeech 公开测试集</a></p>
      <table><thead><tr><th>模型</th><th>错字数</th><th>字符错误率</th><th>使用方式</th></tr></thead>
        <tbody>{watch.baseline.map(row=><tr key={row.model}><td>{row.model}</td>
          <td>{row.errors.join(' / ')}</td><td>{(100*row.errors.reduce((a,b)=>a+b,0)/watch.ref_chars.reduce((a,b)=>a+b,0)).toFixed(2)}%</td>
          <td>{row.usage}</td></tr>)}</tbody>
      </table>
      <p>分人沿用 Nemotron 3。中文初翻先试百炼 Qwen-MT Plus，也可选 Flash。泰语口语到简体中文字幕的质量排名待同条件盲评。<a href="https://research.withdavid.ai/blog/dai-asr-i18n" target="_blank" rel="noreferrer">分人评测</a> · <a href="https://aclanthology.org/2026.wmt-main.55/" target="_blank" rel="noreferrer">WMT 翻译评测范围</a></p>
      <details><summary>Dot 每周巡查任务词</summary><pre>{watch.prompt}</pre>
        <button onClick={()=>navigator.clipboard.writeText(watch.prompt).then(()=>setMessage('已复制任务词'),()=>setMessage('请从上方选中并复制任务词'))}>复制任务词</button>
      </details>
      <MonthlyBench/>
      <h3>每周巡查记录</h3>
      {watch.reports.map((row,i)=><details key={row.created} open={i===0}>
        <summary>{row.content.split('\n',1)[0].slice(0,100)}</summary><pre>{row.content}</pre>
      </details>)}
      <label className="form-field">导入 Dot 报告
        <input type="file" accept=".md,.txt,text/plain,text/markdown" onChange={async e=>{
          const file = e.target.files?.[0]; if(!file) return;
          if(file.size>256000) {setMessage('报告过大，请选 64,000 字以内的文本。');return;}
          try {const raw=await file.text(); if(raw.length>64000) setMessage('报告超过 64,000 字。');else setContent(raw);}
          catch {setMessage('文件读取失败，请重新选择。');}
        }}/>
        <textarea value={content} onChange={e=>setContent(e.target.value)} maxLength={64000} placeholder="也可以粘贴巡查报告"/>
      </label>
      <button onClick={()=>void record()} disabled={busy||!content.trim()}>保存巡查记录</button>
    </>}
  </section>;
}
