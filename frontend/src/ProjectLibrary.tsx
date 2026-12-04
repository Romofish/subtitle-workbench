import { useCallback, useEffect, useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import type { ProjectSummary, ReferenceTrack, Segment } from './types';
import { api, Icon, Modal, timecode } from './ui';
import './project-library.css';

const PAGE_SIZE = 40;
const PLATFORM_LABELS = ['YouTube', 'CH3+', '本地', '其他项目'];
const LANGUAGE_NAMES: Record<string, string> = { th: '泰文', en: '英文', zh: '中文', unknown: '语言待确认' };
const languageName = (code: string) => LANGUAGE_NAMES[code.split('-')[0]] || code.toUpperCase();
const sourceName = (project: ProjectSummary) => project.archive_source?.platform || '其他项目';
const programmeDate = (project: ProjectSummary) => project.archive_source ? project.archive_source.date : project.created_at?.slice(0, 10);
const messageOf = (error: unknown) => error instanceof Error ? error.message : String(error);

function archiveFolder(project: ProjectSummary) {
  const archive = project.archive_source;
  if (!archive) return '';
  if (archive.folder) return archive.folder.replaceAll('\\', '/');
  const pieces = project.media?.path?.replaceAll('\\', '/').split('/') || [];
  pieces.pop();
  // Projects imported before the folder was saved usually live inside a dated episode folder.
  if (pieces.length > 1 && /^\d{4}-\d{2}-\d{2}(?:[_ .–-]|$)/.test(pieces.at(-1) || '')) pieces.pop();
  return pieces.join('/') || archive.platform;
}

export function ProjectSidebar({ projects, active, busy, open }: {
  projects: ProjectSummary[]; active?: string; busy: boolean; open: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const folders = new Map<string, ProjectSummary[]>();
  const loose: ProjectSummary[] = [];
  for (const project of projects) {
    if (project.removed_at) continue;
    const folder = archiveFolder(project);
    if (!folder) loose.push(project);
    else {
      if (!folders.has(folder)) folders.set(folder, []);
      folders.get(folder)!.push(project);
    }
  }
  const activeFolder = Array.from(folders).find(([, list]) => list.some(project => project.project_id === active))?.[0];
  useEffect(() => {
    if (activeFolder) setExpanded(previous => ({ ...previous, [activeFolder]: true }));
  }, [activeFolder, active]);

  function row(project: ProjectSummary, dated: boolean) {
    const current = active === project.project_id;
    return <button key={project.project_id} title={project.name} aria-current={current?'page':undefined}
      className={`project-item ${current?'active':''}`} disabled={busy} onClick={() => open(project.project_id)}>
      <Icon name="subtitle" size={15}/><span>{project.name}<small>{dated && project.archive_source?.date &&
        <time dateTime={project.archive_source.date}>{project.archive_source.date} · </time>}
        {project.segment_count ? `${project.reviewed_count} / ${project.segment_count} 已审阅`
          : dated ? '待预处理' : project.reference_count ? `${project.reference_count} 条参考轨` : '暂无字幕'}</small></span>
      {current && <i/>}
    </button>;
  }

  return <nav className="project-nav" aria-label="项目目录">
    {[...folders].map(([folder, entries], index) => {
      const show = expanded[folder] ?? (activeFolder ? activeFolder === folder : index === 0);
      const name = folder.split('/').filter(Boolean).at(-1) || folder;
      const ordered = [...entries].sort((a, b) => {
        const dateA = a.archive_source?.date || '9999', dateB = b.archive_source?.date || '9999';
        return dateA.localeCompare(dateB) || a.name.localeCompare(b.name, undefined, { numeric: true });
      });
      return <section key={folder} className="sidebar-folder">
        <button className="sidebar-folder-toggle" title={folder} aria-expanded={show}
          onClick={() => setExpanded(previous => ({ ...previous, [folder]: !show }))}>
          <Icon name="chevron" size={13}/><Icon name="folder" size={15}/><span>{name}</span><small>{entries.length}</small>
        </button>
        {show && <div className="sidebar-folder-items">{ordered.map(project => row(project, true))}</div>}
      </section>;
    })}
    {loose.map(project => row(project, false))}
    {!folders.size && !loose.length && <p className="sidebar-empty">暂无项目</p>}
  </nav>;
}

type Props = {
  projects: ProjectSummary[];
  busy: boolean;
  open: (id: string) => void;
  importFolder: () => void;
  updated: (removedId?: string) => Promise<void>;
};

export function ProjectLibrary({ projects, busy, open, importFolder, updated }: Props) {
  const [query, setQuery] = useState('');
  const [platform, setPlatform] = useState('');
  const [order, setOrder] = useState('newest');
  const [removed, setRemoved] = useState(false);
  const [page, setPage] = useState(0);
  const [target, setTarget] = useState<ProjectSummary | null>(null);
  const [permanent, setPermanent] = useState(false);
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  const close = useCallback(() => { if (!pending) { setTarget(null); setError(''); } }, [pending]);
  const removedCount = projects.filter(project => project.removed_at).length;
  const dateOf = useCallback((project: ProjectSummary) => order === 'updated'
    ? project.updated_at.slice(0, 10) : programmeDate(project), [order]);
  const matches = useMemo(() => {
    const words = query.normalize('NFC').trim().toLowerCase().split(/\s+/).filter(Boolean);
    return projects.filter(project => {
      if (Boolean(project.removed_at) !== removed || (platform && sourceName(project) !== platform)) return false;
      const lookup = [project.name, sourceName(project), programmeDate(project), project.media?.filename]
        .join(' ').normalize('NFC').toLowerCase();
      return words.every(word => lookup.includes(word));
    }).sort((a, b) => {
      if (order === 'updated') return b.updated_at.localeCompare(a.updated_at);
      const aDate = dateOf(a);
      const bDate = dateOf(b);
      if (aDate && bDate && aDate !== bDate) return order === 'oldest' ? aDate.localeCompare(bDate) : bDate.localeCompare(aDate);
      return Number(!aDate) - Number(!bDate) || a.name.localeCompare(b.name, undefined, { numeric: true });
    });
  }, [dateOf, order, platform, projects, query, removed]);
  const pages = Math.max(1, Math.ceil(matches.length / PAGE_SIZE));
  const currentPage = Math.min(page, pages - 1);
  const groups = new Map<string, ProjectSummary[]>();
  for (const project of matches.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)) {
    const month = dateOf(project)?.slice(0, 7) || '';
    const entries = groups.get(month) || [];
    entries.push(project);
    groups.set(month, entries);
  }

  function confirmRemoval(project: ProjectSummary) {
    setError('');
    setPermanent(Boolean(project.removed_at));
    setTarget(project);
  }

  async function changeVisibility(project: ProjectSummary, action: 'remove' | 'restore' | 'delete') {
    setPending(true);
    setFeedback('');
    setError('');
    try {
      const path = '/projects/' + project.project_id;
      const deletion = action === 'delete'
        ? await api<{ cleanup_pending: boolean }>(path, { method: 'DELETE' })
        : await api<void>(path + '/visibility', { method: 'PUT', body: JSON.stringify({ removed: action === 'remove' }) });
      setTarget(null);
      await updated(action === 'restore' ? undefined : project.project_id);
      setFeedback(deletion?.cleanup_pending ? '项目已移除，可以重新导入。仍被占用的文件将在工作台下次启动时重试清理。'
        : action === 'delete' ? '项目已彻底移除。可从原始下载文件夹重新导入。'
        : action === 'remove' ? '项目已移除，可在「已移除」中恢复。' : '项目已恢复到列表。');
    } catch (error) {
      setError(messageOf(error));
    } finally {
      setPending(false);
    }
  }

  return <section className="project-library">
    <header className="library-heading">
      <h1>项目库</h1>
      <button className="primary" onClick={importFolder} disabled={busy || pending}><Icon name="folder"/>导入文件夹</button>
    </header>
    <div className="library-tabs">
      <button aria-pressed={!removed} onClick={() => { setRemoved(false); setPage(0); }}>工作项目 <span>{projects.length - removedCount}</span></button>
      <button aria-pressed={removed} onClick={() => { setRemoved(true); setPage(0); }}>已移除 <span>{removedCount}</span></button>
    </div>
    <div className="library-filters">
      <label className="search library-search">
        <Icon name="search" size={16}/>
        <input type="search" aria-label="搜索项目" placeholder="搜索项目名、日期或文件名" value={query} onChange={event => { setQuery(event.target.value); setPage(0); }}/>
      </label>
      <select aria-label="按平台筛选" value={platform} onChange={event => { setPlatform(event.target.value); setPage(0); }}>
        <option value="">全部来源</option>
        {PLATFORM_LABELS.map(label => <option key={label}>{label}</option>)}
      </select>
      <select aria-label="项目排序" value={order} onChange={event => { setOrder(event.target.value); setPage(0); }}>
        <option value="newest">按日期从新到旧</option>
        <option value="oldest">按日期从旧到新</option>
        <option value="updated">最近更新</option>
      </select>
    </div>
    {feedback && <p className="library-feedback" role="status">{feedback}</p>}
    {error && !target && <p className="library-feedback library-error" role="alert">{error}</p>}
    <div className="panel library-list">
      {Array.from(groups, ([month, entries]) => <section key={month} className="library-month">
        <h2>{month ? month.replace(/^(\d{4})-(\d{2})$/, '$1 年 $2 月') : '日期未知'}</h2>
        <ul>{entries.map(project => <li key={project.project_id} className="library-row">
          <time dateTime={dateOf(project) || undefined}>{dateOf(project) || '—'}</time>
          <div className="library-title">
            {removed ? <strong>{project.name}</strong> : <button onClick={() => open(project.project_id)} disabled={busy || pending}>{project.name}</button>}
            <span>{sourceName(project)}{project.media && <> · {project.media.filename}</>}</span>
          </div>
          <div className="library-progress">
            {project.segment_count > 0 ? <span>{project.reviewed_count} / {project.segment_count} 已审阅</span>
              : <span>{project.reference_count ? project.reference_count + ' 条参考轨' : '暂无字幕'}</span>}
          </div>
          <div className="library-row-actions">
            {removed && <button onClick={() => void changeVisibility(project, 'restore')}
              aria-label={'恢复 ' + project.name} disabled={pending || busy}>恢复</button>}
            <button onClick={() => confirmRemoval(project)} aria-label={(removed ? '彻底移除 ' : '移除 ') + project.name}
              disabled={pending || busy}>{removed ? '彻底移除' : '移除'}</button>
          </div>
        </li>)}</ul>
      </section>)}
      {!matches.length && <p className="library-empty">{query || platform ? '没有符合搜索条件的项目。' : removed ? '暂无已移除项目。' : '暂无项目。导入 YouTube 或 CH3+ 下载文件夹即可开始。'}</p>}
    </div>
    <footer className="library-footer">
      <span>共 {matches.length} 个项目</span>
      {pages > 1 && <div className="pagination">
        <button className="icon-button" aria-label="上一页项目" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}><Icon name="prev" size={14}/></button>
        <span>{currentPage + 1} / {pages}</span>
        <button className="icon-button" aria-label="下一页项目" disabled={currentPage + 1 === pages} onClick={() => setPage(currentPage + 1)}><Icon name="chevron" size={14}/></button>
      </div>}
    </footer>
    {target && <Modal title={target.removed_at ? '彻底移除项目' : '移除项目'} close={close}>
      <div className="library-confirm">
        <p>「{target.name}」</p>
        {!target.removed_at && <fieldset className="library-removal-options" aria-label="移除方式" disabled={pending}>
          <label><input type="radio" name="project-removal" checked={!permanent} onChange={() => setPermanent(false)}/>
            <span><strong>移出列表</strong><small>保留项目数据，可在「已移除」中恢复。</small></span></label>
          <label><input type="radio" name="project-removal" checked={permanent} onChange={() => setPermanent(true)}/>
            <span><strong>彻底移除</strong><small>清理处理数据，之后可重新导入原始下载文件夹。</small></span></label>
        </fieldset>}
        {permanent && <p className="library-error">永久删除工作台里的字幕、审阅记录、转写、分轨、项目缓存和可核实的未修改交接包。原始下载文件、素材库原片和手修文件会保留。此操作无法撤销。</p>}
        {error && <p className="library-error" role="alert">{error}</p>}
        <div className="modal-actions"><button onClick={close} disabled={pending}>取消</button>
          <button className={permanent ? 'library-delete' : 'primary'} onClick={() => void changeVisibility(target, permanent ? 'delete' : 'remove')}
            disabled={pending}>{pending ? '正在移除…' : permanent ? '确认彻底移除' : '确认移出列表'}</button></div>
      </div>
    </Modal>}
  </section>;
}

