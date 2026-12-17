import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { api, ApiError, Icon, Modal, parseTime, shortTime, timecode } from './ui';
import type { Draft, Project, ProjectSummary, Segment } from './types';
import { DraftBar, SameAudio, useReviewDrafts } from './ReviewAssist';
import { DraftSpeakers, useDraftSpeakers } from './DraftSpeakers';
import type { DraftSpeakerAssignment } from './DraftSpeakers';
import { StudioIntake, SpeakerEvidence } from './Studio';
import { Voices } from './Voices';
import { VoiceStudio, VoiceStudioIcon } from './VoiceStudio';
import { KnowledgeGlossary } from './KnowledgeGlossary';
import { GeminiReviewDiff, StationExport } from './GeminiReviewDiff';
import { GeminiHandoff } from './GeminiHandoff';
import { SettingsPage } from './ServiceSettings';
import { ModelWatch } from './ModelWatch';
import { ListeningTrack } from './ListeningTrack';
import { CaptionLibrary, CaptionOriginFields, captionSummary, sourceLabels } from './CaptionSources';
import { CueReferences } from './CueReferences';
import { TranscriptionForm, TranscriptionTasks, useTranscriptions } from './Asr';
import { ArchiveReferences, ImportProjectFolder, ProjectLibrary, ProjectSidebar } from './ProjectLibrary';
import { SpeakerChips, SubtitleList, speakerOptions } from './SubtitleList';
import type { BatchFields } from './SubtitleList';

const statusLabels = { unreviewed: '未审阅', needs_review: '待复核', reviewed: '已审阅' };
const riskLabels: Record<string, string> = {official_pending:'官方泰文待回听',official_disputed:'官方泰文仍有分歧',official_stale:'官方泰文需重新核对',official_gap:'此段缺官方泰文',thai_particle_gender_mismatch:'核对语气词与发言人',buddhist_era_year:'核对佛历年份',homophone_watch:'易混泰语读音',invalid_time:'时间无效',out_of_bounds:'超出媒体',overlap:'时间重叠',speaker_overlap:'交叠发言',asr_repetition:'识别重复疑点',asr_long_segment:'识别片段过长',asr_timing_repaired:'识别时间异常，需校对',long_text:'文本较长',numbers:'核对数字',proper_name:'核对专名',unclear:'原文存疑',missing_translation:'尚无译文',source_changed:'原文已变',timing_changed:'时间已变',context_changed:'上下文已变'};
const emptyDraft: Draft = { source_text: '', zh_text: '', start: '00:00:00.000', end: '00:00:00.000', review_status: 'unreviewed', speaker: '', addressee: '', overlap: false, unclear: false, confidence_grade:'', special_review:false, special_review_note:'' };
const toDraft = (segment: Segment): Draft => ({source_text:segment.source_text,zh_text:segment.zh_text,start:timecode(segment.start_ms),end:timecode(segment.end_ms),review_status:segment.review_status,speaker:segment.speaker||'',addressee:segment.addressee||'',overlap:segment.overlap??false,unclear:segment.unclear??false,confidence_grade:segment.confidence_grade||'',
  special_review:segment.special_review||false,special_review_note:segment.special_review_note||''});
const same = (a: unknown,b: unknown) => JSON.stringify(a) === JSON.stringify(b);
type Dialog = null | 'import' | 'folder-import' | 'shortcuts' | 'split' | 'merge' | 'export' | 'history' | 'ai' | 'restore' | 'relink' | 'reimport' | 'gemini' | 'watch' | 'review';
type WorkspaceView = 'intake' | 'library' | 'review' | 'settings' | 'knowledge' | 'voice-studio';
function viewFromPath(): WorkspaceView | undefined {
  const path = window.location.pathname.replace(/\/+$/, '');
  if (path === '/voice-studio') return 'voice-studio';
  return path === '/settings' ? 'settings' : path === '/knowledge' ? 'knowledge' : undefined;
}
type SaveStatus = 'saved' | 'dirty' | 'saving' | 'error' | 'conflict';

