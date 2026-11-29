import { useEffect, useRef, useState } from 'react';
import { api, parseTime, timecode } from './ui';
import type { Project } from './types';
import { GeminiApiPanel } from './GeminiApiPanel';

type Chapter = { start_ms: number; title: string; pre_context_ms?: number; post_context_ms?: number };
type Plan = { snapshot: string; chapters: Chapter[]; confirmed?: boolean; has_video?: boolean|null };
type Package = { package_id: string; path: string; parts: number; cue_count: number; thai_count: number; confirmed_speaker_count: number; files?: string[] };
type Voice = {id:string; performer:string; start_ms:number; end_ms:number};
const switches = {
  include_video:'480p 看画片（每段 ≤25 MB）', include_vocals:'去配乐人声（如有）',
  include_overlaps:'抢话 A/B 与混音（如有）', include_knowledge:'本期生效术语与人物小传',
  include_addressee:'已确认受话人', include_alt_asr:'其他引擎的泰文候选（如有）',
  include_official_thai:'附同版官方泰文原字幕，供逐句回听对照',
};
type Option = keyof typeof switches;
type Props = { project: Project; save: () => Promise<boolean> };

function downloadJson(value: unknown, name: string) {
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type:'application/json'}));
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function outline(plan: Plan) {
  return plan.chapters.map(c => [timecode(c.start_ms), c.pre_context_ms ?? 2000, c.post_context_ms ?? 2000, c.title].join('\t')).join('\n');
}

function fromOutline(value: string): Chapter[] {
  const lines = value.trim().split(/\r?\n/);
  return lines.map((line, i) => {
    const [time, pre, post, ...title] = line.split('\t');
    const start_ms = parseTime(time);
    if (start_ms === null || !/^\d+$/.test(pre || '') || !/^\d+$/.test(post || '') || !title.join(' ').trim()) {
      throw Error('第 ' + (i+1) + ' 行需要起点、前余量毫秒、后余量毫秒和场景名，以 Tab 分隔。');
    }
    return {start_ms,pre_context_ms:Number(pre),post_context_ms:Number(post),title:title.join(' ').trim()};
  });
}