type ItemStatus = 'new' | 'existing' | 'removed' | 'imported';
type FolderItem = { video: string; title: string; platform: string; date: string | null; subtitles: string[]; status: ItemStatus; project_id?: string };
type ScanResult = { path: string; items: FolderItem[]; warnings: string[] };
type ImportResult = { status: Exclude<ItemStatus, 'new'>; warnings: string[]; project_id: string };
type FolderLocation = { platform: string; path: string };
const IMPORT_STATUS = { existing: '已有项目', removed: '已移除，可恢复', imported: '已导入' };

export function ImportProjectFolder({ close, updated, prepare }: { close: () => void; updated: (onlyImportedId?: string) => Promise<void>; prepare: (id: string) => void }) {
  const [path, setPath] = useState('');
  const [locations, setLocations] = useState<FolderLocation[]>([]);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [checked, setChecked] = useState(new Set<string>());
  const [state, setState] = useState<'idle' | 'pick' | 'scan' | 'import'>('idle');
  const [error, setError] = useState('');
  const [messages, setMessages] = useState<Record<string, string[]>>({});
  const [progress, setProgress] = useState({ done: 0, total: 0, added: 0, skipped: 0, failed: 0 });
  const pending = state !== 'idle';
  const closeWhenReady = useCallback(() => { if (!pending) close(); }, [close, pending]);
  const newItems = scan?.items.filter(item => item.status === 'new') || [];
  const selected = newItems.filter(item => checked.has(item.video));

  useEffect(() => {
    void api<FolderLocation[]>('/projects/folders/locations').then(setLocations).catch(() => {});
  }, []);

  async function scanPath(value: string) {
    setPath(value);
    setState('scan');
    setError('');
    setScan(null);
    setMessages({});
    setChecked(new Set());
    setProgress({ done: 0, total: 0, added: 0, skipped: 0, failed: 0 });
    try {
      const result = await api<ScanResult>('/projects/folders/scan', { method: 'POST', body: JSON.stringify({ path: value }) });
      setScan(result);
      setPath(result.path);
      setChecked(new Set(result.items.filter(item => item.status === 'new').map(item => item.video)));
    } catch (error) {
      setError(messageOf(error));
    } finally {
      setState('idle');
    }
  }

  async function chooseFolder() {
    setState('pick');
    setError('');
    try {
      const result = await api<{ path: string | null }>('/projects/folders/pick', { method: 'POST', body: '{}' });
      if (result.path) await scanPath(result.path);
    } catch (error) {
      setError(messageOf(error));
    } finally {
      setState('idle');
    }
  }

  async function importSelection() {
    if (!scan || !selected.length) return;
    setState('import');
    setError('');
    const counts = { done: 0, total: selected.length, added: 0, skipped: 0, failed: 0 };
    const imported: string[] = [];
    setProgress({ ...counts });
    try {
      for (const item of selected) {
        try {
          const result = await api<ImportResult>('/projects/folders/import', {
            method: 'POST', body: JSON.stringify({ path: scan.path, video: item.video }),
          });
          setScan(current => current && ({ ...current, items: current.items.map(row => row.video === item.video
            ? { ...row, status: result.status, project_id: result.project_id } : row) }));
          setMessages(current => ({ ...current, [item.video]: result.warnings }));
          if (result.status === 'imported') {
            imported.push(result.project_id);
            counts.added++;
          }
          else counts.skipped++;
        } catch (error) {
          setMessages(current => ({ ...current, [item.video]: [messageOf(error)] }));
          counts.failed++;
        }
        counts.done++;
        setProgress({ ...counts });
      }
      await updated(imported.length === 1 ? imported[0] : undefined);
    } catch (error) {
      setError(messageOf(error));
    } finally {
      setState('idle');
    }
  }

  function editPath(event: FormEvent<HTMLInputElement>) {
    setPath(event.currentTarget.value);
    setScan(null);
    setError('');
    setProgress({ done: 0, total: 0, added: 0, skipped: 0, failed: 0 });
  }

  return <Modal title="导入文件夹" close={closeWhenReady} wide>
    <div className="folder-import">
      <p className="muted">选择下载目录，按节目日期找原片。随片字幕会作为只读参考轨保存。</p>
      <form className="folder-path" onSubmit={event => { event.preventDefault(); if (path.trim()) void scanPath(path); }}>
        <input aria-label="文件夹路径" placeholder="粘贴本机文件夹的完整路径" value={path} onChange={editPath} disabled={pending}/>
        <button type="button" onClick={() => void chooseFolder()} disabled={pending}><Icon name="folder" size={16}/>选择文件夹</button>
        <button type="submit" disabled={!path.trim() || pending}>扫描</button>
      </form>
      {locations.length > 0 && <div className="folder-locations">{locations.map(location =>
        <button key={location.path} title={location.path} onClick={() => void scanPath(location.path)} disabled={pending}>{location.platform} 下载目录</button>)}</div>}
      {state === 'pick' && <p role="status">请在系统窗口中选择文件夹。</p>}
      {state === 'scan' && <p role="status">正在扫描原片和随片字幕…</p>}
      {error && <p role="alert" className="library-error">{error}</p>}
      {scan && <div className="folder-preview">
        <div className="folder-preview-heading">
          <strong>发现 {scan.items.length} 个原片</strong>
          {!!newItems.length && <label><input type="checkbox" checked={selected.length === newItems.length}
            ref={node => { if (node) node.indeterminate = selected.length > 0 && selected.length < newItems.length; }}
            onChange={event => setChecked(new Set(event.target.checked ? newItems.map(item => item.video) : []))} disabled={pending}/>全选可导入项目</label>}
        </div>
        {scan.warnings.length > 0 && <p className="library-error">{scan.warnings.join(' · ')}</p>}
        {scan.items.some(item => item.status === 'removed') && <p className="folder-removed-hint muted">
          要继续旧项目，到「项目库 → 已移除」恢复。要从头开始，先在同处彻底移除，再扫描并导入。
        </p>}
        {!scan.items.length && <p className="library-empty">未发现原视频。可以选择下载总目录或单期文件夹。</p>}
        <ul>{scan.items.map(item => <li key={item.video}>
          <label className="folder-item">
            <input type="checkbox" aria-label={'选择 ' + item.title} checked={item.status === 'new' && checked.has(item.video)}
              disabled={pending || item.status !== 'new'} onChange={event => {
                const checkedNow = event.target.checked;
                setChecked(previous => {
                  const next = new Set(previous);
                  if (checkedNow) next.add(item.video);
                  else next.delete(item.video);
                  return next;
                });
              }}/>
            <time dateTime={item.date || undefined}>{item.date || '日期未知'}</time>
            <div className="folder-item-title">
              <strong>{item.title}</strong>
              <small>{item.video}</small>
              {messages[item.video]?.map((message, index) => <small key={index} className="library-error">{message}</small>)}
            </div>
            <span>{item.status !== 'new' ? IMPORT_STATUS[item.status]
              : item.subtitles.length ? item.subtitles.map(languageName).join(' / ') : '无外挂字幕'}</span>
          </label>
          {item.status === 'imported' && item.project_id && <button className="folder-item-prepare text-button" type="button"
            disabled={pending} onClick={() => prepare(item.project_id!)}>预处理本片<Icon name="chevron" size={13}/></button>}
        </li>)}</ul>
      </div>}
      {progress.total > 0 && <div className="folder-progress" role="status">
        <progress max={progress.total} value={progress.done} aria-label="文件夹导入进度"/>
        {state === 'import' ? '正在导入 · ' : ''}{progress.done} / {progress.total}
        {state !== 'import' && <> · 新增 {progress.added} · 跳过 {progress.skipped} · 失败 {progress.failed}</>}
      </div>}
      <div className="modal-actions"><button onClick={closeWhenReady} disabled={pending}>{progress.done ? '完成' : '关闭'}</button>
        <button className="primary" onClick={() => void importSelection()} disabled={pending || !selected.length}>{selected.length ? '导入 ' + selected.length + ' 个项目' : '导入项目'}</button>
      </div>
    </div>
  </Modal>;
}

