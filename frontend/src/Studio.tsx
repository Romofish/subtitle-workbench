import { useEffect, useRef, useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import { api, Icon, timecode } from './ui';
import { TranscriptionTasks, useTranscriptions } from './Asr';
import type { Project, Segment } from './types';
import { DraftSettings, DraftModelOptions, engines } from './ReviewAssist';
import { SourceCaptions } from './SourceCaptions';
import type { CaptionChoice } from './SourceCaptions';
import './studio.css';

type Source = {
  id: string; name: string; origin: string; status: 'queued'|'running'|'failed'|'ready';
  duration_ms?: number; error?: string; video?: boolean; title?:string; folder?:string;
  awaiting_analysis?: boolean; default_audio_track?: number | null;
  tracks?: {index:number; channels:number; codec_name:string; tags?:{language?:string; title?:string}}[];
};
type IntakeProps = { controller: ReturnType<typeof useTranscriptions>; open: (id:string)=>void; importSubs: ()=>void;
  project?: Project; openLibrary: ()=>void; openReview: ()=>void };
const states = {queued:'排队中', running:'下载中', failed:'下载失败', ready:'可使用'};

export function StudioIntake({controller, open, importSubs, project, openLibrary, openReview}: IntakeProps) {
  const [sources, setSources] = useState<Source[]>([]);
  const [projectSource, setProjectSource] = useState<Source>();
  const [selected, setSelected] = useState(localStorage.getItem('studio:source') || '');
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [trackChoice, setTrackChoice] = useState(-1);
  const [captionChoice,setCaptionChoice] = useState<CaptionChoice>({sid:'',ids:[]});
  const [draftProvider,setDraftProvider] = useState('off');
  const [model, setModel] = useState('whisper_th');
  const [preprocessing, setPreprocessing] = useState('original');
  const [diar, setDiar] = useState('nemotron');
  const [separator, setSeparator] = useState('moss');
  const [length, setLength] = useState(60);
  const [piece, setPiece] = useState(0);
  const file = useRef<HTMLInputElement>(null);
  const cloudAsr = model === 'qwen_audio31';
  const cloudDraft = draftProvider.startsWith('qwen');
  const projectId = project?.project_id;
  const projectBase = projectId ? '/studio/projects/'+projectId+'/source' : '';
  const source = projectId ? projectSource : sources.find(s=>s.id===selected) || sources[0];
  const archiveTasks = projectId ? controller.tasks.filter(task => task.input_project_id === projectId) : [];
  const projectRunning = archiveTasks.some(task => task.status === 'queued' || task.status === 'running');
  const projectDone = source?.awaiting_analysis === false || archiveTasks.some(task => task.status === 'completed');
  const thaiTrack = source?.tracks?.find(t=>/^(th|tha)(-|$)/i.test(t.tags?.language||''));
  const track = source?.tracks?.find(t=>t.index===trackChoice)?.index ?? source?.default_audio_track ?? thaiTrack?.index ?? source?.tracks?.[0]?.index ?? 0;
  const duration = source?.duration_ms || 0;
  const count = Math.ceil(duration/(length*1000));
  const start = Math.min(piece, Math.max(0,count-1))*length*1000;
  const end = Math.min(start+length*1000, duration);
  const pending = sources.some(s=>s.status==='queued'||s.status==='running');
  const base = projectBase || '/studio/sources/' + source?.id;
  useEffect(()=>{
    if (projectBase) return;
    let alive = true;
    async function read() {
      try { const list = await api<Source[]>('/studio/sources'); if(alive) setSources(list); }
      catch(e) { if(alive) setError(String(e)); }
    }
    void read();
    const timer = pending ? window.setInterval(read, 2400) : undefined;
    return ()=>{alive=false; clearInterval(timer);};
  },[pending, projectBase]);
  useEffect(()=>{
    if (!projectBase) return;
    let alive = true;
    api<Source>(projectBase).then(record=>{if(alive) setProjectSource(record);})
      .catch(e=>{if(alive) setError(e instanceof Error ? e.message : String(e));});
    return ()=>{alive=false;};
  },[projectBase]);
  function choose(id:string) {
    if (source?.id!==id) setCaptionChoice({sid:'',ids:[]});
    setSelected(id); localStorage.setItem('studio:source',id); setPiece(0); setTrackChoice(-1);
  }
  async function add(path:string, body:BodyInit) {
    setBusy(true); setError('');
    try {
      const row = await api<Source>('/studio/sources/'+path,{method:'POST',body});
      setSources(rows=>[row,...rows.filter(s=>s.id!==row.id)]); choose(row.id); setUrl('');
    } catch(e) {setError(String(e));} finally {setBusy(false);}
  }
  function fromFile(e:ChangeEvent<HTMLInputElement>) {
    const asset=e.target.files?.[0]; if (!asset) return;
    const data=new FormData(); data.set('file',asset); e.target.value=''; void add('local',data);
  }
  function fromLink(e:FormEvent) {e.preventDefault(); if(url.trim()) void add('download',JSON.stringify({url:url.trim()}));}
  async function analyze() {
    if(!source) return;
    setBusy(true); setError('');
    try {
      await api(base+'/analyze',{method:'POST',body:JSON.stringify({
        audio_track:track, preprocessing, asr_model:model, draft_provider:draftProvider, diarizer:diar, separation:diar==='manual'?'mix':separator,
        caption_ids:captionChoice.sid===source.id?captionChoice.ids:[],
      })}); await controller.refreshTasks();
    } catch(e) {setError(String(e));} finally {setBusy(false);}
  }
  return <section className="studio">
    <header className="studio-title"><div><h1>{project?.name || '泰语原声工作台'}</h1><p>{project ? '素材与预处理' : '选择原片与参考字幕，逐句听校泰语和说话人。'}</p></div>
      {project ? <div className="button-row"><button onClick={openLibrary}><Icon name="folder"/>打开素材库</button><button onClick={openReview}><Icon name="subtitle"/>{projectDone?'打开字幕审阅':'查看原片与参考字幕'}</button></div>
        : <button onClick={importSubs}><Icon name="subtitle"/>导入已有字幕</button>}</header>
    <section className="studio-panel"><h2><Icon name="folder"/>{project ? '本项目原片' : '视频来源'}</h2>
      {!project && <><form className="studio-link" onSubmit={fromLink}><input aria-label="视频链接" type="url" placeholder="粘贴 YouTube 或 CH3+ 视频链接" value={url} onChange={e=>setUrl(e.target.value)}/><button className="primary" disabled={busy||!url.trim()}><Icon name="download"/>下载</button><button type="button" disabled={busy} onClick={()=>file.current?.click()}><Icon name="upload"/>本地文件</button></form>
      <input type="file" hidden accept="audio/*,video/*,.mkv,.mka,.ts,.webm,.mov,.flac" ref={file} onChange={fromFile}/></>}
      {busy&&<p role="status">正在处理…</p>}
      {project && !source && !error && <p role="status">正在读取本项目原片…</p>}
      {source&&<div className="studio-source">{project ? <strong>{source.name}</strong> : <label>当前素材<select value={source.id} onChange={e=>choose(e.target.value)}>{sources.map(s=><option key={s.id} value={s.id}>{s.title||s.name}</option>)}</select></label>}
        <span>{source.origin} · {states[source.status]}{duration>0?' · '+timecode(duration):''}</span>
        {source.status==='running'&&source.origin==='CH3+'&&<p>如需登录，请在弹出的浏览器完成 CH3+ 登录并播放原片。</p>}
        {source.error&&<p role="alert">{source.error}</p>}</div>}
      {source?.folder&&<p className="fine-print">{project?'原片位置':'保存位置'}　{source.folder}</p>}
      {source?.status==='ready'&&<label>原片音轨<select value={track} onChange={e=>setTrackChoice(+e.target.value)}>{source.tracks?.map(t=><option key={t.index} value={t.index}>#{t.index} · {t.tags?.language||'语言待核'} · {t.tags?.title||t.codec_name} · {t.channels} 声道</option>)}</select></label>}
      {project && source && !thaiTrack && <p className="fine-print">原片没有标注为泰语的音轨。请播放原片，确认所选音轨的实际语言。</p>}
    </section>
    {!project && source?.status==='ready'&&<SourceCaptions key={source.id} sid={source.id} audio={track} onChoice={setCaptionChoice} open={open}/>}
    {project && <section className="studio-panel"><h2><Icon name="subtitle"/>本片参考字幕</h2>
      <p>{project.reference_tracks.length ? '随项目保留，供听校和译后核对。听写使用上方选定的原声音轨。' : '暂无参考轨，可以直接听写原声。'}</p>
      {project.reference_tracks.map(item => <p key={item.track_id}><b>{({th:'泰文', en:'英文', zh:'中文'} as Record<string,string>)[item.language] || item.language}</b> · {item.filename}</p>)}
    </section>}
    <section className="studio-panel"><h2><Icon name="sound"/>音轨与听写</h2>
      {projectDone && <p role="status">字幕稿已保存在本项目，可打开字幕审阅。</p>}
      <fieldset disabled={source?.status!=='ready'||busy||projectRunning||projectDone}><div className="studio-grid">
        <label>听写用音频<select value={preprocessing} onChange={e=>setPreprocessing(e.target.value)}><option value="original">同版原声</option><option value="vocals">BS-RoFormer · 减弱背景音乐</option></select></label>
        <label>泰语听写<select value={model} onChange={e=>setModel(e.target.value)}>
          <option value="whisper_th">{engines.whisper_th} · 整片</option>
          <option value="qwen_audio31">Qwen-Audio 3.1 · 百炼云端</option>
          <option value="typhoon">{engines.typhoon} · 疑句复查</option>
          <optgroup label="备用"><option value="qwen17">{engines.qwen17}</option></optgroup>
        </select></label>
        <label>认人用中文初译<select value={draftProvider} onChange={e=>setDraftProvider(e.target.value)}>
          <DraftModelOptions/>
        </select></label>
        <label>说话人分段<select value={diar} onChange={e=>setDiar(e.target.value)}><option value="nemotron">NVIDIA Nemotron 3</option><option value="sherpa">Pyannote 分段 + 3D-Speaker 聚类</option><option value="manual">人工标记 · 全音轨听写</option></select></label>
        <label>两人抢话<select disabled={diar==='manual'} value={diar==='manual'?'mix':separator} onChange={e=>setSeparator(e.target.value)}><option value="moss">MossFormer2 · 保留 A/B 与原声</option><option value="mix">保留混音</option></select></label></div>
        <div className="studio-run"><span>{project ? '听写结果保存到本项目。' : '模型先给声音编号，姓名在听校时确认。'}{captionChoice.sid===source?.id&&captionChoice.ids.length>0&&`随项目保留 ${captionChoice.ids.length} 条参考轨。`}</span><button className="primary" disabled={!project && captionChoice.sid!==source?.id} onClick={()=>void analyze()}><Icon name="play"/>开始听写与分人</button></div>
      </fieldset>
      {cloudAsr&&<p>开始听写后，工作台会将所选音轨的{preprocessing==='vocals'?'分离人声':'原声'}送到百炼转写泰文。音频暂存在百炼的私有临时存储，48 小时后自动清理。复用下方的 API Key 和地域设置，按你的账户计费。</p>}
      {cloudDraft&&<p>听写完成后将泰文原稿与本期语境整批发送至所选百炼地域，超过模型上限时分批。按你的账户计费。</p>}
      {(cloudAsr||cloudDraft)&&<DraftSettings showModel={!cloudAsr}/>}
      {source?.status==='ready'&&<details className="studio-clips"><summary>导出原音轨或听辨切片</summary><div>
        <a href={'/api'+base+'/audio?track='+track}>保存原音轨</a><label>每片时长<select value={length} onChange={e=>{setLength(+e.target.value);setPiece(0);}}>{[15,30,60,120,180].map(n=><option key={n} value={n}>{n} 秒</option>)}</select></label>
        <label>切片序号<input type="number" min="1" max={count} value={Math.floor(start/(length*1000))+1} onChange={e=>setPiece(Math.max(0,Math.min(count-1,+e.target.value-1)))}/></label>
        <a href={'/api'+base+'/clip?track='+track+'&start_ms='+start+'&end_ms='+end}>保存{source.video?'视频':'音频'}片段 · {timecode(start)} — {timecode(end)}</a>
      </div></details>}
    </section>
    {error&&<div className="banner error" role="alert">{error}</div>}
    <TranscriptionTasks controller={controller} onOpen={open} projectId={projectId}/>
  </section>;
}

export function SpeakerEvidence({segment,pid,assign,names,matched,hideChoices}: {segment:Segment;pid:string;assign:(s:string)=>void;names:string[];matched:string[];hideChoices?:boolean}) {
  const ev=segment.voice_evidence;
  if(!ev) return null;
  const base='/api/studio/projects/'+pid+'/voices/'+ev.start_ms+'/'+ev.end_ms+'/';
  return <div className="speaker-evidence"><strong>说话人核对</strong><p>{ev.candidates.length?'声音编号 '+ev.candidates.join(' / '):'人工分人'}{ev.stem?' · 本句来自分轨 '+ev.stem:''}</p>
    {matched.length>0&&<p>这个声音编号在本片已核为 {matched.join(' / ')}。请回放当前句确认。</p>}
    {ev.flags?.includes('unmatched_speech')&&<p>整轨听写在此处识别到泰语，发言边界仍待确认。</p>}
    {ev.mix_text&&<p>同段混音听写 · {ev.mix_text}</p>}
    {(ev.stem||ev.has_stems)&&<div className="stem-list">{['mix','A','B'].map(s=><label key={s}>{s==='mix'?'原声':'分轨 '+s}<audio controls preload="none" src={base+s}/></label>)}</div>}
    {!hideChoices&&<div className="voice-choices">{Array.from(new Set([...names,'Lena','Miu','画外工作人员','未确认'])).filter(Boolean).map(s=><button type="button" key={s} onClick={()=>assign(s)}>{s}</button>)}</div>}
  </div>;
}
