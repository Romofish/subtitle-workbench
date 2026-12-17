import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { api, Icon, timecode } from './ui';
import './voice-studio.css';

type Engine = {
  ready: boolean; model: string; gpu: string; free_mb: number | null; total_mb: number | null;
  busy: boolean; reason: string;
};
type Sample = {
  id: string; performer: string; tone: string; source_name: string; start_ms: number; end_ms: number;
};
type Take = {source: File; result: Blob; reference: string; steps: number; created: number};
const path = '/studio/voice-creation';
const extensions = ['.wav', '.mp3', '.m4a', '.flac', '.ogg', '.oga', '.opus', '.aac', '.webm'];

export function VoiceStudioIcon() {
  return <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="2" strokeLinecap="round">
    <path d="M2 10v4m4-8v12m4-16v20m4-14v8m4-11v14m4-10v6"/>
  </svg>;
}

function useAudioUrl(blob?: Blob) {
  const [preview, setPreview] = useState<{blob: Blob; url: string}>();
  useEffect(() => {
    if (!blob) {setPreview(undefined); return;}
    const url = URL.createObjectURL(blob);
    setPreview({blob, url});
    return () => URL.revokeObjectURL(url);
  }, [blob]);
  return preview?.blob === blob ? preview?.url : undefined;
}

function Recording({file, label, min, onChange}: {
  file?: File; label: string; min: number; onChange: (file?: File) => void;
}) {
  const url = useAudioUrl(file);
  const [error, setError] = useState('');
  const [previewError, setPreviewError] = useState(false);
  function select(next: File) {
    const issue = next.size > 20 * 1024 * 1024 ? '文件超过 20 MiB，请先截取一段对白。'
      : !next.size ? '录音文件为空，请重新选择。'
      : !extensions.some(ext => next.name.toLowerCase().endsWith(ext)) ? '格式不支持，请选择下方列出的音频格式。' : '';
    setError(issue); setPreviewError(false);
    onChange(issue ? undefined : next);
  }
  return <div className="vc-recording">
    <label className={'vc-file' + (file ? ' has-file' : '')}>
      <input aria-label={label} type="file" accept={extensions.join(',')} onChange={e => {
        const next = e.target.files?.[0];
        if (next) select(next);
        e.target.value = '';
      }}/>
      <Icon name={file ? 'sound' : 'upload'} size={20}/>
      <strong>{file ? file.name : '选择或拖入' + label}</strong>
      <small>{file ? '点此更换录音' : min + '–30 秒 · 最多 20 MiB'}</small>
    </label>
    {error && <p role="alert">{error}</p>}
    {url && <audio key={url} controls preload="metadata" aria-label={'试听' + label} src={url}
      onError={() => setPreviewError(true)}/>}
    {file && previewError && <p>浏览器无法试听，请检查音频或改用 WAV。</p>}
  </div>;
}

function Result({take}: {take: Take}) {
  const original = useAudioUrl(take.source);
  const converted = useAudioUrl(take.result);
  const audio = useRef<HTMLAudioElement>(null);
  const [part, setPart] = useState<'source' | 'result'>('result');
  const [error, setError] = useState('');
  const pending = useRef<{time: number; playing: boolean} | null>(null);
  function switchPart(next: typeof part) {
    if (next === part) return;
    const player = audio.current;
    if (player && !pending.current) {
      pending.current = {time: player.currentTime, playing: !player.paused};
      player.pause();
    }
    setPart(next); setError('');
  }
  return <section className="vc-result panel" aria-label="换声结果">
    <div className="vc-heading">
      <div><h2>试听对比</h2>
        <p>{take.source.name} · {take.reference} · {take.steps} 步</p></div>
      {converted && <a href={converted} download={take.source.name.replace(/\.[^.]+$/, '') + '-AI合成配音.wav'}>
        <Icon name="download" size={16}/>下载 WAV</a>}
    </div>
    <div className="vc-listen">
      <div className="vc-switch" role="group" aria-label="切换试听">
        <button type="button" aria-pressed={part === 'source'} onClick={() => switchPart('source')}>原声</button>
        <button type="button" aria-pressed={part === 'result'} onClick={() => switchPart('result')}>合成配音</button>
      </div>
      <audio controls preload="metadata" ref={audio} src={part === 'source' ? original : converted}
        aria-label={part === 'source' ? '对比原声' : '试听合成配音'} onLoadedMetadata={e => {
          const state = pending.current;
          if (!state) return;
          pending.current = null;
          const player = e.currentTarget;
          player.currentTime = state.time < player.duration ? state.time : 0;
          if (state.playing) void player.play().catch(() => {});
        }} onError={() => {pending.current = null; setError('此段音频无法在浏览器中播放。');}}/>
    </div>
    {error && <p role="alert">{error}</p>}
    <p>切换原声和合成配音可对比同一位置。离开页面前请下载需要保留的音频。</p>
  </section>;
}

