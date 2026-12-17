import { useEffect, useMemo, useRef, useState } from 'react';
import { speakerTone } from './SubtitleList';
import type { Segment } from './types';
import { api, Icon, timecode } from './ui';
import { auditLabels, auditPages } from './voice-audit';
import type { AuditPage, AuditRow, AuditStatus } from './voice-audit';

type Props = {
  pid: string; documentRevision: number; libraryVersion: number; dirty: boolean;
  selected: string; disabled: boolean; segments?: Segment[];
  selectCue: (sid: string) => void;
};
type Report = {rows: AuditRow[]; total: number; stopped: boolean; documentRevision: number; libraryVersion: number};
const statuses = Object.keys(auditLabels) as AuditStatus[];
const pageSize = 6;

function VoiceComparison({row}: {row: AuditRow}) {
  return <>
    <p>已标 {row.speaker || '空白'}{row.candidate && row.status !== 'match' && <>
      {' · 候选 '}<span className={'speaker-tag tone-' + speakerTone(row.candidate)}>{row.candidate}</span>
    </>}</p>
    {row.reason && <p>{row.reason}</p>}
    {row.sample_id && row.candidate && <label className="voice-reference">参考原声 · {row.candidate}{row.sample_tone && ' · ' + row.sample_tone}
      <audio aria-label={'试听 ' + row.candidate + ' 的参考原声'} preload="none" controls
        src={'/api/studio/voice-samples/' + row.sample_id + '/audio'}/>
    </label>}
    {row.scores.length > 0 && <details><summary>双模型分数</summary>
      {row.scores.map(s => <p key={s.model}>{s.model} · {s.name}<br/>
        相似度 {s.score.toFixed(3)}，领先 {s.margin.toFixed(3)}</p>)}
      <small>相似度不能直接换算成正确率。</small>
    </details>}
  </>;
}

function Findings({report, stale, selected, disabled, segments, selectCue}:
  Pick<Props, 'selected' | 'disabled' | 'segments' | 'selectCue'> & {report: Report; stale: boolean}) {
  const {rows, total, stopped} = report;
  const groups = useMemo(() => new Map(statuses.map(key => [key, rows.filter(r => r.status === key)])), [rows]);
  const current = useMemo(() => stale && segments
    ? new Map(segments.filter(c => !c.deleted && (c.kind || 'dialogue') === 'dialogue').map(c => [c.segment_id, c.start_ms]))
    : null, [stale, segments]);
  const [filter, setFilter] = useState(() => statuses.find(key => groups.get(key)?.length) || 'conflict');
  const [offset, setOffset] = useState(0);
  const filtered = groups.get(filter) || [];
  if (!rows.length) return <p role="status">{stopped ? '已停止，尚无已完成的批次。' : '没有可复核的对白。'}</p>;
  return <>
    {stale ? <p role="status" className="voice-stale">上次结果已过期。保留分组供定位，重新复核后显示建议。</p>
      : <p role="status">{stopped ? '已停止，已核查' : '已完成'} {rows.length} / {total} 句，姓名冲突 {groups.get('conflict')?.length} 句。</p>}
    <select aria-label="筛选复核结果" value={filter} onChange={e => {
      setFilter(e.target.value as AuditStatus); setOffset(0);
    }}>
      {statuses.map(key => <option key={key} value={key} disabled={!groups.get(key)?.length}>
        {auditLabels[key]}（{groups.get(key)?.length}）
      </option>)}
    </select>
    {filter === 'timing' && <p>短句和叠话容易错位，可在播放器把前后余量调至 2 秒。</p>}
    {filtered.slice(offset, offset + pageSize).map(row =>
      <article key={row.sid} aria-current={selected === row.sid ? 'true' : undefined}>
        {current && !current.has(row.sid) ? <p>{timecode(row.start_ms)} · 原句已移除</p> :
          <button type="button" className="text-button" disabled={disabled} onClick={() => selectCue(row.sid)}>
            <Icon name="play" size={13}/>定位 {timecode(current?.get(row.sid) ?? row.start_ms)}
          </button>}
        {!stale && <VoiceComparison row={row}/>}
      </article>)}
    {filtered.length > pageSize && <div className="voice-pagination">
      <button type="button" disabled={!offset} onClick={() => setOffset(offset - pageSize)}>上一页</button>
      <span>{offset / pageSize + 1} / {Math.ceil(filtered.length / pageSize)}</span>
      <button type="button" disabled={offset + pageSize >= filtered.length} onClick={() => setOffset(offset + pageSize)}>下一页</button>
    </div>}
  </>;
}

export function VoiceAudit({pid, documentRevision, libraryVersion, dirty, selected, disabled, segments, selectCue}: Props) {
  const active = useRef<AbortController | null>(null);
  const [progress, setProgress] = useState<{count: number; total?: number}>();
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState('');
  useEffect(() => () => {
    active.current?.abort();
    active.current = null;
  }, []);
  useEffect(() => {
    active.current?.abort();
    setError('');
  }, [documentRevision, libraryVersion, dirty]);

  async function start() {
    if (active.current || disabled) return;
    const controller = new AbortController();
    active.current = controller;
    const {signal} = controller;
    const rows: AuditRow[] = [];
    let total = 0;
    setError(''); setReport(undefined); setProgress({count: 0});
    try {
      const pages = auditPages(documentRevision, signal, body =>
        api<AuditPage>('/studio/projects/' + pid + '/voice-audit', {
          method: 'POST', signal, body: JSON.stringify(body),
        }));
      for await (const page of pages) {
        if (signal.aborted) break;
        total = page.total;
        rows.push(...page.rows);
        setProgress({count: rows.length, total});
      }
      if (!signal.aborted) setReport({rows, total, stopped: false, documentRevision, libraryVersion});
    } catch (e) {
      if (!signal.aborted) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (active.current === controller) {
        if (signal.aborted) setReport({rows, total, stopped: true, documentRevision, libraryVersion});
        active.current = null;
        setProgress(undefined);
      }
    }
  }
  return <div className="voice-audit">
    <p>{dirty ? '请等待当前字幕保存后再复核。' : '用其他原片中至少两人的登记样本比对。只提示疑点，保留已有标注。'}</p>
    {progress ? <div className="voice-progress" role="status">
      <progress aria-label="声纹复核进度" max={progress.total || 1}
        value={progress.total ? progress.count : undefined}/>
      <span>{progress.total ? `已核查 ${progress.count} / ${progress.total} 句` : '正在比对声音…'}</span>
      <button type="button" onClick={() => active.current?.abort()}>停止</button>
    </div> : <button type="button" disabled={disabled} onClick={() => void start()}>
      <Icon name="sound" size={15}/>{report || error ? '重新复核' : '开始双模型复核'}
    </button>}
    {error && <p role="alert">{error}</p>}
    {report && <Findings report={report} selected={selected} disabled={disabled} segments={segments} selectCue={selectCue}
      stale={dirty || documentRevision !== report.documentRevision || libraryVersion !== report.libraryVersion}/>}
  </div>;
}