export function ArchiveReferences({ tracks, playhead, seek }: { tracks: ReferenceTrack[]; playhead: number; seek: (ms: number) => void }) {
  const [trackId, setTrackId] = useState(tracks.find(track => track.language === 'th')?.track_id || tracks[0]?.track_id || '');
  const [page, setPage] = useState(0);
  const track = tracks.find(track => track.track_id === trackId) || tracks[0];
  const rows = track?.segments || [];
  const pages = Math.max(1, Math.ceil(rows.length / 12));
  const atPlayhead = rows.filter(row => row.start_ms <= playhead && row.end_ms > playhead);
  function referenceRow(row: Segment) {
    return <li key={row.segment_id}><button onClick={() => seek(row.start_ms)}>
      <time>{timecode(row.start_ms)}</time><span>{row.source_text}</span>
    </button></li>;
  }
  return <section className="archive-references">
    <h2><Icon name="subtitle" size={16}/>随片字幕参考</h2>
    {track ? <>
      <select aria-label="随片参考轨" value={track.track_id} onChange={event => { setTrackId(event.target.value); setPage(0); }}>
        {tracks.map(item => <option key={item.track_id} value={item.track_id}>{languageName(item.language)} · {item.filename}</option>)}
      </select>
      <p className="muted">{track.language === 'en' ? '英文只读参考 · 疑难与质检' : '只读参考'} · {rows.length} 条</p>
      {!!atPlayhead.length && <div className="archive-current"><strong>当前播放位置</strong><ul>{atPlayhead.map(referenceRow)}</ul></div>}
      <ul className="archive-cues">{rows.slice(page * 12, (page + 1) * 12).map(referenceRow)}</ul>
      {pages > 1 && <div className="pagination">
        <button className="icon-button" aria-label="上一页参考字幕" disabled={page === 0} onClick={() => setPage(page - 1)}><Icon name="prev" size={14}/></button>
        <span>{page + 1} / {pages}</span>
        <button className="icon-button" aria-label="下一页参考字幕" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}><Icon name="chevron" size={14}/></button>
      </div>}
    </> : <p className="muted">未找到可读取的随片字幕。</p>}
  </section>;
}
