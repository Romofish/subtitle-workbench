import { useCallback, useEffect, useRef, useState } from 'react';
import { api, Icon, Modal } from './ui';

export type KnowledgeDraftEntry = {
  doc: 'lenamiu' | 'thai-chinese'; kind: 'person' | 'term' | 'lore' | 'slang';
  source: string; target: string; tags: string[]; markdown: string;
};
type Health = { model: string; configured: boolean; audio_seconds: number; region: string };
type Draft = {
  revision: number; entry: KnowledgeDraftEntry; transcript: string;
  research: string; sources: { label: string; url: string }[]; search_requested: boolean;
  related: { id: string; source: string; target: string }[];
};
const category = { person: '人物与小传', term: '固定译名与术语', lore: '作品与背景', slang: '口语与民俗' };
const MAX_AUDIO_SECONDS = 300;

export function KnowledgeIntake({ close, useEntry, useEpisodeTerm }: {
  close: () => void;
  useEntry: (entry: KnowledgeDraftEntry, revision: number) => void;
  useEpisodeTerm?: (entry: { source: string; target: string; note: string }) => void;
}) {
  const [health, setHealth] = useState<Health | null>(null);
  const [text, setText] = useState('');
  const [audio, setAudio] = useState<File | null>(null);
  const [playback, setPlayback] = useState('');
  const [search, setSearch] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [includeResearch, setIncludeResearch] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [recordState, setRecordState] = useState<'idle' | 'opening' | 'recording' | 'stopping'>('idle');
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const timer = useRef<number | null>(null);
  const alive = useRef(false);
  const canRecord = typeof navigator.mediaDevices?.getUserMedia === 'function' && typeof MediaRecorder !== 'undefined';
  const blocked = busy || recordState !== 'idle';
  const canClose = !busy && recordState !== 'recording' && recordState !== 'stopping';
  const closeWhenReady = useCallback(() => { if (canClose) close(); }, [canClose, close]);

  useEffect(() => {
    alive.current = true;
    void api<Health>('/studio/kb/ai').then(result => {
      if (alive.current) setHealth(result);
    }).catch(() => { if (alive.current) setError('无法读取 AI 收录状态，请关闭后重试。'); });
    return () => {
      alive.current = false;
      if (timer.current !== null) window.clearTimeout(timer.current);
      if (recorder.current?.state === 'recording') recorder.current.stop();
      stream.current?.getTracks().forEach(track => track.stop());
    };
  }, []);
  useEffect(() => {
    if (!audio) { setPlayback(''); return; }
    const url = URL.createObjectURL(audio);
    setPlayback(url);
    return () => URL.revokeObjectURL(url);
  }, [audio]);

  function stop() {
    if (recorder.current?.state !== 'recording') return;
    setRecordState('stopping');
    recorder.current.stop();
  }
  async function record() {
    setRecordState('opening');
    setError('');
    try {
      const input = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive.current) {
        input.getTracks().forEach(track => track.stop());
        return;
      }
      stream.current = input;
      const options = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'];
      const mimeType = options.find(option => MediaRecorder.isTypeSupported(option));
      const device = new MediaRecorder(input, mimeType ? { mimeType } : undefined);
      recorder.current = device;
      const chunks: Blob[] = [];
      let failed = false;
      device.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      device.onerror = () => {
        failed = true;
        if (alive.current) setError('录音中断，请重试或上传已有录音。');
      };
      device.onstop = () => {
        if (timer.current !== null) window.clearTimeout(timer.current);
        timer.current = null;
        input.getTracks().forEach(track => track.stop());
        stream.current = null;
        recorder.current = null;
        if (!alive.current) return;
        setRecordState('idle');
        const mime = device.mimeType.split(';')[0];
        const extension = mime.includes('mp4') ? 'm4a' : mime.includes('ogg') ? 'ogg' : 'webm';
        if (!failed && chunks.length) {
          setAudio(new File(chunks, '口述记录.' + extension, { type: mime }));
          setDraft(null);
        } else if (!failed) setError('没有录到声音，请重试。');
      };
      device.start();
      setRecordState('recording');
      timer.current = window.setTimeout(stop, (health?.audio_seconds || MAX_AUDIO_SECONDS) * 1000 - 500);
    } catch {
      stream.current?.getTracks().forEach(track => track.stop());
      stream.current = null;
      setRecordState('idle');
      setError('无法使用麦克风，请检查浏览器权限或上传已有录音。');
    }
  }

  async function generate() {
    const form = new FormData();
    form.set('text', text);
    form.set('search_web', String(search));
    if (audio) form.set('audio', audio);
    setBusy(true);
    setError('');
    setDraft(null);
    try {
      const result = await api<Draft>('/studio/kb/ai/draft', { method: 'POST', body: form });
      setDraft(result);
      setIncludeResearch(false);
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  function handoff() {
    if (!draft) return;
    const references = draft.sources.map(source => '- [' + source.label + '](' + source.url + ')').join('\n');
    const markdown = includeResearch
      ? [draft.entry.markdown, '### 联网补充（待核对）', draft.research, references].filter(Boolean).join('\n\n')
      : draft.entry.markdown;
    useEntry({ ...draft.entry, markdown }, draft.revision);
  }

  return <Modal title="AI 收录" close={closeWhenReady} wide>
    <div className="knowledge-intake">
      <p className="muted">写一句自然语言、录一段口述，或上传声音笔记。先生成可编辑的条目草稿。</p>
      {health && <p className="knowledge-intake-model">百炼 · {health.model}{!health.configured && <> · <a href="/settings">配置千问 Key</a></>}</p>}
      <label className="knowledge-intake-text">文字记录<textarea value={text} rows={4} maxLength={12000} disabled={busy}
        placeholder="例如，这期 Vlog 里提到一家店。泰文店名是……字幕统一这样写……"
        onChange={event => { setText(event.target.value); setDraft(null); }}/></label>
      <div className="knowledge-intake-audio">
        <button type="button" onClick={recordState === 'recording' ? stop : () => void record()}
          disabled={!canRecord || busy || recordState === 'opening' || recordState === 'stopping'}>
          <Icon name="sound" size={15}/>{recordState === 'recording' ? '停止录音' : recordState === 'opening' ? '等待麦克风许可…' : recordState === 'stopping' ? '正在收尾…' : '开始录音'}
        </button>
        <label>添加录音<input type="file" aria-label="添加录音" disabled={blocked} accept=".mp3,.m4a,.wav,.flac,.aac,.ogg,.opus,.webm,.mp4"
          onChange={event => {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (file) { setAudio(file); setDraft(null); setError(''); }
          }}/></label>
      </div>
      {!canRecord && <p className="muted">此浏览器窗口无法录音，可上传已有的录音文件。</p>}
      {recordState === 'recording' && <p role="status">正在录音，最长 5 分钟。</p>}
      {audio && <div className="knowledge-intake-playback"><span>{audio.name}</span>
        {playback && <audio src={playback} controls preload="metadata"/>}
        <button type="button" disabled={blocked} onClick={() => { setAudio(null); setDraft(null); }}>移除录音</button>
      </div>}
      <label className="knowledge-intake-check"><input type="checkbox" checked={search} disabled={busy}
        onChange={event => { setSearch(event.target.checked); setDraft(null); }}/>联网查找出处</label>
      <p className="muted">生成时会把本次填写的文字和附上的录音发给阿里云百炼。联网检索按百炼计费。</p>
      <div className="button-row"><button type="button" className="primary" disabled={blocked || !health?.configured || (!text.trim() && !audio)}
        onClick={() => void generate()}>{busy ? '正在整理…' : '生成草稿'}</button></div>
      {error && <p className="service-feedback error" role="alert">{error}</p>}
      {draft && <section className="knowledge-intake-draft" aria-label="AI 收录草稿">
        <header><div><span>{category[draft.entry.kind]} · {draft.entry.tags.join('、')}</span><h3>{draft.entry.source}</h3></div></header>
        {draft.entry.target && <p>统一写法 · {draft.entry.target}</p>}
        <p className="knowledge-body">{draft.entry.markdown}</p>
        {draft.transcript && <details><summary>核对录音转写</summary><p className="knowledge-body">{draft.transcript}</p></details>}
        {draft.related.length > 0 && <p className="muted">库中可能已有 {draft.related.map(entry => entry.target || entry.source).join('、')}。保存前可先核对。</p>}
        {draft.search_requested && (draft.sources.length ? <section className="knowledge-intake-sources">
          <h4>联网参考</h4>
          {draft.research && <p className="knowledge-body">{draft.research}</p>}
          <ul>{draft.sources.map(source => <li key={source.url}><a className="service-link" href={source.url} target="_blank" rel="noreferrer">{source.label} ↗</a></li>)}</ul>
          <label className="knowledge-intake-check"><input type="checkbox" checked={includeResearch} onChange={event => setIncludeResearch(event.target.checked)}/>带上联网补充和出处</label>
        </section> : <p className="muted">本次没有返回可用搜索出处，草稿保留口述或文字资料。</p>)}
        <div className="button-row">
          <button type="button" className="primary" onClick={handoff}>送到编辑区</button>
          {useEpisodeTerm && draft.entry.kind === 'term' && draft.entry.target && <button type="button" onClick={() => useEpisodeTerm({
            source: draft.entry.source, target: draft.entry.target, note: draft.entry.markdown.replace(/\s+/g, ' ').slice(0, 1000),
          })}>填入本期术语</button>}
        </div>
      </section>}
    </div>
  </Modal>;
}
