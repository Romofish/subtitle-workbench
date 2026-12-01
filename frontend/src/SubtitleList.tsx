import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import type { Segment } from './types';
import { Icon, timecode } from './ui';
import './review-layout.css';

// Station speaker colours from assets/subtitles/speaker-styles-1080p.ass; everyone else stays neutral.
export const BASE_SPEAKERS = ['Lena', 'Miu', 'Lumi', '画外工作人员', '未确认'];
const TONES: Record<string, string> = {lena: 'lena', miu: 'miu', lumi: 'lumi', 露米: 'lumi'};
export function speakerTone(name: string) {
  const key = name.trim().toLowerCase();
  if (TONES[key]) return TONES[key];
  if (!key) return 'empty';
  if (key === '未确认' || key === '未知' || key === '听不清') return 'unconfirmed';
  return 'neutral';
}

/** Hotkey order: station regulars first, then other names used in this project by frequency. */
export function speakerOptions(live: Segment[]) {
  const counts = new Map<string, number>();
  for (const s of live) if (s.speaker.trim()) counts.set(s.speaker.trim(), (counts.get(s.speaker.trim()) || 0) + 1);
  const extra = [...counts.entries()].filter(([n]) => !BASE_SPEAKERS.includes(n)).sort((a, b) => b[1] - a[1]).map(([n]) => n);
  return [...BASE_SPEAKERS, ...extra].slice(0, 9);
}

export function SpeakerChips({options, value, onPick, disabled, label}: {options: string[]; value?: string; onPick: (name: string) => void; disabled?: boolean; label?: string}) {
  return <div className="speaker-chips" role="group" aria-label={label || '说话人'}>
    {options.map((name, i) => <button type="button" key={name} disabled={disabled}
      className={`speaker-chip tone-${speakerTone(name)} ${value === name ? 'active' : ''}`}
      aria-pressed={value === name} title={`${name}（快捷键 ${i + 1}）`} onClick={() => onPick(name)}>
      <kbd>{i + 1}</kbd>{name}</button>)}
  </div>;
}

export type BatchFields = {speaker?: string; addressee?: string; overlap?: boolean; review_status?: 'reviewed' | 'needs_review'};
type FilterTab = [string, string, number];
type Props = {
  live: Segment[]; filtered: Segment[]; tabs: FilterTab[]; filter: string; setFilter: (v: string) => void;
  group: string; setGroup: (v: string) => void;
  search: string; setSearch: (v: string) => void;
  checked: Set<string>; setChecked: (next: Set<string>) => void;
  selectedId: string; playingIds: Set<string>; highlightedId: string;
  select: (sid: string) => void; glossText?: (s: Segment) => string; isStudio: boolean;
  reviewed: number; onReimport: () => void; riskLabels: Record<string, string>;
  speakers: string[]; speakerDrafts: ReadonlyMap<string, string>; busy: boolean;
  applyBatch: (fields: BatchFields, onlyEmpty: boolean) => Promise<boolean>;
  canUndoBatch: boolean; undoBatch: () => void;
};

const statusLabels = {unreviewed: '未审阅', needs_review: '待复核', reviewed: '已审阅'};

export function voiceLabel(s: Segment) {
  const c = s.voice_evidence?.candidates || [];
  return c.length ? c.join(' / ') : '';
}

