import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { Project, Segment } from './types';
import { api, shortTime } from './ui';
import { VoiceTraits } from './KnowledgeGlossary';
import { VoiceAudit } from './VoiceAudit';
import './voices.css';

type VoiceSample = {
  id: string; performer: string; cue_speaker: string; source_name: string;
  start_ms: number; end_ms: number; tone: string;
};
type Match = {candidate: string | null; reason?: string; score?: number; sample_id?: string};
type Props = {
  pid: string; cue: Segment; segments?: Segment[]; documentRevision: number; disabled: boolean; dirty: boolean;
  save: () => Promise<boolean>; onProject?:(p:Project)=>void; selectCue:(sid:string)=>void; pausePlayback?:()=>void;
};
type Cluster = Match & {cluster_id:string; total_cues:number; unassigned_cues:number; sampled_cues:number;
  representatives:{sid:string;revision:number;start_ms:number}[]};

function SampleAudio({id, label}: {id: string; label: string}) {
  return <audio aria-label={label} controls preload="none" style={{maxWidth:'100%'}}
    src={'/api/studio/voice-samples/'+id+'/audio'}/>;
}

function SampleEntry({sample, disabled, onChange, remove}: {
  sample: VoiceSample; disabled: boolean; onChange: () => void; remove: () => Promise<void>;
}) {
  const [tone, setTone] = useState(sample.tone || '');
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function updateTone(event: FormEvent) {
    event.preventDefault();
    setSaving(true); setError('');
    try {
      await api('/studio/voice-samples/' + sample.id, {method: 'PATCH', body: JSON.stringify({tone: tone.trim()})});
      setEditing(false); onChange();
    } catch (e) {setError(e instanceof Error ? e.message : String(e));}
    finally {setSaving(false);}
  }
  return <article>
    <strong>{sample.performer}</strong>{sample.tone && <span className="voice-tone">{sample.tone}</span>}
    <p>{sample.source_name} · {shortTime(sample.start_ms)}–{shortTime(sample.end_ms)}
      {sample.cue_speaker!==sample.performer?' · 字幕身份 '+sample.cue_speaker:''}</p>
    <SampleAudio id={sample.id} label={'试听 '+sample.performer+' 的原声样本'}/>
    {editing ? <form onSubmit={updateTone}>
      <label>语气标签<input list="voice-tones" value={tone} maxLength={60} disabled={saving || disabled}
        placeholder="清空可移除标签" onChange={e => setTone(e.target.value)}/></label>
      <div className="voice-options">
        <button type="submit" disabled={disabled || saving || tone.trim() === sample.tone}>保存语气</button>
        <button type="button" disabled={saving} onClick={() => {setEditing(false); setError('');}}>取消</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form> : <div className="voice-options">
      <button type="button" className="text-button" disabled={disabled || saving}
        onClick={() => {setTone(sample.tone || ''); setEditing(true);}}>编辑语气</button>
      <button type="button" className="text-button" disabled={disabled || saving}
        onClick={() => void remove()}>移除这段样本</button>
    </div>}
  </article>;
}

