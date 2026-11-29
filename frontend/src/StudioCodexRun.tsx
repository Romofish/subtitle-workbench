import { useEffect, useRef, useState } from 'react';
import { api } from './ui';

type Props = {pid:string;versionId:string;role?:string;onFinished:(id:string)=>Promise<void>|void};
type Progress = {done:number;total:number;result_id:string};

export function StudioCodexRun({pid,versionId,role,onFinished}:Props) {
  const base='/studio/projects/'+pid+'/codex/reviews/'+versionId;
  const [progress,setProgress]=useState<Progress|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const token=useRef(0);
  const pauseRequested=useRef(false);
  const [pausing,setPausing]=useState(false);
  useEffect(()=>{
    const current=++token.current;pauseRequested.current=false;setPausing(false);setBusy(false);setError('');setProgress(null);
    if(versionId&&(role==='gemini'||role==='codex')) {
      void api<Progress>(base).then(p=>{if(current===token.current)setProgress(p);})
        .catch(e=>{if(current===token.current)setError(String(e));});
    }
    return ()=>{token.current++;};
  },[base,role,versionId]);
  if(!versionId||(role!=='gemini'&&role!=='codex'))return null;
  async function run(){
    const current=++token.current;
    pauseRequested.current=false;setPausing(false);setError('');setBusy(true);
    try {
      if(progress?.result_id){await onFinished(progress.result_id);return;}
      while(current===token.current){
        const step=await api<Progress>(base+'/advance',{method:'POST'});
        if(current!==token.current)return;
        setProgress(step);
        if(step.result_id){await onFinished(step.result_id);return;}
        if(pauseRequested.current)return;
      }
    }catch(e){if(current===token.current)setError(String(e));}
    finally{if(current===token.current)setBusy(false);}
  }
  return <section className="codex-review-run"><button disabled={busy} onClick={()=>void run()}>
    {progress?.result_id?'打开已保存版本':role==='gemini'?'用 Codex 独译整片泰文':'用 Codex 对照三稿并合稿'}</button>
    {progress&&<span> {progress.done} / {progress.total} 批已保存</span>}
    {busy&&<button disabled={pausing} onClick={()=>{pauseRequested.current=true;setPausing(true);}}>{pausing?'正在保存当前批…':'完成当前批后暂停'}</button>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