export function SubtitleList(props: Props) {
  const {live, filtered, checked, setChecked, selectedId, highlightedId, select, busy} = props;
  const listRef = useRef<HTMLDivElement>(null);
  const anchor = useRef<string>('');
  const [follow, setFollow] = useState(() => localStorage.getItem('subtitle:list-follow') !== '0');
  const [onlyEmpty, setOnlyEmpty] = useState(false);
  const [listened, setListened] = useState(false);
  const [customName, setCustomName] = useState('');
  const [addressee, setAddressee] = useState('');
  const indexById = useMemo(() => new Map(live.map((s, i) => [s.segment_id, i])), [live]);

  const groups = useMemo(() => {
    const speakers = new Map<string, number>(); const voices = new Map<string, number>(); let empty = 0, multi = 0;
    for (const s of live) {
      const name = s.speaker.trim();
      if (name) speakers.set(name, (speakers.get(name) || 0) + 1); else empty++;
      // Only single-voice cues join a voice group, so batch naming never touches overlapping speech.
      const c = s.voice_evidence?.candidates || [];
      if (c.length === 1) voices.set(c[0], (voices.get(c[0]) || 0) + 1); else if (c.length > 1) multi++;
    }
    return {speakers: [...speakers.entries()].sort((a, b) => b[1] - a[1]), voices: [...voices.entries()].sort(), empty, multi};
  }, [live]);

  useEffect(() => {
    if (!follow || !highlightedId) return;
    const row = listRef.current?.querySelector<HTMLElement>(`[data-sid="${CSS.escape(highlightedId)}"]`);
    row?.scrollIntoView({block: 'nearest'});
  }, [follow, highlightedId, filtered]);

  function toggle(sid: string, range: boolean) {
    const next = new Set(checked);
    if (range && anchor.current) {
      const a = filtered.findIndex(s => s.segment_id === anchor.current);
      const b = filtered.findIndex(s => s.segment_id === sid);
      if (a >= 0 && b >= 0) {
        const on = !checked.has(sid) || checked.has(anchor.current);
        for (const s of filtered.slice(Math.min(a, b), Math.max(a, b) + 1)) on ? next.add(s.segment_id) : next.delete(s.segment_id);
        setChecked(next); anchor.current = sid; return;
      }
    }
    next.has(sid) ? next.delete(sid) : next.add(sid);
    anchor.current = sid; setChecked(next);
  }
  function onRow(e: ReactMouseEvent, sid: string) {
    if (e.shiftKey || e.ctrlKey || e.metaKey) {e.preventDefault(); toggle(sid, e.shiftKey); return;}
    select(sid);
  }
  async function batch(fields: BatchFields) {
    const ok = await props.applyBatch(listened ? {...fields, review_status: 'reviewed'} : fields, onlyEmpty);
    if (ok) {setCustomName(''); setAddressee('');}
  }
  const allChecked = !!filtered.length && filtered.every(s => checked.has(s.segment_id));
  const checkedVisible = filtered.filter(s => checked.has(s.segment_id)).length;

  return <section className="cue-list-panel panel" aria-label="字幕列表">
    <header className="cue-list-head">
      <div className="cue-list-title"><h2>字幕</h2><span>{props.reviewed} / {live.length} 已审</span>
        <div className="progress-track"><span style={{width: `${live.length ? props.reviewed / live.length * 100 : 0}%`}}/></div>
        <label className="follow-toggle" title="播放时自动滚动到正在播的句子"><input type="checkbox" checked={follow}
          onChange={e => {setFollow(e.target.checked); localStorage.setItem('subtitle:list-follow', e.target.checked ? '1' : '0');}}/>跟随播放</label>
        <button className="icon-button" title="添加同版字幕参考或检查回导" aria-label="外部字幕回导" onClick={props.onReimport}><Icon name="upload" size={16}/></button>
      </div>
      <div className="cue-list-tools">
        <label className="search"><Icon name="search" size={14}/><input value={props.search} onChange={e => props.setSearch(e.target.value)}
          placeholder="搜索原文、译文或人物" aria-label="搜索原文、译文或说话人"/>
          {props.search && <button className="icon-button" onClick={() => props.setSearch('')} aria-label="清空搜索"><Icon name="close" size={12}/></button>}</label>
        <select aria-label="按人物或声音编号筛选" value={props.group} onChange={e => props.setGroup(e.target.value)}>
          <option value="">全部人物</option>
          <option value="speaker:">未填说话人 · {groups.empty}</option>
          {groups.speakers.length > 0 && <optgroup label="已填说话人">{groups.speakers.map(([n, c]) => <option key={n} value={'speaker:' + n}>{n} · {c}</option>)}</optgroup>}
          {groups.voices.length > 0 && <optgroup label="声音编号（单人）">{groups.voices.map(([n, c]) => <option key={n} value={'voice:' + n}>{n} · {c}</option>)}</optgroup>}
          {groups.multi > 0 && <option value="multi:">多个声音重叠 · {groups.multi}</option>}
        </select>
      </div>
      <div className="queue-filters">{props.tabs.map(([key, label, count]) => <button key={key} className={props.filter === key ? 'active' : ''}
        onClick={() => props.setFilter(key)}>{label}<span>{count}</span></button>)}</div>
    </header>

    <div className={`batch-bar ${checked.size ? 'open' : ''}`} aria-live="polite">
      <div className="batch-row">
        <label className="batch-all"><input type="checkbox" aria-label="选择筛选结果全部字幕" checked={allChecked}
          onChange={e => {const next = new Set(checked); for (const s of filtered) e.target.checked ? next.add(s.segment_id) : next.delete(s.segment_id); setChecked(next);}}/>
          {checked.size ? <>已选 <b>{checked.size}</b> 条{checkedVisible !== checked.size && <small>（{checked.size - checkedVisible} 条不在当前筛选中）</small>}</> : `全选当前 ${filtered.length} 条`}</label>
        {checked.size > 0 && <button className="text-button" onClick={() => setChecked(new Set())}>清空选择</button>}
        {props.canUndoBatch && <button className="text-button" disabled={busy} onClick={props.undoBatch}><Icon name="undo" size={13}/>撤销上次批量</button>}
      </div>
      {checked.size > 0 && <>
        <SpeakerChips options={props.speakers} disabled={busy} label="批量设为说话人" onPick={name => void batch({speaker: name})}/>
        <div className="batch-row">
          <form onSubmit={e => {e.preventDefault(); if (customName.trim()) void batch({speaker: customName.trim()});}}>
            <input list="batch-speaker-names" value={customName} maxLength={100} placeholder="其他说话人" onChange={e => setCustomName(e.target.value)}/>
            <datalist id="batch-speaker-names">{groups.speakers.map(([n]) => <option key={n} value={n}/>)}</datalist>
            <button disabled={busy || !customName.trim()}>设为说话人</button></form>
          <form onSubmit={e => {e.preventDefault(); if (addressee.trim()) void batch({addressee: addressee.trim()});}}>
            <input value={addressee} maxLength={100} placeholder="受话人" onChange={e => setAddressee(e.target.value)}/>
            <button disabled={busy || !addressee.trim()}>设为受话人</button></form>
        </div>
        <div className="batch-row">
          <button disabled={busy} onClick={() => void batch({overlap: true})}>标抢话</button>
          <button disabled={busy} onClick={() => void batch({overlap: false})}>取消抢话</button>
          <button disabled={busy} onClick={() => void props.applyBatch({review_status: 'reviewed'}, false)}><Icon name="check" size={13}/>标为已审</button>
          <label title="已有说话人或受话人的字幕保持不变"><input type="checkbox" checked={onlyEmpty} onChange={e => setOnlyEmpty(e.target.checked)}/>只填空白</label>
          <label title="不勾选时，改过说话人的字幕会标为待复核"><input type="checkbox" checked={listened} onChange={e => setListened(e.target.checked)}/>已逐句听过，直接标已审</label>
        </div>
      </>}
    </div>

    <div className="cue-list" ref={listRef} role="listbox" aria-multiselectable="true" aria-label="字幕">
      {filtered.map(s => {
        const index = indexById.get(s.segment_id) ?? 0;
        const gloss = props.glossText?.(s);
        const voice = voiceLabel(s);
        const suggestion = s.speaker ? '' : props.speakerDrafts.get(s.segment_id);
        const risk = s.risk_flags.filter(r => r !== 'missing_translation');
        return <div key={s.segment_id} data-sid={s.segment_id} role="option" aria-selected={selectedId === s.segment_id} tabIndex={0}
          className={['cue-row', selectedId === s.segment_id ? 'selected' : '', props.playingIds.has(s.segment_id) ? 'at-playhead' : '', checked.has(s.segment_id) ? 'checked' : ''].filter(Boolean).join(' ')}
          onClick={e => onRow(e, s.segment_id)}
          onKeyDown={e => {if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {e.preventDefault(); select(s.segment_id);}}}>
          <input type="checkbox" aria-label={`选择字幕 ${index + 1}`} checked={checked.has(s.segment_id)}
            onClick={e => {e.stopPropagation(); e.preventDefault(); toggle(s.segment_id, e.shiftKey);}} onChange={() => {}}/>
          <div className="cue-row-time"><b>{String(index + 1).padStart(3, '0')}</b><span>{timecode(s.start_ms).slice(3)}</span></div>
          <div className="cue-row-body">
            <div className="cue-row-meta">
              <span className={`speaker-tag tone-${speakerTone(s.speaker)}`}>{s.speaker || suggestion || (props.isStudio ? '待辨认' : '未标人')}</span>
              {voice && !suggestion && <span className="voice-tag" title="声音编号">{voice}</span>}
              {s.addressee && <span>对 {s.addressee}</span>}
              {s.overlap && <span className="flag">抢话</span>}{s.unclear && <span className="flag">听不清</span>}
              {s.special_review && <span className="flag">特别审查</span>}
            </div>
            <div className="cue-row-source">{s.source_text}</div>
            {(s.zh_text || gloss) && <div className="cue-row-zh">{s.zh_text || gloss}</div>}
          </div>
          <div className="cue-row-status"><span className={`status ${s.review_status}`} title={statusLabels[s.review_status]}><i/></span>
            {risk.length > 0 && <span className="risk-note" title={risk.map(r => props.riskLabels[r] || r).join(' · ')}><Icon name="alert" size={11}/></span>}</div>
        </div>;
      })}
      {!filtered.length && <div className="small-empty">没有符合条件的字幕<button className="text-button" onClick={() => {props.setSearch(''); props.setFilter('all'); props.setGroup('');}}>清除筛选</button></div>}
    </div>
    <footer className="cue-list-foot"><span>显示 {filtered.length} / {live.length} 条</span>
      <span><kbd>Shift</kbd>/<kbd>Ctrl</kbd>+点击 多选 · <kbd>1</kbd>–<kbd>9</kbd> 设说话人</span></footer>
  </section>;
}
