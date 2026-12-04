export type Segment = {
  segment_id: string; start_ms: number; end_ms: number; source_text: string; zh_text: string;
  voice_evidence?: {candidates:string[]; flags?:string[]; mix_text?:string; stem:string|null; has_stems?:boolean; start_ms:number; end_ms:number};
  speaker: string; addressee: string; overlap: boolean; unclear: boolean; asr_warnings?: string[];
  confidence_grade: ''|'A'|'B'|'C'|'D'; special_review: boolean; special_review_note: string;
  review_note?: string; kind?: string;
  revision: number; source_revision: number; review_status: 'unreviewed' | 'needs_review' | 'reviewed';
  translation_stale: boolean; manual_zh: boolean; deleted: boolean; parent_ids: string[]; risk_flags: string[];
};
export type Media = { media_id: string; filename: string; sha256: string; duration_ms: number | null; selected_audio_track: number; requires_audio_preview?: boolean; audio_track_count?: number; status: string; path?: string; url?: string; preview?: {status:string;url?:string;error?:string;verification?:string} };
export type ArchiveSource = { date: string | null; platform: 'YouTube' | 'CH3+' | '本地'; folder?: string };
export type ReferenceTrack = {
  track_id: string; filename: string; language: string; source_type: string; segments?: Segment[];
  name?: string; source_note?: string; sha256?: string; media_sha256?: string;
};
export type Project = {
  project_id: string; name: string; document_revision: number; language: string; updated_at: string;
  archive_source?: ArchiveSource | null;
  kb_tags?: string[]; episode_note?: string;
  media: Media | null; glossary_version: number; glossary: {source: string; target: string; note?: string}[];
  track: {asr?:{studio?:{source_id?:string;preprocessing?:string;draft_provider?:string}}; source_type: string; filename: string; language: string; source_note?: string};
  segments: Segment[]; candidates: any[]; jobs: any[]; revisions: any[]; reference_tracks: ReferenceTrack[];
};
export type ProjectSummary = {
  project_id: string; name: string; document_revision: number; segment_count: number; reviewed_count: number;
  created_at: string; updated_at: string; removed_at: string | null; reference_count: number;
  media: Media | null; archive_source?: ArchiveSource | null;
};
export type Draft = Pick<Segment, 'source_text' | 'zh_text' | 'review_status' | 'speaker' | 'addressee' | 'overlap' | 'unclear' | 'confidence_grade' | 'special_review' | 'special_review_note'> & {start: string; end: string};

export type TranscriptionStatus = {
  ready: boolean;
  engine?: string;
  model?: string;
  model_label?: string;
  reasons: string[];
  local: boolean;
};

export type TranscriptionTask = {
  task_id: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  stage: string;
  progress: number;
  filename: string;
  name: string;
  language: string;
  error?: string | null;
  project_id?: string | null;
  input_project_id?: string;
  created_at: string;
  updated_at: string;
};