export function VoiceStudio() {
  const [engine, setEngine] = useState<Engine>();
  const [engineError, setEngineError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [samples, setSamples] = useState<Sample[]>();
  const [libraryError, setLibraryError] = useState('');
  const [mode, setMode] = useState<'library' | 'upload'>('library');
  const [performer, setPerformer] = useState('');
  const [sampleId, setSampleId] = useState('');
  const [source, setSource] = useState<File>();
  const [reference, setReference] = useState<File>();
  const [steps, setSteps] = useState(10);
  const [authorized, setAuthorized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState('');
  const [take, setTake] = useState<Take>();
  const conversion = useRef<AbortController | null>(null);
  const playing = useRef<HTMLAudioElement | null>(null);
  const sample = samples?.find(s => s.id === sampleId && s.performer === performer);
  const hasInput = !!source && !!(mode === 'library' ? sample : reference);
  const canRun = hasInput && authorized && engine?.ready && !engine.busy && !busy;

  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setEngineError(''); setEngine(undefined);
    api<Engine>(path + '/status', {signal}).then(status => {
      if (!signal.aborted) setEngine(status);
    }).catch(e => {if (!signal.aborted) setEngineError(e.message);});
    return () => controller.abort();
  }, [refresh]);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    api<Sample[]>('/studio/voice-samples', {signal}).then(rows => {
      if (!signal.aborted) setSamples(rows);
    }).catch(e => {if (!signal.aborted) setLibraryError(e.message);});
    return () => controller.abort();
  }, []);
  useEffect(() => () => conversion.current?.abort(), []);

  function inputChanged() {
    setAuthorized(false); setIssue('');
    playing.current?.pause();
  }
  async function convert(e: FormEvent) {
    e.preventDefault();
    if (!source || !canRun || conversion.current) return;
    const form = new FormData();
    form.append('source', source);
    let target: string;
    if (mode === 'library' && sample) {
      form.append('sample_id', sample.id);
      target = sample.performer + ' · ' + (sample.tone || timecode(sample.start_ms));
    } else if (mode === 'upload' && reference) {
      form.append('reference', reference);
      target = reference.name;
    } else return;
    form.append('steps', String(steps));
    form.append('authorized', String(authorized));
    const controller = new AbortController();
    conversion.current = controller;
    setBusy(true); setIssue(''); playing.current?.pause();
    try {
      const response = await fetch('/api' + path + '/convert', {
        method: 'POST', body: form, signal: controller.signal, redirect: 'error',
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === 'string' ? error.detail : '换声失败，请检查录音格式、时长和本机状态。');
      }
      const result = await response.blob();
      if (!result.size || !result.type.startsWith('audio/')) throw new Error('未收到有效的 WAV 音频，请检查本地服务。');
      if (!controller.signal.aborted) setTake({source, result, steps, reference: target, created: Date.now()});
    } catch (err) {
      if (!controller.signal.aborted) setIssue(err instanceof Error ? err.message : String(err));
    } finally {
      conversion.current = null;
      if (!controller.signal.aborted) {setBusy(false); setAuthorized(false); setRefresh(n => n + 1);}
    }
  }

  const status = busy ? '正在换声' : engineError ? '状态读取失败' : !engine ? '检查中'
    : engine.busy ? '设备忙' : engine.ready ? '本机就绪' : '尚未就绪';
  return <section className="voice-studio" onPlayCapture={e => {
    if (!(e.target instanceof HTMLAudioElement)) return;
    if (playing.current !== e.target) playing.current?.pause();
    playing.current = e.target;
  }}>
    <header className="vc-heading">
      <div><h1>声音创作中心</h1><p>用参考音色为你的对白换声。录音在本机处理，仅限非音乐对白。</p></div>
    </header>
    <div className="vc-engine panel">
      <strong><VoiceStudioIcon/>{engine?.model || 'Seed-VC'}</strong>
      <span role="status" className={engine?.ready && !engine.busy && !busy ? 'vc-ready' : ''}>{status}</span>
      {engine?.gpu && <span>{engine.gpu}</span>}
      {engine && engine.free_mb != null && engine.total_mb != null &&
        <span>空闲显存 {(engine.free_mb / 1024).toFixed(1)} / {(engine.total_mb / 1024).toFixed(1)} GiB</span>}
      <button type="button" className="text-button" disabled={busy} onClick={() => setRefresh(n => n + 1)}>
        <Icon name="refresh" size={14}/>刷新状态</button>
      {engineError && <p role="alert">{engineError}</p>}
      {engine?.reason && <p>{engine.reason}</p>}
    </div>
    <form className="vc-workspace panel" onSubmit={convert}>
      <fieldset disabled={busy} className="vc-inputs">
        <section>
          <h2>对白录音</h2>
          <p>选择有权使用的单人对白，尽量避开配乐和环境杂音。</p>
          <Recording file={source} label="对白录音" min={1} onChange={file => {inputChanged(); setSource(file);}}/>
          <p className="vc-formats">支持 WAV、MP3、M4A、FLAC、OGG、OGA、Opus、AAC 和 WebM。</p>
        </section>
        <section>
          <h2>参考音色</h2>
          <p>每次使用一段清晰的原声，超过 25 秒时仅取前 25 秒。</p>
          <div className="vc-switch" role="group" aria-label="选择参考来源">
            <button type="button" aria-pressed={mode === 'library'} onClick={() => {inputChanged(); setMode('library');}}>声音样本库</button>
            <button type="button" aria-pressed={mode === 'upload'} onClick={() => {inputChanged(); setMode('upload');}}>上传参考音</button>
          </div>
          {mode === 'upload' ? <Recording file={reference} label="参考音" min={2}
            onChange={file => {inputChanged(); setReference(file);}}/>
            : libraryError ? <p role="alert">{libraryError} 可改用上传参考音。</p>
            : !samples ? <p role="status">正在读取样本库…</p>
            : !samples.length ? <p>样本库为空。可上传参考音，或先到「说话人与声音」登记原声。</p>
            : <>
              <label>发声者<select value={performer} onChange={e => {
                inputChanged(); setPerformer(e.target.value); setSampleId('');
              }}>
                <option value="">请选择发声者</option>
                {[...new Set(samples.map(s => s.performer))].map(name => <option key={name}>{name}</option>)}
              </select></label>
              <label>语气与样本<select value={sampleId} disabled={!performer} onChange={e => {
                inputChanged(); setSampleId(e.target.value);
              }}>
                <option value="">请选择一段已授权的声音样本</option>
                {samples.filter(s => s.performer === performer).map(s => <option key={s.id} value={s.id}>
                  {s.tone || '未标语气'} · {timecode(s.start_ms)} · {((s.end_ms-s.start_ms)/1000).toFixed(1)} 秒
                </option>)}
              </select></label>
              {sample && <>
                <p>{sample.source_name}</p>
                <audio aria-label="试听登记样本" controls preload="none" src={'/api/studio/voice-samples/' + sample.id + '/audio'}/>
              </>}
            </>}
        </section>
      </fieldset>
      <div className="vc-action">
        <label className="vc-authorization">
          <input type="checkbox" checked={authorized} required disabled={busy || !hasInput}
            onChange={e => setAuthorized(e.target.checked)}/>
          <span>我有权使用这段对白，并已获参考声音的合成配音授权，仅用于非音乐对白。<small>分享时请标明 AI 合成配音。</small></span>
        </label>
        <label>推理步数<select value={steps} disabled={busy} onChange={e => setSteps(Number(e.target.value))}>
          <option value="10">10 · 快速</option><option value="20">20 · 标准</option><option value="30">30 · 较慢</option>
        </select></label>
        <button className="primary large" type="submit" disabled={!canRun}>
          {busy ? <><span className="spinner small"/>正在换声…</> : <><VoiceStudioIcon/>开始换声</>}
        </button>
      </div>
      {issue && <p className="vc-error" role="alert">{issue}</p>}
      {busy && <p className="vc-progress" role="status">正在本机处理，请保持此页面打开。</p>}
    </form>
    {take && <Result key={take.created} take={take}/>}
  </section>;
}
