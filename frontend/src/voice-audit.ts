export const auditLabels = {
  conflict: '姓名冲突', suggestion: '待确认候选', timing: '时轴与叠话',
  unknown: '未确认', match: '与标注一致',
};
export type AuditStatus = keyof typeof auditLabels;
export type AuditRow = {
  sid: string; start_ms: number; end_ms: number; speaker: string;
  status: AuditStatus; candidate: string | null; reason: string; sample_id: string | null; sample_tone?: string;
  scores: {model: string; name: string; score: number; margin: number}[];
};
type AuditCursor = {offset: number; document_revision?: number; library_revision?: string};
export type AuditPage = {
  document_revision: number; library_revision: string;
  total: number; next_offset: number | null; rows: AuditRow[];
};

// A page must belong to the same saved document and reference library as the first.
export async function* auditPages(
  revision: number, signal: AbortSignal, read: (cursor: AuditCursor) => Promise<AuditPage>,
) {
  let cursor: AuditCursor = {offset: 0};
  let total: number | undefined;
  while (!signal.aborted) {
    const page = await read(cursor);
    if (signal.aborted) return;
    if (page.document_revision !== revision ||
        (cursor.library_revision !== undefined && page.library_revision !== cursor.library_revision)) {
      throw new Error('字幕或声音样本已更新，请重新复核。');
    }
    total ??= page.total;
    const next = page.next_offset;
    const end = cursor.offset + page.rows.length;
    if (total !== page.total || end > total || (next === null ? end !== total : next !== end || next <= cursor.offset)) {
      throw new Error('复核进度异常，请重新开始。');
    }
    yield page;
    if (next === null) return;
    cursor = {offset: next, document_revision: revision, library_revision: page.library_revision};
  }
}
