"""SQLite-backed project documents with atomic history and optimistic edits."""
from __future__ import annotations

import copy
from contextlib import closing
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException


ANNOTATION_DEFAULTS = {'speaker': '', 'addressee': '', 'overlap': False, 'unclear': False,
                       'confidence_grade': '', 'special_review': False, 'special_review_note': '',
                       'kind': 'dialogue', 'review_note': ''}


def normalize_annotations(project: dict) -> dict:
    """Add optional annotation defaults without rewriting old revision numbers."""
    def fill(item):
        if isinstance(item, dict):
            for name, value in ANNOTATION_DEFAULTS.items():
                item.setdefault(name, value)

    project.setdefault('kb_tags', ['LenaMiu', '通用'])
    project.setdefault('episode_note', '')
    for item in project.get('segments', []):
        fill(item)
    for index, track in enumerate(project.setdefault('reference_tracks', [])):
        if not track.get('track_id'):
            seed = f"{project['project_id']}/reference/{index}/{track.get('sha256', '')}"
            track['track_id'] = str(uuid.uuid5(uuid.NAMESPACE_URL, seed))
        for item in track.get('segments', []):
            fill(item)
    for transaction in project.get('revisions', []):
        for change in transaction.get('changes', []):
            fill(change.get('before'))
            fill(change.get('after'))
    return project


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    return str(uuid.uuid4())