export function GeminiHandoff({project,save}: Props) {
  const [plan, setPlan] = useState<Plan|null>(null);
  const [text, setText] = useState('');
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [result, setResult] = useState<Package|null>(null);
  const [visual, setVisual] = useState(true);
  const [hasVideo,setHasVideo] = useState(true);
  const [enabled, setEnabled] = useState<Record<Option,boolean>>({include_video:true,include_vocals:true,include_overlaps:true,
    include_knowledge:true,include_addressee:true,include_alt_asr:true,include_official_thai:true});
  const [voices,setVoices] = useState<Voice[]>([]);
  const [selected,setSelected] = useState<string[]>([]);
  const [note,setNote] = useState('');
  const [manual,setManual] = useState(true);
  const base = '/studio/projects/' + encodeURIComponent(project.project_id) + '/gemini';
  const officialTracks = (project.reference_tracks || []).filter(t => t.source_type==='official' &&
    ['th','tha'].includes((t.language || '').toLowerCase().split(/[-_]/)[0]) && t.media_sha256 && t.media_sha256===project.media?.sha256);
  const saveRef = useRef(save);
  saveRef.current = save;

  useEffect(()=>{
    let active = true;
    setSelected([]);setNote('');setResult(null);setPlan(null);
    api<Voice[]>('/studio/voice-samples').then(v=>{if(active)setVoices(v);}).catch(()=>{if(active)setVoices([]);});
    setBusy('读取清单');
    void (async()=>{
      try {
        if (!await saveRef.current() || !active) return;
        const data=await api<Plan>(base+'/plan');
        if(active){setHasVideo(data.has_video!==false);setVisual(data.has_video!==false);show(data);}
      } catch (e) {if(active)setError(e instanceof Error ? e.message : String(e));}
      finally {if(active)setBusy('');}
    })();
    return ()=>{active=false;};
  },[base]);

  function show(data: Plan) {
    if (!data.snapshot || !Array.isArray(data.chapters) || !data.chapters.every(c => typeof c.title==='string' && Number.isInteger(c.start_ms))) {
      throw Error('该文件缺少有效的 snapshot 或 chapters。');
    }
    setPlan(data);
    setText(outline(data));
    setResult(null);
  }
  async function action(label: string, fn: () => Promise<void>) {
    setBusy(label); setError(''); setMessage('');
    try {
      if (await save()) await fn();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(''); }
  }
  function chosen() {
    if (!plan) throw Error('请先读取分段清单。');
    return {snapshot:plan.snapshot, chapters:fromOutline(text)};
  }
  return <section className="same-audio gemini-handoff" aria-label="Gemini 分段交接">
    <p>Studio 按同一组切点输出工作片、原声与泰文。每段回稿用原片时码，邻段余量只供理解。</p>
    <fieldset disabled={!!busy}>
      <div className="compare-actions">
        <button type="button" onClick={()=>void action('按内容分段',async()=>{
          const data=await api<Plan>(base+'/propose?visual='+String(visual),{method:'POST'});
          show(data); setMessage('已取得场景切点，可查看切点附近的原画并调整。');
        })}>用 Codex 按内容定切点</button>
        <button type="button" onClick={()=>void action('读取清单',async()=>show(await api<Plan>(base+'/plan')))}>读取本地清单</button>
      </div>
      {hasVideo&&<label><input type="checkbox" checked={visual} onChange={e=>setVisual(e.target.checked)}/>向 Codex 提供转场与字卡候选位置的原片抽帧</label>}
      <p>Codex 根据整片泰文、时码和已确认的发言人，约每两分钟寻找一次自然收尾。也可直接调整本地切点。</p>
      <div className="compare-actions">
        <button type="button" onClick={()=>void action('提取泰文',async()=>{
          downloadJson(await api(base+'/planning-material'),'Codex-整片泰文与分段任务.json');
        })}>导出整片泰文给 Codex</button>
        {hasVideo&&<a href={'/api'+base+'/planning-evidence'} download>下载含转场、静默和原画的切点材料</a>}
        <label>导入场景清单 <input aria-label="导入场景清单" type="file" accept=".json,application/json" onChange={e=>{
          const file=e.currentTarget.files?.[0]; e.currentTarget.value='';
          if (file) void action('导入清单',async()=>{
            const obj=JSON.parse((await file.text()).replace(/^\uFEFF/,'')); show(obj.plan ?? obj);
            setMessage('已导入，请核对分段后生成。');
          });
        }}/></label>
      </div>
      {plan && <>
        <p>{plan.chapters.length} 段　{plan.confirmed?'已保存的分段清单':'待确认的切点'}</p>
        <ol>{plan.chapters.map(c=><li key={c.start_ms}>{timecode(c.start_ms)}　{c.title}　
          {hasVideo&&<a href={'/api/studio/projects/'+encodeURIComponent(project.project_id)+'/frame?ms='+c.start_ms} target="_blank" rel="noreferrer">查看原画</a>}
        </li>)}</ol>
        <button type="button" onClick={()=>setEditing(x=>!x)}>{editing?'收起切点编辑':'调整切点及前后余量'}</button>
        {editing&&<label>每行依次为整片起点、前余量毫秒、后余量毫秒、场景名，用 Tab 分隔。
          <textarea aria-label="编辑切点及余量" rows={Math.min(15,Math.max(3,plan.chapters.length+1))} value={text}
            onChange={e=>{setText(e.target.value);setResult(null);}} style={{width:'100%'}}/></label>}
        <h3>交接内容</h3>
        <div>{(Object.keys(switches) as Option[]).filter(k=>k!=='include_official_thai'||officialTracks.length>0).map(k=><label key={k} style={{display:'block'}}><input type="checkbox"
          disabled={k==='include_video'&&!hasVideo} checked={enabled[k]&&(k!=='include_video'||hasVideo)}
          onChange={e=>{setEnabled({...enabled,[k]:e.target.checked});setResult(null);}}/>{switches[k]}</label>)}</div>
        {enabled.include_official_thai && officialTracks.length>0 && <ul>{officialTracks.map(t =>
          <li key={t.track_id}>{t.filename} {t.sha256 && <code>{t.sha256.slice(0,16)}</code>}</li>)}</ul>}
        <details><summary>选择本次附带的人物参考样音（已选 {selected.length}）</summary>
          {voices.length===0&&<p>尚无可选样音。</p>}
          {voices.map(v=><div key={v.id}><label><input type="checkbox" checked={selected.includes(v.id)}
            onChange={e=>{setSelected(e.target.checked?[...selected,v.id]:selected.filter(id=>id!==v.id));setResult(null);}}/>
            {v.performer}　{timecode(v.start_ms)}–{timecode(v.end_ms)}</label>
            <audio controls preload="none" src={'/api/studio/voice-samples/'+v.id+'/audio'}/></div>)}
        </details>
        <label>本次交接场景简注 <input value={note} maxLength={600} onChange={e=>{setNote(e.target.value);setResult(null);}} placeholder="可选，将随包发送"/></label>
        <div className="compare-actions">
          <button type="button" onClick={()=>void action('保存切点',async()=>{
            show(await api<Plan>(base+'/plan',{method:'PUT',body:JSON.stringify(chosen())}));setMessage('分段清单已保存。');
          })}>保存切点</button>
          <button type="button" onClick={()=>void action('提取原声并对齐泰文',async()=>{
            const body=chosen();
            show(await api<Plan>(base+'/plan',{method:'PUT',body:JSON.stringify(body)}));
            setResult(await api<Package>(base+'/packages',{method:'POST',body:JSON.stringify({...body,options:{...enabled,include_video:hasVideo&&enabled.include_video,include_official_thai:officialTracks.length>0&&enabled.include_official_thai,voice_sample_ids:selected,episode_note:note}})}));
          })}>生成 Gemini 分段交接包</button>
        </div>
      </>}
    </fieldset>
    {(busy||message)&&<p role="status">{busy ? busy+'…' : message}</p>}
    {error&&<p role="alert">{error}</p>}
    <label>Gemini 精翻方式 <select value={manual?'manual':'api'} onChange={e=>setManual(e.target.value==='manual')}>
      <option value="manual">手动交接（Gemini / Antigravity）</option><option value="api">Studio 直连 Gemini Developer API</option>
    </select></label>
    {manual&&<p>下载后把「整片精翻提示词」和各场景素材一起交给 Gemini。触及模型上限时再按场景分批。</p>}
    {result&&<><p role="status">已生成 {result.parts} 段。{result.cue_count} 条正文话轮中，{result.thai_count} 条有泰文参考，{result.confirmed_speaker_count} 条有已确认的发言人。目录 <code>{result.path}</code>　<a href={'/api'+base+'/packages/'+result.package_id+'/download'} download>下载整套 ZIP</a></p>
      {result.files&&<details><summary>核对本次交接文件（{result.files.length}）</summary><ul>{result.files.map(f=><li key={f}>{f}</li>)}</ul></details>}</>}
    <GeminiApiPanel base={base} packageId={result?.package_id} manual={manual}/>
  </section>;
}