export function Voices({pid, cue, segments, documentRevision, disabled, dirty, save, onProject, selectCue, pausePlayback}: Props) {
  const [open, setOpen] = useState(false);
  const [performer, setPerformer] = useState('');
  const [tone, setTone] = useState('');
  const [search, setSearch] = useState('');
  const playing = useRef<HTMLAudioElement | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [working, setBusy] = useState(false);
  const busy = working || disabled || dirty;
  const [message, setMessage] = useState('');
  const [loadError, setLoadError] = useState('');
  const [matchError, setMatchError] = useState('');
  const [result, setResult] = useState<Match | null>(null);
  const [samples, setSamples] = useState<VoiceSample[]>([]);
  const [reload, setReload] = useState(0);
  const [sameMedia,setSameMedia] = useState(false);
  const [clusters,setClusters] = useState<{document_revision:number;clusters:Cluster[]}|null>(null);
  const [names,setNames] = useState<Record<string,string>>({});
  const [lastAction,setLastAction] = useState('');
  const base = '/studio/projects/'+pid+'/segments/'+cue.segment_id;
  useEffect(()=>{
    setConfirmed(false);
    setPerformer('');
    setTone('');
    setMessage('');
    playing.current?.pause();
  }, [pid, cue.segment_id, cue.revision]);
  useEffect(() => {
    setClusters(null);
    setNames({});
  }, [documentRevision, reload, sameMedia]);

  useEffect(()=>{
    if (!open) return;
    const abort = new AbortController();
    setLoadError('');
    setSamples([]);
    async function load() {
      try {
        const voices = await api<VoiceSample[]>('/studio/voice-samples',{signal:abort.signal});
        if (!abort.signal.aborted) setSamples(voices);
      } catch (e) {if (!abort.signal.aborted) setLoadError(String(e));}
    }
    void load();
    return ()=>abort.abort();
  }, [open, reload]);

  useEffect(() => {
    setResult(null); setMatchError('');
    if (!open || dirty || !samples.length) return;
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const suggestion = await api<Match>(base+'/voice-match', {method:'POST',signal:abort.signal,
          body:JSON.stringify({revision:cue.revision,include_same_media:sameMedia})});
        if (!abort.signal.aborted) setResult(suggestion);
      } catch (e) {if (!abort.signal.aborted) setMatchError(String(e));}
    }, 300);
    return () => {clearTimeout(timer); abort.abort();};
  }, [base, cue.revision, open, samples, sameMedia, dirty]);

  function refresh() {
    setReload(n => n+1);
  }

  async function enroll(event: FormEvent) {
    event.preventDefault();
    if (!await save()) return;
    setBusy(true);
    setMessage('');
    try {
      await api(base+'/voice-sample', {method:'POST',body:JSON.stringify({
        revision:cue.revision,performer,tone:tone.trim(),confirmed_clean_single:confirmed})});
      setConfirmed(false);
      setMessage('已登记这段原声。');
      refresh();
    } catch (e) {setMessage(String(e));} finally {setBusy(false);}
  }
  async function remove(id: string) {
    setBusy(true);
    try {
      await api('/studio/voice-samples/'+id,{method:'DELETE'});
      setMessage('已移除样本。');
      refresh();
    } catch (e) {setMessage(String(e));} finally {setBusy(false);}
  }
  const canEnroll = (cue.kind || 'dialogue') === 'dialogue' && cue.review_status==='reviewed' && !!cue.speaker.trim() && cue.speaker!=='未确认'
    && !cue.unclear && !cue.overlap && !cue.voice_evidence?.stem
    && (cue.voice_evidence?.candidates.length || 0)<=1
    && cue.end_ms-cue.start_ms>=2000 && cue.end_ms-cue.start_ms<=30000;

  const filteredSamples = samples.filter(s => [s.performer, s.tone, s.source_name].join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  return <div className="voice-tools" onPlayCapture={e => {
    if (!(e.target instanceof HTMLAudioElement)) return;
    pausePlayback?.();
    if (playing.current !== e.target) playing.current?.pause();
    playing.current = e.target;
  }}>
    <details className="same-audio">
      <summary>全片声纹复核</summary>
      <VoiceAudit pid={pid} documentRevision={documentRevision} libraryVersion={reload} dirty={dirty}
        disabled={busy} selected={cue.segment_id} segments={segments}
        selectCue={sid => {playing.current?.pause(); selectCue(sid);}}/>
    </details>
    <details className="same-audio" open={open} onToggle={e=>{if(e.target===e.currentTarget)setOpen(e.currentTarget.open);}}>
    <summary>跨片音色提示与样本库</summary>
    {open&&<>
      <datalist id="voice-tones">
        {Array.from(new Set(['平静叙述','轻声回应','笑着说','惊讶反问','停顿后强调','快速列举',
          ...samples.map(s=>s.tone).filter(Boolean)])).map(t=><option key={t} value={t}/>)}
      </datalist>
      <label><input type="checkbox" checked={sameMedia} onChange={e=>{setSameMedia(e.target.checked);setClusters(null);}}/>
        参考本片其他区间已登记的原声</label>
      {loadError || matchError ? <p role="alert">{loadError || matchError} <button type="button" onClick={refresh}>重试</button></p>
        :dirty?<p>当前字幕保存后再匹配声音。</p>
        :!samples.length?<p>还没有已登记的声音样本。</p>
        :result?.candidate?<div><p>可能是 {result.candidate} · 相似度 {result.score}</p>
          {result.sample_id&&<SampleAudio id={result.sample_id} label={'试听 '+result.candidate+' 的登记原声'}/>}</div>
        :<p role="status">{result?.reason || '正在查找其他原片的声音样本…'}</p>}
      <form onSubmit={enroll} className="draft-settings"><fieldset disabled={busy || !canEnroll}>
        <label>实际发声者<input list="registered-performers" value={performer} maxLength={80}
          placeholder="人名或个人专属名字" onChange={e=>setPerformer(e.target.value)}/></label>
        <datalist id="registered-performers">{Array.from(new Set([...samples.map(s=>s.performer),
          ...['Lena','Miu']])).map(s=><option key={s} value={s}/>)}</datalist>
        <label>语气标签（可选）<input list="voice-tones" maxLength={60} value={tone}
          placeholder="选择或输入，如笑着说" onChange={e=>setTone(e.target.value)}/></label>
        <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>
          我已核实发声者，并听过这段清晰的单人原声</label>
        <button type="submit" disabled={!confirmed || !performer.trim()}>加入声音样本</button>
      </fieldset></form>
      {!canEnroll&&<p>可登记已审、已核实说话人的 2 至 30 秒清晰单人发言。</p>}
      {message&&<p role="status">{message}</p>}
      <details><summary>按声音聚类批量辨人</summary>
        <button type="button" disabled={busy} onClick={async()=>{
          if(!await save())return;setBusy(true);setMessage('');setClusters(null);
          try {const data=await api<{document_revision:number;clusters:Cluster[]}>('/studio/projects/'+pid+'/voice-match-clusters',
            {method:'POST',body:JSON.stringify({include_same_media:sameMedia})});setClusters(data);
            setNames(Object.fromEntries(data.clusters.map(c=>[c.cluster_id,c.candidate||''])));
          } catch(e){setMessage(String(e));}finally{setBusy(false);}
        }}>匹配全片声音聚类</button>
        {clusters&&!clusters.clusters.length&&<p>没有可单独辨认的声音聚类。</p>}
        {clusters?.clusters.map(c=><article key={c.cluster_id}><strong>{c.cluster_id} · {c.unassigned_cues} 条待填 / {c.total_cues} 条</strong>
          <p>{c.candidate?'建议 '+c.candidate+' · 相似度 '+c.score:c.reason} · 取样 {c.sampled_cues} 条</p>
          {c.sample_id&&<SampleAudio id={c.sample_id} label="登记参考音"/>}
          <details><summary>试听代表句</summary>{c.representatives.map(r=><label key={r.sid}>{shortTime(r.start_ms)}
            <audio controls preload="none" src={'/api/studio/projects/'+pid+'/segments/'+r.sid+'/voice-audition?revision='+r.revision}/></label>)}</details>
          <label>核对后填入的人物<input value={names[c.cluster_id]||''} onChange={e=>setNames({...names,[c.cluster_id]:e.target.value})}/></label>
          <button disabled={busy||!onProject||!c.unassigned_cues||!names[c.cluster_id]?.trim()} onClick={async()=>{
            if(!await save())return;setBusy(true);
            try {const result=await api<{project:Project;result:{transaction_id:string;applied:number}}>('/studio/projects/'+pid+'/apply-cluster-speaker',
              {method:'POST',body:JSON.stringify({cluster_id:c.cluster_id,speaker:names[c.cluster_id],base_document_revision:clusters.document_revision,only_empty:true})});
              onProject?.(result.project);setLastAction(result.result.transaction_id);setMessage('已填入 '+result.result.applied+' 条待复核发言');setClusters(null);
            } catch(e){setMessage(String(e));}finally{setBusy(false);}
          }}>批填空白并标为待复核</button></article>)}
        {lastAction&&<button disabled={busy} onClick={async()=>{if(!await save())return;setBusy(true);
          try{const r=await api<{project:Project}>('/projects/'+pid+'/undo',{method:'POST',body:JSON.stringify({transaction_id:lastAction})});
            onProject?.(r.project);setLastAction('');setClusters(null);setMessage('已撤销整批辨人');}
          catch(e){setMessage(String(e));}finally{setBusy(false);}
        }}>撤销上次批填</button>}</details>
      <details><summary>已登记样本（{samples.length}）</summary>
        <button type="button" className="text-button" onClick={refresh} disabled={busy}>刷新样本库</button>
        {samples.length > 0 && <input type="search" placeholder="筛选人名、语气或来源" aria-label="筛选声音样本"
          value={search} onChange={e=>setSearch(e.target.value)}/>}
        {samples.length > 0 && !filteredSamples.length && <p>没有符合条件的样本。</p>}
        {Array.from(new Set(filteredSamples.map(s=>s.performer))).map(name=><VoiceTraits key={name} name={name}/>)}
        {filteredSamples.map(s=><SampleEntry key={s.id + ':' + s.tone} sample={s} disabled={busy}
          onChange={refresh} remove={()=>remove(s.id)}/>)}
      </details>
    </>}
    </details>
  </div>;
}