def data_dir() -> Path:
    path = Path(os.getenv('SUBTITLE_DATA_DIR', str(Path(__file__).resolve().parents[2] / '.workbench-data'))).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(data_dir() / 'workbench.sqlite3', timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA busy_timeout=20000')
    connection.execute('CREATE TABLE IF NOT EXISTS projects (project_id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL, document TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS removed_projects (project_id TEXT PRIMARY KEY, removed_at TEXT NOT NULL)')
    return connection


class Conflict(HTTPException):
    def __init__(self, message: str, current_revision: int | None = None):
        detail: dict[str, Any] = {'message': message}
        if current_revision is not None:
            detail['current_revision'] = current_revision
        super().__init__(409, detail)


def _read(conn: sqlite3.Connection, project_id: str) -> dict:
    row = conn.execute('SELECT document FROM projects WHERE project_id=?', (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Project not found')
    return normalize_annotations(json.loads(row['document']))


def read_project(project_id: str) -> dict:
    with closing(connect()) as conn:
        return _read(conn, project_id)


def awaiting_archive_analysis(project: dict) -> bool:
    return bool(project.get('archive_source')) and project['track']['source_type'] == 'unknown' and not project['segments']


def create_project(project: dict, restore_extra=None, *, reuse_media=False) -> dict:
    normalize_annotations(project)
    with closing(connect()) as conn:
        if reuse_media:
            conn.execute('BEGIN IMMEDIATE')
            match = conn.execute('''
                SELECT p.project_id, r.removed_at FROM projects p
                LEFT JOIN removed_projects r USING (project_id)
                WHERE json_extract(p.document, '$.media.sha256') = ?
                ORDER BY r.removed_at IS NOT NULL, p.updated_at DESC LIMIT 1
            ''', (project['media']['sha256'],)).fetchone()
            if match:
                return dict(match)
        conn.execute('INSERT INTO projects VALUES (?,?,?,?)', (project['project_id'], project['name'], project['updated_at'], json.dumps(project, ensure_ascii=False)))
        if restore_extra is not None:
            restore_extra(conn, project['project_id'])
        conn.commit()
    return project


def linked_projects() -> dict:
    with closing(connect()) as conn:
        rows = conn.execute('''
            SELECT p.project_id, r.removed_at, json_extract(p.document, '$.media.path') AS path,
                   json_extract(p.document, '$.media.linked_stat') AS linked_stat
            FROM projects p LEFT JOIN removed_projects r USING (project_id)
            WHERE json_type(p.document, '$.media.linked_stat') = 'array'
              AND json_type(p.document, '$.media.path') = 'text'
            ORDER BY r.removed_at IS NOT NULL, p.updated_at DESC
        ''')
        result = {}
        for row in rows:
            result.setdefault((os.path.normcase(row['path']), *json.loads(row['linked_stat'])), dict(row))
        return result


def set_project_removed(project_id: str, removed: bool) -> None:
    with closing(connect()) as conn, conn:
        if not conn.execute('SELECT 1 FROM projects WHERE project_id=?', (project_id,)).fetchone():
            raise HTTPException(404, '找不到项目')
        if removed:
            conn.execute('INSERT OR IGNORE INTO removed_projects VALUES (?, ?)', (project_id, now()))
        else:
            conn.execute('DELETE FROM removed_projects WHERE project_id=?', (project_id,))


def list_projects(*, include_removed=False) -> list[dict]:
    with closing(connect()) as conn:
        docs = [(json.loads(row['document']), row['removed_at']) for row in conn.execute('''
            SELECT p.document, r.removed_at FROM projects p LEFT JOIN removed_projects r USING (project_id)
            WHERE ? OR r.removed_at IS NULL ORDER BY p.updated_at DESC
        ''', (include_removed,))]
    return [
        {key: p.get(key) for key in ('project_id', 'name', 'document_revision', 'created_at', 'updated_at', 'media', 'archive_source')} | {
            'segment_count': sum(not s.get('deleted') for s in p['segments']),
            'reviewed_count': sum(not s.get('deleted') and s['review_status'] == 'reviewed' for s in p['segments']),
            'reference_count': len(p.get('reference_tracks', [])), 'removed_at': removed_at,
        } for p, removed_at in docs
    ]


def segment(project: dict, segment_id: str, include_deleted: bool = False) -> dict:
    found = next((s for s in project['segments'] if s['segment_id'] == segment_id), None)
    if found is None or (found.get('deleted') and not include_deleted):
        raise HTTPException(404, 'Segment not found or has been replaced')
    return found


def check_revision(value: dict, base_revision: int) -> None:
    if value['revision'] != base_revision:
        raise Conflict('This subtitle has changed. Reload before saving.', value['revision'])


def mutate_project(project_id: str, actor: str, reason: str, callback: Callable[[dict], Any], undoable: bool = True) -> dict:
    conn = connect()
    try:
        conn.execute('BEGIN IMMEDIATE')
        project = _read(conn, project_id)
        before = copy.deepcopy(project)
        result = callback(project)
        from .subtitles import refresh_risks
        refresh_risks(project)
        project['document_revision'] = before['document_revision'] + 1
        project['updated_at'] = now()
        old = {s['segment_id']: s for s in before['segments']}
        new = {s['segment_id']: s for s in project['segments']}
        changes = []
        for sid in old.keys() | new.keys():
            if ({k: v for k, v in old.get(sid, {}).items() if k != 'risk_flags'} != {k: v for k, v in new.get(sid, {}).items() if k != 'risk_flags'}):
                changes.append({'segment_id': sid, 'before': old.get(sid), 'after': copy.deepcopy(new.get(sid))})
        old_candidates = {c['candidate_id']: c for c in before.get('candidates', [])}
        new_candidates = {c['candidate_id']: c for c in project.get('candidates', [])}
        candidate_changes = [{'candidate_id': cid, 'before': old_candidates.get(cid), 'after': copy.deepcopy(new_candidates.get(cid))} for cid in old_candidates.keys() | new_candidates.keys() if old_candidates.get(cid) != new_candidates.get(cid)]
        transaction = {'candidate_changes': candidate_changes, 'transaction_id': uid(), 'actor': actor, 'reason': reason, 'created_at': now(), 'document_revision': project['document_revision'], 'changes': changes, 'undoable': bool(undoable and changes), 'undone_by': None}
        project.setdefault('revisions', []).append(transaction)
        conn.execute('UPDATE projects SET name=?, updated_at=?, document=? WHERE project_id=?', (project['name'], project['updated_at'], json.dumps(project, ensure_ascii=False), project_id))
        conn.commit()
        if isinstance(result, dict):
            result = {**result, 'transaction_id': transaction['transaction_id']}
        return {'project': project, 'result': result}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def consistent_backup(destination: Path) -> None:
    with closing(connect()) as source, closing(sqlite3.connect(destination)) as target:
        source.backup(target)
