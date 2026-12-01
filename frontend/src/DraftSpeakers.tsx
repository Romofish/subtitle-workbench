import { useEffect, useMemo, useState } from 'react';
import type { Project } from './types';
import { api, ApiError, shortTime } from './ui';

type SpeakerGroup = {
  cluster_id: string; total_cues: number; unassigned_cues: number; suggestion: string | null;
  basis: 'reviewed' | 'unidentified' | 'conflicting'; representative_sid: string; draft_cue_ids: string[];
};
type SpeakerPreview = {document_revision: number; groups: SpeakerGroup[]; unresolved_cues: number};
type VoiceMatch = {cluster_id: string; candidate: string | null; sample_id?: string};
type VoiceMatches = {document_revision: number; clusters: VoiceMatch[]};
export type DraftSpeakerAssignment = {base_document_revision: number; assignments: {cluster_id: string; speaker: string}[]};

const groupName = (id: string) => '声音组 ' + id.replace(/^(?:speaker|spk)[_ -]*/i, '');

export function useDraftSpeakers(pid?: string, revision?: number) {
  const [preview, setPreview] = useState<{pid: string; data: SpeakerPreview}>();
  const [matches, setMatches] = useState<{pid: string; data: VoiceMatches}>();
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const path = pid ? `/studio/projects/${pid}/draft-speakers` : '';
  useEffect(() => {
    if (!pid) return;
    const abort = new AbortController();
    setError('');
    api<SpeakerPreview>(path, {signal: abort.signal}).then(data => {
      if (!abort.signal.aborted) setPreview({pid, data});
    }).catch(e => {if (!abort.signal.aborted) setError(e instanceof Error ? e.message : String(e));});
    return () => abort.abort();
  }, [pid, path, revision, refresh]);

  const data = preview?.pid === pid && preview?.data.document_revision === revision ? preview?.data : undefined;
  const currentMatches = matches?.pid === pid && matches?.data.document_revision === revision ? matches?.data : undefined;
  const byGroup = useMemo(() => new Map(currentMatches?.clusters.map(item => [item.cluster_id, item])), [currentMatches]);
  const labels = useMemo(() => {
    const result = new Map<string, string>();
    for (const item of data?.groups || []) {
      const name = item.suggestion || byGroup.get(item.cluster_id)?.candidate;
      const label = name ? `${name}（建议）` : groupName(item.cluster_id);
      for (const sid of item.draft_cue_ids) result.set(sid, label);
    }
    return result;
  }, [data, byGroup]);

  return {data, error, labels, byGroup, reload: () => setRefresh(n => n + 1), setMatches};
}

type Props = {
  project: Project; controller: ReturnType<typeof useDraftSpeakers>; disabled: boolean;
  selectCue: (sid: string) => void; apply: (pid: string, body: DraftSpeakerAssignment) => Promise<number | undefined>;
};