export default function App() {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const projectRef = useRef<Project | null>(null);
  const [selectedId, setSelectedId] = useState(''); const selectedRef = useRef('');
  const [draft, setDraft] = useState<Draft>(emptyDraft); const draftRef = useRef<Draft>(emptyDraft);
  const savedDraft = useRef<Draft>(emptyDraft);
  const [saveStatus, setSaveStatus] = useState<SaveStatus>('saved'); const saveStatusRef = useRef<SaveStatus>('saved');
  const saveInFlight = useRef<Promise<boolean> | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [importMode,setImportMode]=useState<'subtitle'|'transcribe'>('subtitle');
  const transcription=useTranscriptions();
  const [view, setView] = useState<WorkspaceView>(() => viewFromPath() ||
    (sessionStorage.getItem('subtitle:workspace-view') === 'library' ? 'library' : 'intake'));
  const [sourceLibrary, setSourceLibrary] = useState(false);
  const archiveProject = !sourceLibrary && project?.archive_source ? project : undefined;
  const intake = view !== 'review';
  const completedTranscriptions=transcription.tasks.filter(t=>t.status==='completed'&&t.project_id).map(t=>t.project_id).sort().join(',');
  useEffect(()=>{if(completedTranscriptions)void refreshList().catch(()=>{});},[completedTranscriptions]);
  const [error, setError] = useState(''); const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(true); const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState(''); const [filter, setFilter] = useState('all'); const [group, setGroup] = useState('');
  const [lastBatch, setLastBatch] = useState('');
  const [navCollapsed, setNavCollapsed] = useState(() => localStorage.getItem('subtitle:nav-collapsed') === '1');
  const [speakerPanelOpen, setSpeakerPanelOpen] = useState(() => localStorage.getItem('subtitle:speaker-panel') !== '0');
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [aiStatus, setAiStatus] = useState<any>(null); const [aiPreview, setAiPreview] = useState<any>(null);
  const [playing, setPlaying] = useState(false); const [loop, setLoop] = useState(false);
  const [margin, setMargin] = useState(0.3); const [speed, setSpeed] = useState(1); const [playhead, setPlayhead] = useState(0);
  const [mediaError, setMediaError] = useState(''); const [usePreview,setUsePreview] = useState(false);
  const loadEpoch=useRef(0);
  const listEpoch=useRef(0);
  const video = useRef<HTMLVideoElement>(null);
  const [splitText, setSplitText] = useState({time:'',source1:'',source2:'',zh1:'',zh2:''});
  const [mergeText, setMergeText] = useState({source:'',zh:''});
  const [reimportPreview, setReimportPreview] = useState<any>(null);
  const [conflictProject, setConflictProject] = useState<Project | null>(null);
  const sourceEditor = useRef<HTMLTextAreaElement>(null); const zhEditor = useRef<HTMLTextAreaElement>(null);
  const setSave = (status: SaveStatus) => {saveStatusRef.current = status; setSaveStatus(status);};
  const putProject = (p: Project) => {projectRef.current = p; setProject(p);};
  const putDraft = (d: Draft) => {draftRef.current = d; setDraft(d);};
  const live = useMemo(() => (project?.segments || []).filter(s => !s.deleted).sort((a,b) =>
    a.start_ms - b.start_ms || a.end_ms - b.end_ms || (a.segment_id < b.segment_id ? -1 : Number(a.segment_id > b.segment_id))), [project]);
  const playingSegments = useMemo(() => live.filter(s => Number.isFinite(s.start_ms) && Number.isFinite(s.end_ms) && s.start_ms >= 0 && s.end_ms > s.start_ms && playhead >= s.start_ms && playhead < s.end_ms), [live,playhead]);
  const indexById=useMemo(()=>new Map(live.map((s,i)=>[s.segment_id,i])),[live]);
  const current = live.find(s => s.segment_id === selectedId);
  const referenceOnly = !!project && !live.length && (!!project.archive_source || !!project.reference_tracks?.length);
  const currentIndex = live.findIndex(s => s.segment_id === selectedId);
  const voiceNames = useMemo(() => {
    const names = new Map<string,Set<string>>();
    for (const cue of live) {
      const candidates = cue.voice_evidence?.candidates;
      if (cue.review_status !== 'reviewed' || candidates?.length !== 1 || !cue.speaker || cue.speaker === '未确认') continue;
      const group = names.get(candidates[0]) || new Set<string>();
      group.add(cue.speaker); names.set(candidates[0],group);
    }
    return names;
  },[live]);
  const isStudio = !!project?.track.asr?.studio;
  const sourceLanguage = [project?.track.language, project?.language]
    .map(value=>value?.trim().toLowerCase().split('-')[0])
    .find(value=>value && !['und','unknown','auto'].includes(value));
  const thaiDrafts = !!project && (sourceLanguage ? ['th','tha'].includes(sourceLanguage) : isStudio) &&
    (isStudio || ['official','human_import','platform_regular','platform_auto','external_asr','local_asr'].includes(project.track.source_type));
  const glosses = useReviewDrafts(thaiDrafts && !intake ? project?.project_id : undefined, project?.document_revision, project?.track.asr?.studio?.draft_provider);
  const hasVoiceGroups = useMemo(() => live.some(cue => cue.voice_evidence?.candidates.length), [live]);
  const speakerDrafts = useDraftSpeakers(hasVoiceGroups && !intake ? project?.project_id : undefined, project?.document_revision);
  useEffect(()=>{
    if(project && !intake && selectedId) sessionStorage.setItem('subtitle:cue:'+project.project_id,selectedId);
  },[project?.project_id,intake,selectedId]);
  const reviewed = live.filter(s => s.review_status === 'reviewed').length;
  const needsReview = live.filter(s => s.review_status === 'needs_review').length;
  const queueTabs: [string,string,number][] = !project ? [] : [['all','全部',live.length],
    ...(project.reference_tracks.some(t=>t.source_type==='official'&&t.media_sha256&&t.media_sha256===project.media?.sha256&&['th','tha'].includes((t.language||'').toLowerCase().split(/[-_]/)[0]))?[['official','官方泰文待核',live.filter(s=>s.risk_flags.some(r=>r.startsWith('official_'))).length] as [string,string,number]]:[]),
    ['special','特别审查',live.filter(s=>s.special_review).length],
    ...(isStudio?[['speaker','待辨人',live.filter(s=>!s.speaker.trim()).length],['overlap','抢话',live.filter(s=>s.overlap).length]] as [string,string,number][]:[]),
    ['unreviewed','未审阅',live.length-reviewed-needsReview],['needs_review','待复核',needsReview],['reviewed','已审阅',reviewed],
    ['risk','风险提示',live.filter(s=>s.risk_flags.some(r=>r!=='missing_translation')).length]];
  const candidates = (project?.candidates || []).filter(c => (c.segment_id || c.target_id) === selectedId && !['rejected','accepted'].includes(c.status));
  const reviewGlosses=glosses.data?.values;
  const filtered = useMemo(()=>live.filter(s => (!search || `${s.source_text}\n${s.zh_text}\n${s.speaker||''}\n${s.addressee||''}\n${reviewGlosses?.[s.segment_id]?.source===s.source_text?reviewGlosses[s.segment_id].zh:''}`.toLowerCase().includes(search.toLowerCase())) && (filter === 'all' || (filter === 'official' ? s.risk_flags.some(r=>r.startsWith('official_')) : filter === 'special' ? s.special_review : filter === 'overlap' ? s.overlap : filter === 'speaker' ? !s.speaker.trim() : filter === 'risk' ? s.risk_flags.some(r => r !== 'missing_translation') : s.review_status === filter)) && (!group || (group.startsWith('voice:') ? s.voice_evidence?.candidates.length===1 && s.voice_evidence.candidates[0]===group.slice(6) : group==='multi:' ? (s.voice_evidence?.candidates.length||0)>1 : s.speaker.trim() === group.slice(8)))),[live,search,filter,group,reviewGlosses]);
  const highlightedId = !loop && playing ? playingSegments[0]?.segment_id || '' : selectedId;
  const playingIds = useMemo(()=>new Set(playingSegments.map(s=>s.segment_id)),[playingSegments]);
  const speakers = useMemo(()=>speakerOptions(live),[live]);
  const railNav = view === 'review' && navCollapsed;
  const mustUsePreview=!!project?.media?.requires_audio_preview;
  const mediaBlocked=mustUsePreview&&project?.media?.status!=='missing'&&project?.media?.preview?.status!=='ready';
  const runningTasks = (project?.jobs || []).filter(t => ['queued','pending','waiting','running'].includes(t.status));

  async function refreshList() {
    const epoch = ++listEpoch.current;
    const data = await api<{projects:ProjectSummary[]}>('/projects?include_removed=true');
    if (epoch === listEpoch.current) setProjects(data.projects);
    return data.projects;
  }
  function showView(next: WorkspaceView) {
    const path = next === 'settings' || next === 'knowledge' || next === 'voice-studio' ? '/' + next : '/';
    if (window.location.pathname !== path) {
      window.history.replaceState({ ...window.history.state, subtitleView: view }, '');
      window.history.pushState({ subtitleView: next }, '', path);
    }
    setView(next);
    if (path === '/') sessionStorage.setItem('subtitle:workspace-view', next);
  }
  async function navigate(next: WorkspaceView, sourceLibrary = false) {
    if (!await save()) return;
    video.current?.pause();
    if (next === 'intake') setSourceLibrary(sourceLibrary);
    showView(next);
  }
  async function updateProjectLibrary(removedId?: string) {
    if (removedId && projectRef.current?.project_id === removedId) {
      ++loadEpoch.current;
      projectRef.current = null;
      setProject(null);
      selectedRef.current = '';
      setSelectedId('');
      putDraft(emptyDraft);
      savedDraft.current = emptyDraft;
      localStorage.removeItem('subtitle:last-project');
    }
    await refreshList();
  }
  function selectDraft(p: Project, id?: string) {
    const chosen = p.segments.find(s => !s.deleted && s.segment_id === id) || p.segments.find(s => !s.deleted);
    const next = chosen ? toDraft(chosen) : emptyDraft;
    selectedRef.current = chosen?.segment_id || ''; setSelectedId(selectedRef.current);
    putDraft(next); savedDraft.current = next; setSave('saved');
  }
  async function loadProject(id: string, show: boolean | 'intake' | 'review' = true) {
    if (!await save()) return;
    const epoch=++loadEpoch.current;setBusy(true); setError('');
    try {
      const p = await api<Project>(`/projects/${id}`); if(epoch!==loadEpoch.current)return;
      const player = video.current;
      if (player) {player.pause(); if (player.readyState) player.currentTime=0;}
      setLoop(false); putProject(p);
      if (show) {
        setSourceLibrary(false);
        const awaitingAnalysis = p.archive_source && p.track.source_type === 'unknown' && !p.segments.length;
        showView(show === true ? (awaitingAnalysis ? 'intake' : 'review') : show);
      }
      selectDraft(p,sessionStorage.getItem('subtitle:cue:'+id)||undefined);
      setChecked(new Set()); setGroup(''); setLastBatch(''); setMediaError(''); setUsePreview(false); setPlaying(false); setPlayhead(0); localStorage.setItem('subtitle:last-project', id);
      return true;
    }
    catch (e) { showError(e); } finally { setBusy(false); }
  }
  function showError(e: unknown) {setError(e instanceof Error ? e.message : String(e));}
  useEffect(() => {
    let active = true;
    Promise.allSettled([refreshList(),api('/ai/status')]).then(async results => {
      if (!active) return;
      const [ps,ai] = results;
      if (ps.status === 'fulfilled') {const last = localStorage.getItem('subtitle:last-project'); if (last && ps.value.some(p => p.project_id === last && !p.removed_at)) await loadProject(last, !viewFromPath() && !['intake','library'].includes(sessionStorage.getItem('subtitle:workspace-view') || ''));}
      else setError('本地服务未连接。请通过工作台启动脚本启动后重试。');
      if (ai.status === 'fulfilled') setAiStatus(ai.value);
      setLoading(false);
    });
    return () => {active = false;};
  }, []);
  useEffect(() => {
    function onPopState(event: PopStateEvent) {
      video.current?.pause();
      const prior = event.state?.subtitleView;
      const workspace = prior === 'review' && projectRef.current ? 'review' : prior === 'library' ? 'library' : 'intake';
      setDialog(null);
      setView(viewFromPath() || workspace);
    }
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);
  useEffect(() => {
    if (view === 'settings' || view === 'knowledge' || view === 'voice-studio') window.scrollTo(0, 0);
  }, [view]);
  useEffect(() => {if (!notice) return; const timer = setTimeout(() => setNotice(''), 5000); return () => clearTimeout(timer);}, [notice]);

  function edit(values: Partial<Draft>) {if(busy)return;putDraft({...draftRef.current,...values}); setSave(saveStatusRef.current==='conflict'?'conflict':'dirty');}
  async function save(): Promise<boolean> {
    if (saveInFlight.current) { if (!await saveInFlight.current) return false; return save(); }
    const p = projectRef.current; const id = selectedRef.current;
    if (!p || !id || same(draftRef.current, savedDraft.current)) return true;
    if (saveStatusRef.current === 'conflict') return false;
    const captured = {...draftRef.current}; const prior = savedDraft.current;
    const start = parseTime(captured.start), end = parseTime(captured.end);
    if (start === null || end === null || end <= start) {setSave('error'); setError('时间需使用 HH:MM:SS.mmm 格式，结束时间必须晚于开始时间。编辑内容仍保留在当前页面。'); return false;}
    const segment = p.segments.find(s => s.segment_id === id); if (!segment) return false;
    const body: Record<string, unknown> = {base_revision: segment.revision};
    for (const field of ['source_text','zh_text','review_status','speaker','addressee','overlap','unclear','confidence_grade','special_review','special_review_note'] as const) if (captured[field] !== prior[field]) body[field] = captured[field];
    if (captured.start !== prior.start) body.start_ms = start;
    if (captured.end !== prior.end) body.end_ms = end;
    setSave('saving');
    const work = (async () => {
      try {
        const result = await api<{project:Project}>(`/projects/${p.project_id}/segments/${id}`,{method:'PATCH',body:JSON.stringify(body)});
        if (projectRef.current?.project_id === p.project_id) {
          putProject(result.project);
          if (selectedRef.current === id) {
            const persisted = result.project.segments.find(s => s.segment_id === id)!;
            savedDraft.current = toDraft(persisted);
            if (same(draftRef.current,captured)) {putDraft(toDraft(persisted)); setSave('saved');}
            else setSave('dirty');
          }
        }
        void refreshList().catch(() => {}); return true;
      } catch(e) {
        if (e instanceof ApiError && e.status === 409) {setSave('conflict'); setError('这条字幕已有新版本。你的编辑已保留，请比较当前已保存版本后处理冲突。'); api<Project>(`/projects/${p.project_id}`).then(setConflictProject).catch(() => {});}
        else {setSave('error'); showError(e);}
        return false;
      }
    })();
    saveInFlight.current = work;
    const result = await work; saveInFlight.current = null;
    if(result && projectRef.current?.project_id===p.project_id && selectedRef.current===id && !same(draftRef.current,savedDraft.current)) return save();
    return result;
  }
  useEffect(() => { if (saveStatus !== 'dirty') return; const timer = setTimeout(() => void save(), 650); return () => clearTimeout(timer); }, [draft,saveStatus]);
  useEffect(() => {
    const onUnload = (e: BeforeUnloadEvent) => {if (!same(draftRef.current,savedDraft.current) || saveStatusRef.current === 'saving') {e.preventDefault();}};
    window.addEventListener('beforeunload',onUnload); return () => window.removeEventListener('beforeunload',onUnload);
  }, []);
  useEffect(() => {
    if (!project || (!runningTasks.length && !['queued','running'].includes(project.media?.preview?.status||''))) return;
    const id = project.project_id;
    const timer = setInterval(async () => {
      try {
        const p = await api<Project>(`/projects/${id}`);
        if (projectRef.current?.project_id !== id || p.document_revision < projectRef.current.document_revision) return;
        if (saveStatusRef.current === 'saved' && !saveInFlight.current) {
          const next = p.segments.find(s => s.segment_id === selectedRef.current && !s.deleted);
          putProject(p);
          if (next && same(draftRef.current,savedDraft.current)) {const d = toDraft(next); savedDraft.current = d; putDraft(d);}
        } else {putProject({...projectRef.current, candidates:p.candidates, jobs:p.jobs, media:p.media});}
      } catch { /* A failed status poll must not replace local edits. */ }
    },2000);
    return () => clearInterval(timer);
  }, [project?.project_id, runningTasks.length, project?.media?.preview?.status]);
  useEffect(()=>{if(usePreview && project?.media?.preview?.status==='ready')setMediaError('');},[usePreview,project?.media?.preview?.status]);

  async function selectSegment(id: string, play = true) {
    if (!await save()) return;
    const p = projectRef.current; if (!p) return;
    const s = p.segments.find(s => s.segment_id === id); if (!s) return;
    selectedRef.current = id; setSelectedId(id); const d = toDraft(s); putDraft(d); savedDraft.current = d; setSave('saved');
    setLoop(true);
    if (video.current) {video.current.currentTime = Math.max(0,s.start_ms / 1000 - margin); if (play) startVideo();}
  }
  const editedStart = parseTime(draft.start);
  const editedEnd = parseTime(draft.end);
  const validRange = editedStart !== null && editedEnd !== null && editedEnd > editedStart;
  const cueStart = Math.max(0, (validRange ? editedStart : current?.start_ms ?? 0)/1000-margin);
  const cueEnd = (validRange ? editedEnd : current?.end_ms ?? 0)/1000+margin;
  function startVideo() {
    video.current?.play().catch(e=>{
      if (e.name !== 'AbortError') setMediaError('媒体无法开始播放，请检查原片或使用兼容预览。');
    });
  }
  function continueMovie() {
    setLoop(false);
    if (video.current) startVideo();
  }
  function toggleLoop() {
    if (loop) {setLoop(false); return;}
    if (current) void selectSegment(current.segment_id);
  }
  const playCurrent = () => {
    const el = video.current;
    if (!el) return;
    if (!el.paused) {el.pause(); return;}
    if (loop && current && (el.currentTime < cueStart || el.currentTime >= cueEnd)) el.currentTime = cueStart;
    startVideo();
  };
  function onTime() {
    const el = video.current; if (!el) return; setPlayhead(el.currentTime * 1000);
    if (loop && current && !el.paused && !el.seeking && (el.currentTime >= cueEnd || el.currentTime < cueStart-.02)) el.currentTime = cueStart;
  }
  useEffect(()=>{
    setLoop(false); setPlaying(false); setPlayhead(0);
  },[project?.project_id,intake]);
  useEffect(()=>{
    if (!loop || !playing) return;
    let frame = 0;
    function checkBoundary() {
      const el = video.current;
      if (el && !el.paused && !el.seeking && (el.currentTime >= cueEnd || el.currentTime < cueStart-.02))
        el.currentTime = cueStart;
      frame = requestAnimationFrame(checkBoundary);
    }
    frame = requestAnimationFrame(checkBoundary);
    return ()=>cancelAnimationFrame(frame);
  },[loop,playing,cueStart,cueEnd]);
  useEffect(()=>{
    function soloPreview(event:Event) {
      const target = event.target;
      if (target instanceof HTMLAudioElement && target.controls) {
        video.current?.pause();
        document.querySelectorAll<HTMLAudioElement>('audio[controls]').forEach(el=>{if(el!==target)el.pause();});
      } else if (target === video.current) {
        document.querySelectorAll<HTMLAudioElement>('audio[controls]').forEach(el=>el.pause());
      }
    }
    document.addEventListener('play',soloPreview,true);
    return ()=>document.removeEventListener('play',soloPreview,true);
  },[]);
  async function mutate(path: string, body: unknown, pick?: string): Promise<any> {
    if (!await save()) return null;
    const p = projectRef.current; if (!p) return null;
    setBusy(true); setError('');
    try {const result = await api<{project:Project;result:any}>(`/projects/${p.project_id}${path}`,{method:'POST',body:JSON.stringify(body)}); putProject(result.project); selectDraft(result.project,pick || result.result?.segment_id || result.result?.segment_ids?.[0] || selectedRef.current); void refreshList().catch(()=>{}); return result;}
    catch(e) {showError(e); return null;} finally {setBusy(false);}
  }
  async function applyBatch(fields: BatchFields, onlyEmpty: boolean, ids: Set<string> = checked): Promise<boolean> {
    if (!await save()) return false;
    const p = projectRef.current; if (!p) return false;
    const rows = p.segments.filter(s => !s.deleted && ids.has(s.segment_id));
    if (!rows.length) return false;
    setBusy(true); setError('');
    try {
      const r = await api<{project:Project;result:{applied:number;transaction_id:string}}>(`/projects/${p.project_id}/segments/batch-annotate`,
        {method:'POST',body:JSON.stringify({base_revisions:Object.fromEntries(rows.map(s=>[s.segment_id,s.revision])),...fields,only_empty:onlyEmpty})});
      putProject(r.project); selectDraft(r.project, selectedRef.current); setLastBatch(r.result.transaction_id);
      setNotice(`已修改 ${r.result.applied} 条字幕${fields.review_status==='reviewed'?'':fields.speaker!==undefined||fields.addressee!==undefined||fields.overlap!==undefined?'，已标为待复核':''}`);
      void refreshList().catch(()=>{}); return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        try {const latest = await api<Project>(`/projects/${p.project_id}`); if (projectRef.current?.project_id === p.project_id) {putProject(latest); selectDraft(latest, selectedRef.current);}} catch { /* keep the error below */ }
        setError('所选字幕中有条目刚被修改，已载入最新版本。请核对后重新批量操作。');
      } else showError(e);
      return false;
    } finally {setBusy(false);}
  }
  async function undoBatch() {if (lastBatch && await mutate('/undo',{transaction_id:lastBatch})) {setLastBatch(''); setNotice('已撤销上次批量修改');}}
  async function applySpeakerDraft(pid: string, body: DraftSpeakerAssignment) {
    if (!await save() || projectRef.current?.project_id !== pid) return;
    if (projectRef.current.document_revision !== body.base_document_revision) {
      throw new ApiError('项目有新修改，已刷新声音组，请核对后重新采用。', 409);
    }
    setBusy(true);
    try {
      const {project: updated, result} = await api<{project: Project; result: {transaction_id: string; applied: number}}>(
        `/studio/projects/${pid}/draft-speakers`, {method: 'POST', body: JSON.stringify(body)});
      if (projectRef.current?.project_id === pid) {
        updatedProject(updated);
        setLastBatch(result.transaction_id);
        void refreshList().catch(() => {});
      }
      return result.applied;
    } finally {setBusy(false);}
  }
  function assignSpeaker(name: string) {
    if (checked.size) void applyBatch({speaker:name}, false);
    else if (current) edit({speaker:name});
  }
  async function markReviewed() {if (!current || !await save()) return; edit({review_status:'reviewed'}); if (await save()) setNotice('当前字幕已标记为已审阅');}
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const target = e.target as HTMLElement; const typing = ['INPUT','TEXTAREA','SELECT'].includes(target.tagName) || target.isContentEditable;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {e.preventDefault(); void save(); return;}
      if (intake || dialog || typing || e.altKey) return;
      if (e.code === 'Space') {e.preventDefault(); playCurrent();}
      else if (e.key === 'ArrowDown' || e.key === 'j') {e.preventDefault(); if (live[currentIndex+1]) void selectSegment(live[currentIndex+1].segment_id);}
      else if (e.key === 'ArrowUp' || e.key === 'k') {e.preventDefault(); if (live[currentIndex-1]) void selectSegment(live[currentIndex-1].segment_id);}
      else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {e.preventDefault(); void mutate('/undo',{});}
      else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {e.preventDefault(); void markReviewed();}
      else if (e.key.toLowerCase() === 'l') toggleLoop();
      else if (e.key === '?') setDialog('shortcuts');
      else if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.metaKey && speakers[+e.key-1] && !referenceOnly) {e.preventDefault(); assignSpeaker(speakers[+e.key-1]);}
      else if (e.key === 'Escape' && checked.size) setChecked(new Set());
    }
    window.addEventListener('keydown',onKey); return () => window.removeEventListener('keydown',onKey);
  });
  const close = useCallback(() => {setDialog(null); setReimportPreview(null);},[]);
  function openTranscriptionCenter(){setImportMode('transcribe');setDialog('import');void transcription.refresh();}
  async function openTranscriptionProject(id:string){await loadProject(id);if(projectRef.current?.project_id===id)close();}
  async function importProject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const data = new FormData(event.currentTarget); if (!await save()) return; const audio=data.get('audio_track');if(audio==='')data.delete('audio_track');const media = data.get('media'); if (media instanceof File && !media.size) data.delete('media');
    setBusy(true); setError('');
    try { const p = await api<Project>('/projects/import',{method:'POST',body:data}); putProject(p); showView('review'); selectDraft(p); setChecked(new Set()); setMediaError(''); localStorage.setItem('subtitle:last-project',p.project_id); await refreshList(); close(); setNotice('项目已导入，原始字幕与来源记录已保留'); }
    catch(e) {showError(e);} finally {setBusy(false);}
  }
  async function startSplit() {if (!current || !await save()) return; const s = projectRef.current!.segments.find(s=>s.segment_id===selectedRef.current)!; const index = sourceEditor.current?.selectionStart || 0; const zi = zhEditor.current?.selectionStart || 0; setSplitText({time:timecode(Math.round((s.start_ms+s.end_ms)/2)),source1:s.source_text.slice(0,index),source2:s.source_text.slice(index),zh1:s.zh_text.slice(0,zi),zh2:s.zh_text.slice(zi)}); setDialog('split');}
  async function startMerge() {if (!current || !live[currentIndex+1] || !await save()) return; const s=projectRef.current!.segments.find(s=>s.segment_id===selectedRef.current)!;const next=live[currentIndex+1]; setMergeText({source:s.source_text+'\n'+next.source_text,zh:[s.zh_text,next.zh_text].filter(Boolean).join('\n')}); setDialog('merge');}
  async function translate() {
    if (isStudio) return;
    if (!await save() || !projectRef.current) return;
    const ids = checked.size ? [...checked].filter(id=>live.some(s=>s.segment_id===id)) : [selectedRef.current];
    if (!ids.length || !ids[0]) return;
    setBusy(true); setError('');
    try {const preview = await api(`/projects/${projectRef.current.project_id}/ai/preview`,{method:'POST',body:JSON.stringify({segment_ids:ids})}); setAiPreview({...preview, selected_ids:ids, requested_revision:preview.document_revision}); setDialog('ai');}
    catch(e){showError(e);}finally{setBusy(false);}
  }
  async function createJob() {
    const p = projectRef.current; if (!p || !aiPreview) return;
    setBusy(true);
    try {await api(`/projects/${p.project_id}/ai/jobs`,{method:'POST',body:JSON.stringify({segment_ids:aiPreview.selected_ids,base_document_revision:aiPreview.requested_revision,confirm_send:true})}); const next=await api<Project>(`/projects/${p.project_id}`);putProject(next);close();setNotice('翻译任务已提交。候选到达后需由你明确采用。');}
    catch(e){showError(e);}finally{setBusy(false);}
  }
  async function candidateAction(id:string,action:'accept'|'reject') {
    if (!await save()) return; const s=projectRef.current?.segments.find(s=>s.segment_id===selectedRef.current);if(!s)return;
    const result = await mutate(`/candidates/${id}/${action}`,{base_revision:s.revision}); if(result)setNotice(action==='accept'?'已采用候选，保留修改历史':'候选已归档，人工稿保留');
  }
  function updatedProject(p:Project){putProject(p);selectDraft(p,selectedRef.current);}
  function seekOriginal(ms:number) {
    setDialog(null); setLoop(false);
    if (video.current) { video.current.pause(); video.current.currentTime = ms/1000; }
    setPlayhead(ms);
  }

  async function fileAction(event:FormEvent<HTMLFormElement>, action:'restore'|'relink'|'reimport-preview'|'reference-tracks') {
    event.preventDefault();const data=new FormData(event.currentTarget); if(!await save())return;const p=projectRef.current;setBusy(true);setError('');
    try {const path=action==='restore'?'/projects/restore':`/projects/${p!.project_id}/${action}`;if(data.get('audio_track')==='')data.delete('audio_track');const manifest=data.get('manifest');if(manifest instanceof File&&!manifest.size)data.delete('manifest');const r=await api(path,{method:'POST',body:data});if(action==='reimport-preview'){setReimportPreview(r);return;}const next=action==='restore'?r:r.project;putProject(next);showView('review');selectDraft(next,selectedRef.current);setMediaError('');localStorage.setItem('subtitle:last-project',next.project_id);await refreshList();close();setNotice(action==='restore'?'项目包已恢复为独立项目':action==='relink'?(data.has('bind_first')?'已关联原声，可核对参考轨版本':'媒体指纹校验通过，已重新关联'):'外部字幕已保存为独立参考轨');}catch(e){showError(e);}finally{setBusy(false);}
  }
  async function download(path:string, fallback:string) {
    if(!await save())return;
    setBusy(true);
    try {
      const response=await fetch('/api'+path,{method:path==='/backup'?'POST':'GET'});
      if(!response.ok){const data=await response.json();throw new Error(typeof data.detail==='string'?data.detail:'导出失败');}
      const blob=await response.blob();const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;
      const disposition=response.headers.get('Content-Disposition')||'';const utf=disposition.match(/filename\*=UTF-8''([^;]+)/i);const basic=disposition.match(/filename="?([^";]+)/i);
      a.download=utf?decodeURIComponent(utf[1]):basic?.[1]||fallback;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
      // Subtitle export records a new snapshot revision. Refresh before allowing
      // another document-level edit, without switching projects or replacing a draft.
      const exportedProjectId=path.match(/^\/projects\/([^/?]+)\/export(?:\?|$)/)?.[1];
      if(exportedProjectId){
        const latest=await api<Project>(`/projects/${exportedProjectId}`);
        const currentProject=projectRef.current;
        if(currentProject?.project_id===exportedProjectId && latest.document_revision>=currentProject.document_revision && saveStatusRef.current==='saved' && !saveInFlight.current && same(draftRef.current,savedDraft.current)){
          putProject(latest);
          const selected=latest.segments.find(s=>s.segment_id===selectedRef.current&&!s.deleted);
          if(selected){const next=toDraft(selected);savedDraft.current=next;putDraft(next);}
        }
        void refreshList().catch(()=>{});
      }
      setNotice('导出文件已生成');
    }catch(e){showError(e);}finally{setBusy(false);}
  }
  async function exportForm(e:FormEvent<HTMLFormElement>){e.preventDefault();const f=new FormData(e.currentTarget);await download(`/projects/${project!.project_id}/export?format=${f.get('format')}&mode=${f.get('mode')}&bundle=true&include_speakers=${f.get('include_speakers')==='on'}`,`${project!.name}-subtitles.zip`);}

  return <div className={`app-shell ${railNav?'nav-collapsed':''}`}>
    <aside className="sidebar">
      <a className="brand" href="#" onClick={e=>e.preventDefault()}><span className="brand-symbol"><i/><i/><i/><i/></span><span>字幕工作台</span></a>
      <button className="new-project" title="素材与预处理" disabled={busy} onClick={()=>void navigate('intake')}><Icon name="folder"/>素材与预处理</button>
      <button className="new-project library-link" title="项目库" aria-current={view==='library'?'page':undefined} disabled={busy} onClick={()=>void navigate('library')}><Icon name="subtitle"/>项目库 <span>{projects.filter(p=>!p.removed_at).length}</span></button>
      <button className="new-project voice-studio-link" title="声音创作中心" aria-current={view==='voice-studio'?'page':undefined}
        disabled={busy} onClick={()=>void navigate('voice-studio')}><VoiceStudioIcon/>声音创作中心</button>
      <div className="sidebar-label">项目目录</div>
      <ProjectSidebar projects={projects} active={project?.project_id} busy={busy} open={id=>void loadProject(id)}/>
      <div className="sidebar-tools"><button title="本地语音识别" onClick={openTranscriptionCenter}><Icon name="sound"/>本地语音识别{transcription.tasks.some(t=>t.status==='queued'||t.status==='running')&&<span className="tiny-dot green"/>}</button><button title="恢复项目包" onClick={()=>setDialog('restore')}><Icon name="upload"/>恢复项目包</button><button title="知识与术语" disabled={busy} aria-current={view==='knowledge'?'page':undefined} onClick={()=>void navigate('knowledge')}><Icon name="book"/>知识与术语{project&&<span>v{project.glossary_version}</span>}</button><button title="模型与 Dot 巡查" onClick={()=>setDialog('watch')}><Icon name="history"/>模型与 Dot 巡查</button><button title="服务与设置" aria-current={view==='settings'?'page':undefined} disabled={busy} onClick={()=>void navigate('settings')}><Icon name="settings"/>服务与设置</button>{view==='review'&&<button className="nav-toggle" title={railNav?'展开侧栏':'收起侧栏'} aria-expanded={!railNav} onClick={()=>{const next=!navCollapsed;setNavCollapsed(next);localStorage.setItem('subtitle:nav-collapsed',next?'1':'0');}}><Icon name={railNav?'chevron':'prev'}/>{railNav?'展开侧栏':'收起侧栏'}</button>}</div>

    </aside>
    <main className="main">
      <header className="topbar"><div className="breadcrumb"><Icon name="folder" size={16}/><span>工作空间</span><span className="slash">/</span><strong>{view==='settings'?'服务与设置':view==='knowledge'?'知识与术语':view==='voice-studio'?'声音创作中心':view==='library'?'项目库':intake?'素材与预处理':project?.name||'开始审阅'}</strong></div><div className="top-actions"><button className="icon-button" onClick={()=>setDialog('shortcuts')} aria-label="键盘快捷键" title="键盘快捷键"><Icon name="keyboard"/></button></div></header>
      <div className={`content ${view==='review'&&project?'review-wide':''}`}>
        {error&&<div className={`banner error ${saveStatus==='conflict'?'conflict':''}`} role="alert"><Icon name="alert"/><span>{error}</span>{saveStatus==='error'&&<button onClick={()=>void save()}>重试保存</button>}<button className="icon-button" aria-label="关闭提示" onClick={()=>setError('')}><Icon name="close" size={16}/></button></div>}
        {saveStatus==='conflict'&&<section className="conflict-panel"><h3>编辑冲突 · 当前输入尚未提交</h3><p>服务端已保存版本：</p><pre>{(()=>{const s=conflictProject?.segments.find(s=>s.segment_id===selectedId);return s?`版本 ${s.revision} · ${timecode(s.start_ms)} → ${timecode(s.end_ms)}\n原文：${s.source_text}\n中文：${s.zh_text||'（为空）'}\n说话人：${s.speaker||'（未填写）'}\n受话人：${s.addressee||'（未填写）'}\n听音标记：${[s.overlap?'交叠发言':'',s.unclear?'听不清':''].filter(Boolean).join(' · ')||'无'}`:'正在读取已保存版本…';})()}</pre><div className="button-row"><button onClick={()=>{const s=conflictProject?.segments.find(s=>s.segment_id===selectedId);if(s&&conflictProject){putProject(conflictProject);savedDraft.current=toDraft(s);setSave('dirty');setError('');setNotice('已载入最新版本作为基准，将保存你当前保留的输入');}}}>保留当前输入并基于新版本保存</button><button onClick={()=>{if(conflictProject){const local=JSON.stringify(draftRef.current);localStorage.setItem('subtitle:conflict-draft',local);putProject(conflictProject);selectDraft(conflictProject,selectedId);setError('');setNotice('已使用服务端版本；冲突输入已备份到本机浏览器');}}}>采用已保存版本</button></div></section>}
        {!intake&&<TranscriptionTasks controller={transcription} compact onOpen={id=>void openTranscriptionProject(id)} onShowAll={openTranscriptionCenter} currentProjectId={project?.project_id} opening={busy}/>}
        {!loading&&<div hidden={view!=='library'}>
          <ProjectLibrary projects={projects} busy={busy} open={id=>void loadProject(id)} importFolder={()=>setDialog('folder-import')} updated={updateProjectLibrary}/>
        </div>}
        {loading?<div className="loading-state"><span className="spinner"/>正在连接本地工作台…</div>:
          view==='settings'?<SettingsPage transcription={transcription.status} ai={aiStatus} busy={busy} openTranscriptions={openTranscriptionCenter}
            refreshAI={()=>void api('/ai/status').then(s=>{setAiStatus(s);setNotice('服务状态已刷新');}).catch(showError)}
            openKnowledge={event=>{if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;event.preventDefault();void navigate('knowledge');}}
            backup={()=>void download('/backup','subtitle-workbench-backup.sqlite')}/>:
          view==='knowledge'?<KnowledgeGlossary project={project} onProject={updatedProject} openProjects={()=>void navigate('library')}/>:
          view==='voice-studio'?<VoiceStudio/>:
          view==='library'?null:intake||!project?<StudioIntake key={archiveProject?.project_id||'sources'} project={archiveProject}
            controller={transcription} open={id=>void loadProject(id,'review')} openLibrary={()=>void navigate('intake',true)}
            openReview={()=>{if(archiveProject) void loadProject(archiveProject.project_id,'review');}}
            importSubs={()=>{setImportMode('subtitle');setDialog('import');}}/>:<>
          {referenceOnly && project.media && <div className="archive-preprocess-entry"><button className="primary" disabled={busy}
            onClick={()=>void navigate('intake')}><Icon name="sound"/>预处理本片</button></div>}
          <div className="project-heading"><div><h1>{project.name}</h1><div className="project-meta"><span>{referenceOnly?(project.archive_source?.platform||'本地素材'):project.language==='unknown'?'语言待确认':project.language.toUpperCase()}{!referenceOnly&&<> <span className="arrow">→</span> 简体中文</>}</span><i/><span>{referenceOnly?(project.archive_source?.date||'参考轨'):sourceLabels[project.track?.source_type]||project.track?.source_type||'来源未知'}</span><i/><span>{captionSummary(project)}</span><i/><span>{referenceOnly?project.reference_tracks.length+' 条参考轨':live.length+' 条字幕'}</span></div></div><div className="heading-actions"><div className={`save-indicator ${saveStatus}`} role="status">{saveStatus==='saving'?<span className="spinner small"/>:<Icon name={saveStatus==='saved'?'check':saveStatus==='dirty'?'clock':'alert'} size={14}/>}{{saved:'所有更改已保存',dirty:'等待保存',saving:'正在保存…',error:'保存未完成',conflict:'版本冲突'}[saveStatus]}<small>v{project.document_revision}</small></div> {project.track.asr?.studio&&<button className="primary" disabled={busy} onClick={async()=>{if(!await save())return;const rows=projectRef.current?.segments.filter(s=>!s.deleted)||[];const pending=rows.filter(s=>s.review_status!=='reviewed'||!s.speaker.trim());if(pending.length){setError('还有 '+pending.length+' 条需要确认说话人和审阅状态。无法辨认时可标为「未确认」。');return;} window.location.href='/api/studio/projects/'+project.project_id+'/handoff';}}><Icon name="download"/>翻译交接包</button>}{thaiDrafts&&project.media&&<button onClick={()=>setDialog('gemini')}><Icon name="folder"/>Gemini 精翻与切片</button>}{thaiDrafts&&<button onClick={async()=>{if(await save())setDialog('review');}}>三稿与特别审查</button>}{!referenceOnly&&<button onClick={()=>setDialog('export')} disabled={busy}><Icon name="download"/>导出字幕</button>}</div></div>
          {thaiDrafts&&<DraftBar key={project.project_id} controller={glosses} save={save} openSettings={()=>void navigate('settings')}/>}
          <section className={`review-grid ${referenceOnly?'reference-only':''} ${speakerPanelOpen?'':'speaker-collapsed'}`}>
            <div className="review-main"><div className="player-panel panel"><div className="panel-heading"><span><Icon name="play" size={14}/>素材预览</span><button className="text-button" onClick={()=>setDialog('relink')} ><Icon name="link" size={13}/>{project.media?'关联媒体':'关联原声'}</button>{project.media?.preview?.status==='ready'&&!mustUsePreview&&<select aria-label="媒体版本" value={usePreview?'preview':'original'} onChange={e=>{setUsePreview(e.target.value==='preview');setMediaError('');}}><option value="original">原媒体</option><option value="preview">兼容预览 · 待核对同步</option></select>}</div><div className={`player-stage ${!project.media?'no-media':''}`}>{project.media&&project.media.status!=='missing'&&!mediaBlocked?<video ref={video} key={project.project_id+project.media.media_id} src={`/api/projects/${project.project_id}/${(usePreview||mustUsePreview)&&project.media.preview?.status==='ready'?'preview-media':'media'}`} playsInline preload="metadata" onTimeUpdate={onTime} onPlay={()=>setPlaying(true)} onPause={()=>setPlaying(false)} onEnded={()=>{setPlaying(false);if(loop&&current&&video.current){video.current.currentTime=cueStart;startVideo();}}} onError={()=>setMediaError('媒体暂时无法播放。可重新关联原文件，或检查是否为浏览器支持的编码。')} onLoadedMetadata={()=>{if(video.current)video.current.playbackRate=speed;}}/>:<div className="media-placeholder"><div className="media-glyph"><Icon name={project.media?'link':'sound'} size={30}/></div><strong>{mediaBlocked?'多音轨媒体':project.media?'媒体需要重新关联':'纯字幕项目'}</strong><p>{mediaBlocked?`请生成所选音轨预览（轨道 #${project.media?.selected_audio_track}），确保试听对应音轨。`:project.media?'关联原媒体后可试听。':'可直接编辑和导出字幕。'}</p>{mediaBlocked&&project.media?.preview?.status==='failed'&&<p>{project.media.preview.error}</p>}{mediaBlocked?<button disabled={busy||['queued','running'].includes(project.media?.preview?.status||'')} onClick={()=>{setUsePreview(true);void mutate('/preview',{});}}>{['queued','running'].includes(project.media?.preview?.status||'')?'正在生成所选音轨预览…':'生成所选音轨预览'}</button>:<button onClick={()=>setDialog('relink')}>{project.media?'重新关联原媒体':'关联原声'}</button>}</div>}{project.media&&project.media.status!=='missing'&&!mediaError&&!mediaBlocked&&playingSegments.length>0&&<div className="subtitle-overlay" role="region" aria-label="当前时间字幕" tabIndex={0}>{playingSegments.map(segment=>{const text=segment.segment_id===selectedId?draft:segment;const speaker=text.speaker||speakerDrafts.labels.get(segment.segment_id);const machine=reviewGlosses?.[segment.segment_id];const legacy=glosses.data?.legacy_values?.[segment.segment_id];const oldDraft=!text.zh_text&&machine?.source!==text.source_text&&legacy?.source===text.source_text;const zh=text.zh_text||(machine?.source===text.source_text?machine.zh:oldDraft?legacy?.zh:'');return <div className="subtitle-overlay-cue" key={segment.segment_id}>{speaker&&<span className="subtitle-speaker">[{speaker}]</span>}<div>{zh||text.source_text||'待听写'}</div>{zh?<small>{oldDraft?'旧版初译 · ':''}{text.source_text}</small>:thaiDrafts&&text.source_text&&<small>待初译</small>}</div>;})}</div>}{mediaError&&<div className="media-warning"><Icon name="alert"/><p>{mediaError}</p><button disabled={busy||['queued','running'].includes(project.media?.preview?.status||'')} onClick={()=>{setUsePreview(true);void mutate('/preview',{});}}>{['queued','running'].includes(project.media?.preview?.status||'')?'正在生成兼容预览…':'生成兼容预览'}</button>{project.media?.preview?.status==='failed'&&<small>{project.media.preview.error}</small>}</div>}</div><div className="player-bottom"><div className="scrubber"><span style={{width:`${Math.min(100,project.media?.duration_ms?playhead/project.media.duration_ms*100:0)}%`}}/><input type="range" aria-label="媒体播放位置" min="0" max={project.media?.duration_ms||1} value={Math.min(playhead,project.media?.duration_ms||1)} disabled={!project.media||!!mediaError||mediaBlocked} onChange={e=>{setLoop(false);if(video.current)video.current.currentTime=+e.target.value/1000;setPlayhead(+e.target.value);}}/></div><div className="player-controls"><div className="transport"><button className="icon-button" disabled={currentIndex<=0} onClick={()=>void selectSegment(live[currentIndex-1].segment_id)} aria-label="上一条"><Icon name="prev" size={17}/></button><button className="play-button" onClick={playCurrent} disabled={!project.media||!!mediaError||mediaBlocked} aria-label={playing?'暂停':loop?'播放当前句':'播放全片'}><Icon name={playing?'pause':'play'} size={16}/></button><button className="icon-button" disabled={currentIndex<0||currentIndex>=live.length-1} onClick={()=>void selectSegment(live[currentIndex+1].segment_id)} aria-label="下一条"><Icon name="chevron" size={17}/></button><span className="time-display">{shortTime(playhead)} <span>/ {shortTime(project.media?.duration_ms||0)}</span></span></div><div className="playback-options"><button className={`icon-button ${loop?'active-text':''}`} onClick={toggleLoop} aria-label="循环当前句" aria-pressed={loop} title="循环当前句 (L)"><Icon name="loop" size={16}/></button><select aria-label="播放速度" value={speed} onChange={e=>{setSpeed(+e.target.value);if(video.current)video.current.playbackRate=+e.target.value;}}>{[0.5,0.75,0.8,1,1.25,1.5].map(v=><option key={v} value={v}>{v}×</option>)}</select>{project.media&&project.media.status!=='missing'&&<a href={'/api/studio/projects/'+project.project_id+'/frame?ms='+Math.floor(playhead)} download>截原画帧</a>}</div></div><div className="player-context"><span><i className="green"/>{loop?'单句循环':'整片播放'}</span>{loop&&<button type="button" className="text-button" onClick={continueMovie}>继续看全片</button>}<label>前后余量 <select value={margin} onChange={e=>setMargin(+e.target.value)} aria-label="播放前后余量">{[0,0.3,0.5,1,2].map(v=><option key={v} value={v}>{v.toFixed(1)} s</option>)}</select></label><ListeningTrack key={project.project_id} video={video} project={project} cue={loop?current:undefined}/><span className="filename" title={project.media?`${project.media.filename} · 音轨 ${project.media.selected_audio_track}`:''}>{project.media?.filename||'未绑定媒体'}</span></div></div></div>
            <div className="editor-panel panel"><div className="panel-heading"><span>当前字幕 <b className="cue-number">{String(currentIndex+1).padStart(3,'0')}</b><span className="muted">/ {String(live.length).padStart(3,'0')}</span></span><button className="text-button" disabled={!current||busy} onClick={()=>setDialog('history')}><Icon name="history" size={14}/>修订</button></div>{current?<><div className="cue-timing"><label><span>入点</span><input aria-label="字幕开始时间" value={draft.start} disabled={busy} onChange={e=>edit({start:e.target.value})} spellCheck={false}/></label><span className="timing-dash">—</span><label><span>出点</span><input aria-label="字幕结束时间" value={draft.end} disabled={busy} onChange={e=>edit({end:e.target.value})} spellCheck={false}/></label><span className="duration">{((current.end_ms-current.start_ms)/1000).toFixed(2)} s</span></div><div className="cue-annotations-editor">{thaiDrafts&&<div className="cue-gloss"><strong>中文初译</strong><p>{glosses.text(current,draft.source_text)||(draft.source_text.trim()?(glosses.data?.state==='partial'?'此句尚无完整初译，可重试或回听。':'此句待初译'):'此处尚无泰文')}</p>{/^[ัิ-ฺ็-๎].{2}/u.test(draft.source_text.trim())&&<small>这句泰文从附着在字母上的符号开始，可能断在词中，请连上一句回听。</small>}</div>}{project.reference_tracks?.length>0&&<CueReferences key={project.project_id+current.segment_id} project={project} cue={current} save={save} onProject={updatedProject} onSeek={seekOriginal}/>}<SpeakerChips options={speakers} value={draft.speaker} disabled={busy} label="当前句说话人" onPick={name=>edit({speaker:name})}/><label className="speaker-field" htmlFor="speaker-editor"><span>说话人 {!draft.speaker&&<small>{speakerDrafts.labels.get(current.segment_id)||'可留空'}</small>}</span><input id="speaker-editor" value={draft.speaker} maxLength={100} disabled={busy} onChange={e=>edit({speaker:e.target.value})} placeholder="如 A、B 或姓名"/></label><label className="speaker-field" htmlFor="addressee-editor"><span>已确认受话人 <small>可留空</small></span><input id="addressee-editor" value={draft.addressee} maxLength={100} disabled={busy} onChange={e=>edit({addressee:e.target.value})} placeholder="这一句对谁说"/></label><div className="listening-flags"><label><input type="checkbox" checked={draft.overlap} disabled={busy} onChange={e=>edit({overlap:e.target.checked})}/>交叠发言</label><label><input type="checkbox" checked={draft.unclear} disabled={busy} onChange={e=>edit({unclear:e.target.checked})}/>听不清</label></div>
                  <div className="production-flags">
                    <label>置信度 <select value={draft.confidence_grade} onChange={e=>edit({confidence_grade:e.target.value as Draft['confidence_grade']})}>
                      {['','A','B','C','D'].map(g=><option value={g} key={g}>{g||'未标注'}</option>)}</select></label>
                    <label><input type="checkbox" checked={draft.special_review} onChange={e=>edit({special_review:e.target.checked})}/>特别审查</label>
                    {(draft.special_review||draft.special_review_note)&&<label>复查问题 <input maxLength={500} value={draft.special_review_note} onChange={e=>edit({special_review_note:e.target.value})}/></label>}
                  </div>{current.risk_flags.some(r=>r==='asr_repetition'||r==='asr_long_segment'||r==='asr_timing_repaired')&&<p className="asr-review-note"><Icon name="alert" size={12}/>{current.risk_flags.filter(r=>r==='asr_repetition'||r==='asr_long_segment'||r==='asr_timing_repaired').map(r=>riskLabels[r]).join(' · ')}，请试听复核。</p>}</div>{thaiDrafts&&project.media&&<SameAudio key={project.project_id+current.segment_id+current.start_ms+'-'+current.end_ms} pid={project.project_id} cue={current} save={save} adopt={source_text=>edit({source_text,review_status:'needs_review'})}/>}<div className="editor-source"><div className="field-heading"><label htmlFor="source-editor">原文 <span>{project.language.toUpperCase()}</span></label></div><textarea ref={sourceEditor} id="source-editor" readOnly={busy} value={draft.source_text} onChange={e=>edit({source_text:e.target.value})} placeholder="输入原语字幕" spellCheck={false}/></div>{<div className="editor-translation"><div className="field-heading"><label htmlFor="zh-editor">中文译文 <span>ZH</span></label><span>{draft.zh_text.length} 字</span></div><textarea ref={zhEditor} id="zh-editor" readOnly={busy} value={draft.zh_text} onChange={e=>edit({zh_text:e.target.value})} placeholder="输入中文译文" spellCheck={false}/></div>}<div className="editor-footer"><div className="edit-tools"><button className="icon-button" title="拆分字幕" aria-label="拆分字幕" disabled={busy} onClick={()=>void startSplit()}><Icon name="split" size={16}/></button><button className="icon-button" title="与下一条合并" aria-label="与下一条合并" disabled={busy||currentIndex>=live.length-1} onClick={()=>void startMerge()}><Icon name="merge" size={16}/></button><button className="icon-button" title="撤销上次项目修改" aria-label="撤销上次项目修改" disabled={busy} onClick={()=>void mutate('/undo',{})}><Icon name="undo" size={16}/></button><span className="divider"/><select aria-label="审阅状态" disabled={busy} value={draft.review_status} onChange={e=>edit({review_status:e.target.value as Draft['review_status']})}>{Object.entries(statusLabels).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></div><button className="review-button" onClick={()=>void markReviewed()} disabled={busy}><Icon name="check" size={15}/>确认已审</button></div></>:referenceOnly?<ArchiveReferences key={project.project_id} tracks={project.reference_tracks} playhead={playhead} seek={seekOriginal}/>:<div className="small-empty">该项目暂无可编辑字幕</div>}</div>
          {!isStudio&&!referenceOnly&&<section className="ai-panel panel"><div className="ai-title"><span className="ai-icon"><Icon name="book" size={17}/></span><div><strong>中文翻译</strong><span>{candidates.length?`${candidates.length} 个待处理`:'暂无候选'}</span></div><span className={`service-status ${aiStatus?.ready?'ready':''}`}><i/>{aiStatus?.ready?'已配置':'未配置'}</span></div><div className="ai-copy">{candidates.length?'对比后采用候选':aiStatus?.ready?'翻译当前句或所选字幕':'配置服务后可生成中文候选'}</div><button className="ai-action" onClick={()=>aiStatus?.ready?void translate():void navigate('settings')} disabled={busy||!current}><Icon name="book" size={15}/>{aiStatus?.ready?(checked.size?`翻译所选 ${checked.size} 条`:'生成译文'):'配置翻译服务'}<Icon name="chevron" size={14}/></button></section>}
          {candidates.length>0&&<div className="candidate-list">{candidates.map(c=><article key={c.candidate_id} className="candidate"><div><span className="candidate-meta">翻译候选 · {c.model||'翻译服务'}</span><p>{c.zh_text||c.text||c.translation||c.content||'（候选无文本）'}</p>{(c.stale||c.status==='stale')&&<span className="risk-chip">版本已变化，需重新核对</span>}{(c.uncertainties||c.issues||c.warnings||[]).length>0&&<small>{(c.uncertainties||c.issues||c.warnings).join(' · ')}</small>}</div><div className="button-row"><button onClick={()=>void candidateAction(c.candidate_id,'reject')} disabled={busy}>暂不采用</button><button className="primary" onClick={()=>void candidateAction(c.candidate_id,'accept')} disabled={busy}><Icon name="check" size={14}/>采用候选</button></div></article>)}</div>}
          {(project.jobs||[]).slice(-3).map(t=><div className={`task-line ${t.status}`} key={t.task_id||t.job_id}><Icon name={['failed','cancelled'].includes(t.status)?'alert':'book'} size={14}/><span>翻译任务 · {({queued:'等待中',waiting:'等待中',pending:'等待中',running:'处理中',completed:'已完成',failed:'失败',cancelled:'已取消'} as Record<string,string>)[t.status]||t.status}</span><small>{t.error||t.message||`${t.next_index??0} / ${(t.request?.segments||[]).length} 条`}</small>{['queued','waiting','pending','running'].includes(t.status)&&<button className="text-button" onClick={()=>void mutate(`/ai/jobs/${t.task_id||t.job_id}/cancel`,{})}>取消任务</button>}{['failed','cancelled'].includes(t.status)&&<button className="text-button" onClick={()=>void mutate(`/ai/jobs/${t.task_id||t.job_id}/retry`,{})}>重试</button>}</div>)}
            </div>
            {!referenceOnly&&<SubtitleList live={live} filtered={filtered} tabs={queueTabs} filter={filter} setFilter={setFilter} group={group} setGroup={setGroup}
              search={search} setSearch={setSearch} checked={checked} setChecked={setChecked} selectedId={selectedId} playingIds={playingIds} highlightedId={highlightedId}
              select={sid=>void selectSegment(sid)} glossText={thaiDrafts?s=>glosses.text(s):undefined} isStudio={isStudio} reviewed={reviewed} riskLabels={riskLabels}
              onReimport={()=>setDialog('reimport')} speakers={speakers} speakerDrafts={speakerDrafts.labels} busy={busy} applyBatch={applyBatch} canUndoBatch={!!lastBatch} undoBatch={()=>void undoBatch()}/>}
            {!referenceOnly&&<aside className={`speaker-panel panel ${speakerPanelOpen?'':'collapsed'}`} aria-label="说话人与声音">
              <div className="panel-heading"><span><Icon name="sound" size={14}/>{speakerPanelOpen&&'说话人与声音'}</span><button className="icon-button" aria-expanded={speakerPanelOpen} title={speakerPanelOpen?'收起说话人面板':'展开说话人面板'} aria-label={speakerPanelOpen?'收起说话人面板':'展开说话人面板'} onClick={()=>{const next=!speakerPanelOpen;setSpeakerPanelOpen(next);localStorage.setItem('subtitle:speaker-panel',next?'1':'0');}}><Icon name={speakerPanelOpen?'chevron':'prev'} size={15}/></button></div>
              {speakerPanelOpen&&<div className="speaker-panel-body">
                {hasVoiceGroups&&<DraftSpeakers key={project.project_id} project={project} controller={speakerDrafts}
                  disabled={busy} selectCue={sid=>void selectSegment(sid)} apply={applySpeakerDraft}/>}
                {current?<>
                <p className="speaker-panel-cue">当前句 <b>{String(currentIndex+1).padStart(3,'0')}</b> · {draft.speaker||speakerDrafts.labels.get(current.segment_id)||'未填说话人'}</p>
                <SpeakerEvidence pid={project.project_id} segment={current} matched={current.voice_evidence?.candidates.length===1 ? Array.from(voiceNames.get(current.voice_evidence.candidates[0])||[]) : []} names={Array.from(new Set(live.map(s=>s.speaker).filter(Boolean)))} assign={speaker=>edit({speaker})} hideChoices/>
                {project.media&&<Voices key={project.project_id} pid={project.project_id} cue={current}
                  documentRevision={project.document_revision} segments={project.segments} disabled={busy} dirty={saveStatus!=='saved'}
                  save={save} onProject={updatedProject} selectCue={sid=>void selectSegment(sid)}
                  pausePlayback={()=>video.current?.pause()}/>}
                {!current.voice_evidence&&!project.media&&<p className="speaker-panel-empty">这条字幕没有声音分人证据。可在左侧直接填说话人，或在字幕列表里多选后批量设定。</p>}
              </>:<p className="speaker-panel-empty">选择一条字幕后显示声音证据与样本库。</p>}</div>}
            </aside>}
          </section>
          {(referenceOnly||project.reference_tracks?.length>0)&&<CaptionLibrary project={project} save={save} onProject={updatedProject} add={()=>setDialog("reimport")}/>}<footer className="page-footer"><button className="text-button" onClick={()=>setDialog('shortcuts')}>键盘快捷键 <kbd>?</kbd></button></footer>
        </>}
      </div>
    </main>
    {notice&&<div className="toast" role="status"><Icon name="check" size={16}/>{notice}</div>}
    {dialog==='folder-import'&&<ImportProjectFolder close={close} updated={async id=>{
      await updateProjectLibrary();
      if (id) { setSourceLibrary(false); await loadProject(id, false); }
    }}
      prepare={id=>void loadProject(id,'intake').then(opened=>{if(opened) close();})}/>}
    {dialog&&dialog!=='folder-import'&&<Modal title={{review:'三稿与特别审查',gemini:'Gemini 精翻与切片',watch:'模型与 Dot 巡查',import:'创建字幕项目',shortcuts:'键盘快捷键',split:'拆分当前字幕',merge:'与下一条合并',export:'导出与交付',history:'修订记录',ai:'确认翻译请求',restore:'恢复项目包',relink:'重新关联媒体',reimport:'外部字幕回导'}[dialog]} close={close} wide={['split','merge','history','ai','reimport','gemini','watch','review','export'].includes(dialog)}>
      {error&&<div className="modal-error" role="alert"><Icon name="alert" size={15}/>{error}</div>}
      {dialog==='import'&&<><div className="import-tabs" role="tablist" aria-label="创建项目方式"><button type="button" role="tab" aria-selected={importMode==='subtitle'} className={importMode==='subtitle'?'active':''} onClick={()=>setImportMode('subtitle')}><Icon name="subtitle" size={16}/>已有字幕</button><button type="button" role="tab" aria-selected={importMode==='transcribe'} className={importMode==='transcribe'?'active':''} onClick={()=>{setImportMode('transcribe');void transcription.refresh();}}><Icon name="sound" size={16}/>从视频识别</button></div>{importMode==='subtitle'?<form onSubmit={importProject}><p className="modal-intro">导入原语字幕，可同时关联视频或音频。</p><details className="import-guidance"><summary>没有原语字幕，或只有机翻字幕？</summary><p>没有字幕：选择「从视频识别」。机翻字幕可在项目中通过「外部字幕回导」加入参考轨。</p><p>也可使用 Subtitle Edit 的 Video → Speech to text，导出 UTF-8 SRT，再选择「外部语音识别」来源导入。</p></details><label className="form-field">项目名称<input name="name" placeholder="输入项目名称" maxLength={160}/></label><label className="file-picker"><Icon name="upload" size={25}/><strong>原语字幕 <span>必选</span></strong><span>SRT / VTT</span><input name="subtitle" type="file" accept=".srt,.vtt" required/></label><label className="form-field">视频或音频 <span className="muted">可选</span><input name="media" type="file" accept="video/*,audio/*,.mkv,.mov,.mp4,.mp3,.wav,.m4a"/></label><div className="form-grid"><label className="form-field">字幕语言<select name="language" defaultValue="unknown"><option value="unknown">尚未确认</option><option value="th">泰语</option><option value="en">英语</option><option value="th-en">泰英混合</option><option value="zh-Hans">简体中文</option><option value="ja">日语</option><option value="ko">韩语</option></select></label><CaptionOriginFields/></div><label className="form-field">选定音轨索引 <span className="muted">可选，默认首条音轨</span><input name="audio_track" type="number" min="0" step="1" placeholder="留空使用首条音轨"/></label><p className="fine-print">同版官方泰文可以建立待听校稿。仅有官方英中译轨时，请在素材工作台听写泰语，并把译轨留作译后人工质检。</p><div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy} type="submit">{busy?'正在导入…':'创建项目'}<Icon name="chevron" size={15}/></button></div></form>:<><TranscriptionForm controller={transcription} onSubmitted={()=>setNotice('本地转写任务已提交，可继续审阅当前项目')}/><TranscriptionTasks controller={transcription} onOpen={id=>void openTranscriptionProject(id)} currentProjectId={project?.project_id} opening={busy}/><p className="asr-background-note">任务完成后，点击「打开项目」开始审阅。</p></>}</>}

      {dialog==='shortcuts'&&<><p className="modal-intro">在输入框内保留常规文字编辑行为；保存快捷键始终可用。</p><div className="shortcut-list">{[['Space','播放 / 暂停（保留当前位置）'],['↑ / K','上一条字幕'],['↓ / J','下一条字幕'],['L','切换逐句循环'],['⌘ S','立即保存'],['⌘ Enter','标记当前句已审阅'],['⌘ Z','撤销上次项目操作（输入框外）'],['1–9','设说话人：有勾选时批量，否则改当前句'],['Shift / Ctrl + 点击','在字幕列表中连选 / 多选'],['Esc','清空勾选 · 关闭弹窗'],['?','打开快捷键说明']].map(([key,label])=><div key={key}><span>{label}</span><kbd>{key}</kbd></div>)}</div></>}
      {dialog==='split'&&current&&<form onSubmit={async e=>{e.preventDefault();const split=parseTime(splitText.time);if(split===null||split<=current.start_ms||split>=current.end_ms){setError('拆分点必须位于当前字幕的开始与结束之间。');return;}const r=await mutate('/split',{segment_id:current.segment_id,base_revision:current.revision,parts:[{start_ms:current.start_ms,end_ms:split,source_text:splitText.source1,zh_text:splitText.zh1},{start_ms:split,end_ms:current.end_ms,source_text:splitText.source2,zh_text:splitText.zh2}]});if(r){close();setNotice('字幕已拆分，原条目保留在修订历史中');}}}><p className="modal-intro">确认两部分文字与拆分时间。默认时间为中点，需试听校准。</p><label className="form-field">拆分时间<input value={splitText.time} onChange={e=>setSplitText({...splitText,time:e.target.value})}/></label><div className="form-grid">{[1,2].map(n=><div key={n}><h3>第 {n} 部分</h3><label className="form-field">原文<textarea required value={splitText[`source${n}` as 'source1'|'source2']} onChange={e=>setSplitText({...splitText,[`source${n}`]:e.target.value})}/></label><label className="form-field">中文<textarea value={splitText[`zh${n}` as 'zh1'|'zh2']} onChange={e=>setSplitText({...splitText,[`zh${n}`]:e.target.value})}/></label></div>)}</div><div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy}>确认拆分</button></div></form>}
      {dialog==='merge'&&current&&live[currentIndex+1]&&<form onSubmit={async e=>{e.preventDefault();const next=live[currentIndex+1];const r=await mutate('/merge',{segment_ids:[current.segment_id,next.segment_id],base_revisions:{[current.segment_id]:current.revision,[next.segment_id]:next.revision},source_text:mergeText.source,zh_text:mergeText.zh});if(r){close();setNotice('相邻字幕已合并，可通过撤销恢复');}}}><p className="modal-intro">合并第 {currentIndex+1} 与第 {currentIndex+2} 条。请确认合并后的完整文字。</p><div className="info-box mono">{timecode(current.start_ms)} → {timecode(live[currentIndex+1].end_ms)}</div><label className="form-field">合并后的原文<textarea required value={mergeText.source} onChange={e=>setMergeText({...mergeText,source:e.target.value})}/></label><label className="form-field">合并后的中文<textarea value={mergeText.zh} onChange={e=>setMergeText({...mergeText,zh:e.target.value})}/></label><div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy}>确认合并</button></div></form>}
      {dialog==='export'&&project&&<><StationExport project={project} save={save}/><div className="export-summary"><h3>{project.name}</h3><p>{reviewed} / {live.length} 条已审阅 · 文档版本 {project.document_revision}</p></div>{reviewed<live.length&&<div className="info-box amber-box"><Icon name="alert" size={16}/>包含未审阅字幕，将标记为草稿。</div>}<form onSubmit={exportForm}><div className="form-grid"><label className="form-field">导出内容<select name="mode"><option value="bilingual">双语 · 原文 + 中文</option><option value="zh">仅中文</option><option value="source">仅原文</option></select></label><label className="form-field">字幕格式<select name="format"><option value="srt">SRT</option><option value="vtt">WebVTT</option></select></label></div><label className="export-speakers"><input type="checkbox" name="include_speakers"/>在字幕文字中显示说话人</label><p className="fine-print">勾选后，已填写的说话人将作为 [说话人] 标签加入字幕。</p><p className="fine-print">包含字幕与版本清单，使用导出时的项目版本。</p><button className="primary full-width" disabled={busy}><Icon name="download" size={16}/>导出字幕与来源清单</button></form><div className="export-package"><div><strong>可恢复项目包</strong><p>包含字幕、修订、候选与术语，不包含媒体。</p></div><button disabled={busy} onClick={()=>void download(`/projects/${project.project_id}/backup`,`${project.name}-project.zip`)}>下载项目包</button></div></>}
      {dialog==='history'&&<><p className="modal-intro">查看修改记录，或撤销最近一次操作。</p><div className="history-list">{[...(project?.revisions||[])].reverse().slice(0,80).map((r,i)=><article key={r.revision_id||r.transaction_id||i}><div><strong>{r.reason||r.operation||'项目修改'}</strong><small>{r.actor||'human'} · {r.created_at||r.timestamp||r.at}</small></div><span className="mono">{(r.transaction_id||'').slice(0,8)}</span><details><summary>查看修改内容</summary><pre>{JSON.stringify(r.changes||r,null,2)}</pre></details></article>)}{!project?.revisions?.length&&<div className="small-empty">尚无修订记录</div>}</div><div className="modal-actions"><button disabled={busy} onClick={()=>void mutate('/undo',{})}><Icon name="undo" size={15}/>撤销最近可撤销操作</button></div></>}
      {dialog==='gemini'&&project&&<GeminiHandoff key={project.project_id} project={project} save={save}/>}
      {dialog==='watch'&&<ModelWatch/>}
      {dialog==='review'&&project&&<GeminiReviewDiff project={project} save={save} onProject={updatedProject} onSeek={seekOriginal}/>}
      {dialog==='ai'&&aiPreview&&<><p className="modal-intro">发送 {aiPreview.selected_ids.length} 条字幕、上下文及术语表。不上传媒体，调用可能产生费用。</p><div className="info-box">服务：{aiStatus?.provider||'已配置服务'} · 模型：{aiStatus?.model||'配置模型'}。结果保存为待采用候选。</div><details open className="request-preview"><summary>查看完整请求</summary><pre>{JSON.stringify(aiPreview.payload||aiPreview.request||aiPreview,null,2)}</pre></details><div className="modal-actions"><button onClick={close}>取消</button><button className="primary" disabled={busy||!aiStatus?.ready} onClick={()=>void createJob()}><Icon name="book" size={15}/>确认并发送</button></div></>}
      {dialog==='restore'&&<form onSubmit={e=>void fileAction(e,'restore')}><p className="modal-intro">导入 ZIP 或 JSON，恢复为独立项目并保留修订记录。</p><label className="file-picker"><Icon name="upload" size={25}/><strong>选择项目包</strong><input name="file" type="file" accept=".zip,.json" required/></label><div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy}>{busy?'正在恢复…':'恢复项目'}</button></div></form>}
      {dialog==='relink'&&<form onSubmit={e=>void fileAction(e,'relink')}>{project?.media?<><p className="modal-intro">选择原媒体文件，指纹一致后重新关联。</p><div className="info-box"><strong>{project.media.filename}</strong><code>{project.media.sha256}</code></div></>:<><p className="modal-intro">选择与这份字幕对应的原片。关联后可逐轨确认版本并回听原声。</p><input type="hidden" name="bind_first" value="true"/><label className="form-field">原声音轨索引<input name="audio_track" type="number" min="0" placeholder="默认首条音轨"/></label></>}<label className="form-field">原媒体文件<input type="file" name="media" required accept="video/*,audio/*,.mkv,.mov,.mp4"/></label><div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy}>校验并关联</button></div></form>}
      {dialog==='reimport'&&<form onSubmit={e=>void fileAction(e,reimportPreview?'reference-tracks':'reimport-preview')}><p className="modal-intro">检查字幕差异后保存为参考轨，不覆盖当前字幕。</p><label className="form-field">外部字幕<input name="subtitle" type="file" accept=".srt,.vtt" required onChange={()=>setReimportPreview(null)}/></label><div className="form-grid"><label className="form-field">参考轨语言<select name="language" defaultValue="unknown"><option value="unknown">待确认</option><option value="th">泰语</option><option value="en">英语 · 只读质检</option><option value="zh-Hans">简体中文 · 译后质检</option><option value="zh-Hant">繁体中文 · 译后质检</option></select></label><CaptionOriginFields hasMedia={!!project?.media}/></div><label className="form-field">导出清单 <span className="muted">可选</span><input name="manifest" type="file" accept=".json" onChange={()=>setReimportPreview(null)}/></label>{reimportPreview&&<div className="request-preview"><div className="info-box">{reimportPreview.reason||'当前字幕无法验证完整身份映射，将作为独立参考轨保存。'}</div><h3>差异预览 · {reimportPreview.segments?.length||0} 条字幕</h3><pre>{JSON.stringify(reimportPreview.differences||reimportPreview.segments,null,2)}</pre></div>}<div className="modal-actions"><button type="button" onClick={close}>取消</button><button className="primary" disabled={busy}>{reimportPreview?'保存为参考轨':'检查差异'}</button></div></form>}
    </Modal>}
  </div>;
}