export function DraftSpeakers({project, controller, disabled, selectCue, apply}: Props) {
  const {data, error, byGroup, reload, setMatches} = controller;
  const [entered, setEntered] = useState<Record<string, string>>({});
  const [running, setRunning] = useState<'match' | 'apply'>();
  const [message, setMessage] = useState('');
  const [actionError, setActionError] = useState('');
  const groups = data?.groups.filter(group => group.unassigned_cues > 0) || [];
  const numbered = groups.reduce((count, group) => count + group.draft_cue_ids.length, 0);
  const name = (group: SpeakerGroup) => entered[group.cluster_id] ?? group.suggestion ?? byGroup.get(group.cluster_id)?.candidate ?? '';
  const namedGroups = groups.filter(group => group.draft_cue_ids.length && name(group).trim());
  const toApply = namedGroups.reduce((count, group) => count + group.draft_cue_ids.length, 0);
  const segments = useMemo(() => new Map(project.segments.map(cue => [cue.segment_id, cue])), [project.segments]);
  const available = !disabled && !running;
  const canMatch = groups.some(group => group.basis === 'unidentified' && group.draft_cue_ids.length)
    && !!project.media?.sha256 && project.media.status !== 'missing' && project.media.selected_audio_track != null;

  async function matchVoices() {
    setRunning('match'); setActionError(''); setMessage('');
    try {
      const samples = await api<unknown[]>('/studio/voice-samples');
      if (!samples.length) {
        setMessage('还没有登记的声音样本，可以试听代表句后填名。');
        return;
      }
      const matches = await api<VoiceMatches>(`/studio/projects/${project.project_id}/voice-match-clusters`, {
        method: 'POST', body: JSON.stringify({include_same_media: false}),
      });
      if (matches.document_revision !== project.document_revision) {
        reload();
        throw new Error('项目已更新，请重新匹配声音。');
      }
      const eligible = new Set(groups.filter(group => group.basis === 'unidentified' && group.draft_cue_ids.length)
        .map(group => group.cluster_id));
      const clusters = matches.clusters.filter(item => eligible.has(item.cluster_id) && item.candidate);
      setMatches({pid: project.project_id, data: {...matches, clusters}});
      setMessage(clusters.length ? `已找到 ${clusters.length} 组音色候选。` : '登记样本未匹配到这些声音组。');
    } catch (e) {setActionError(e instanceof Error ? e.message : String(e));}
    finally {setRunning(undefined);}
  }

  async function applyNames() {
    if (!data || !namedGroups.length) return;
    setRunning('apply'); setActionError(''); setMessage('');
    try {
      const assignments = namedGroups.map(group => ({cluster_id: group.cluster_id, speaker: name(group).trim()}));
      const applied = await apply(project.project_id, {base_document_revision: data.document_revision, assignments});
      if (applied !== undefined) setMessage(`已填入 ${applied} 句待复核说话人。`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) reload();
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {setRunning(undefined);}
  }

  return <details className="draft-speakers">
    <summary>说话人初稿{data && numbered > 0 && ` · ${numbered} 句可分组`}</summary>
    {error ? <p role="alert">{error} <button type="button" className="text-button" onClick={reload}>重试</button></p>
      : !data && <p role="status">正在读取声音组…</p>}
    {numbered > 0 && <p>试听每组代表句，核对后可一次采用各组姓名。</p>}
    {canMatch && <button type="button" disabled={!available} onClick={() => void matchVoices()}>
      {running === 'match' ? '正在匹配声音…' : '匹配已登记声音'}
    </button>}
    {groups.map(group => {
      const label = groupName(group.cluster_id);
      const representative = segments.get(group.representative_sid);
      const match = byGroup.get(group.cluster_id);
      return <div className="draft-speaker-group" key={group.cluster_id}>
        <strong>{label}<small>{group.unassigned_cues} 句待填</small></strong>
        {group.basis === 'conflicting' && <p>本片已有不同标记，需分开核对。</p>}
        {group.suggestion && <p>本片同组已审为 {group.suggestion}</p>}
        {match?.candidate && <p>登记音色候选 · {match.candidate}</p>}
        {representative && <button type="button" className="text-button" disabled={!available}
          onClick={() => selectCue(representative.segment_id)}>定位代表句 {shortTime(representative.start_ms)}</button>}
        {match?.sample_id && <audio controls preload="none" aria-label={'登记原声 ' + match.candidate}
          src={'/api/studio/voice-samples/' + match.sample_id + '/audio'}/>}
        {group.draft_cue_ids.length > 0 && <input aria-label={`${label}的说话人`} placeholder="填写说话人"
          value={name(group)} maxLength={100} disabled={!available}
          onChange={event => setEntered({...entered, [group.cluster_id]: event.target.value})}/>}
      </div>;
    })}
    {numbered > 0 && <button type="button" className="primary" disabled={!available || !toApply} onClick={() => void applyNames()}>
      {running === 'apply' ? '正在采用…' : toApply ? `采用 ${toApply} 句说话人` : '采用各组说话人'}
    </button>}
    {!!data?.unresolved_cues && <p>{data.unresolved_cues} 句需单独辨认。</p>}
    {data && !groups.length && !data.unresolved_cues && <p>当前没有可批填的空白说话人。</p>}
    {message && <p role="status">{message}</p>}{actionError && <p role="alert">{actionError}</p>}
  </details>;
}
