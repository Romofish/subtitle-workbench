"""Preserve subtitle provenance separately from the editable Thai listening draft."""
from copy import deepcopy
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .store import Conflict, mutate_project, now, uid


SourceType = Literal['official', 'platform_regular', 'platform_auto', 'auto_translation',
                     'external_asr', 'local_asr', 'human_import', 'unknown']
router = APIRouter(prefix='/api/projects/{pid}/reference-tracks')


def thai_caption(language):
    return str(language or '').strip().lower().replace('_','-').split('-')[0] in ('th','tha')


def edition_hash(project, confirmed):
    return ((project.get('media') or {}).get('sha256') or '') if confirmed else ''


def check_origin(origin, note, *, imported=None):
    if origin != 'official':
        return
    if not note.strip():
        raise HTTPException(422, '请填写官方发布方或可核对的出处。')
    if imported in ('platform_auto', 'auto_translation', 'external_asr', 'local_asr'):
        raise HTTPException(422, '此轨来自自动识别或自动翻译。如已取得官方版本，请另加一条字幕轨。')


def preserve_imported_track(project, same_edition):
    source = project['track']
    if source['source_type'] not in ('official', 'platform_regular', 'platform_auto', 'auto_translation'):
        return
    track = {**source, 'track_id': uid(), 'segments': deepcopy(project['segments']), 'created_at': now(),
             'media_sha256': edition_hash(project, same_edition)}
    source['reference_track_id'] = track['track_id']
    if source['source_type'] == 'official' and thai_caption(source.get('language')):
        source['official_draft_origin'] = True
    project['reference_tracks'].append(track)
    if source['source_type'] == 'auto_translation' or (source['source_type'] == 'official' and not thai_caption(source.get('language'))):
        # Create the Thai working track only when a Thai source becomes available.
        project['segments'] = []
        project['language'] = 'unknown'
        project['track'] = {'track_id': uid(), 'language':'unknown', 'filename':'', 'source_type':'unknown',
                            'media_id':source.get('media_id'), 'confidence':'unknown'}


class Provenance(BaseModel):
    base_revision: int = Field(ge=1)
    source_type: SourceType
    language: str = Field(min_length=1,max_length=32)
    source_note: str = Field(default='',max_length=1200)
    same_edition: bool = False


def reference(project, track_id):
    for track in project.get('reference_tracks', []):
        if track.get('track_id') == track_id:
            return track
    raise HTTPException(404,'找不到所选字幕参考轨。')


@router.patch('/{track_id}/provenance')
def set_provenance(pid: str, track_id: str, body: Provenance):
    def change(project):
        if project['document_revision'] != body.base_revision:
            raise Conflict('项目已变更，请刷新后再确认字幕出处。',project['document_revision'])
        track = reference(project,track_id)
        # Preserve the downloader/importer's original classification if the user changes it.
        track.setdefault('imported_source_type',track.get('original_source_type') or track.get('source_type','unknown'))
        check_origin(body.source_type, body.source_note, imported=track['imported_source_type'])
        if body.same_edition and not edition_hash(project, True):
            raise HTTPException(422, '请先关联本期原片，再确认版本。')
        track.update(source_type=body.source_type,language=body.language.strip(),source_note=body.source_note.strip(),
                     media_sha256=edition_hash(project,body.same_edition),confidence='user_declared')
        primary = project.get('track',{})
        if primary.get('reference_track_id') == track_id:
            if 'official' in (primary.get('source_type'), track['source_type']):
                primary['official_draft_origin'] = True
            primary.update(source_type=track['source_type'],language=track['language'],source_note=track['source_note'])
            project['language'] = track['language']
        return {'track_id':track_id}
    return mutate_project(pid,'human','confirm_caption_provenance',change,undoable=False)


class StartFromReference(BaseModel):
    base_revision: int = Field(ge=1)


@router.post('/{track_id}/start-thai-draft')
def start_from_reference(pid: str, track_id: str, body: StartFromReference):
    """Use a confirmed reference in an empty media project without replacing existing editorial work."""
    from .subtitles import new_segment

    def change(project):
        if project['document_revision'] != body.base_revision or project.get('segments'):
            raise Conflict('项目已有工作稿或有新修改，请在逐句页对照。',project['document_revision'])
        track = reference(project,track_id)
        digest = edition_hash(project,True)
        from .studio_official_refs import official_thai, reference_text, timed
        if not (official_thai(track) and digest and track.get('media_sha256')==digest):
            raise HTTPException(422,'请先确认同版官方泰文及原片。')
        media=project['media']
        from .media import linked_media_available
        if not linked_media_available(media) or media.get('status')=='missing' or media.get('selected_audio_track') is None:
            raise HTTPException(422,'请先关联原片并选择泰语原声音轨。')
        cues=[new_segment(row['start_ms'],row['end_ms'],reference_text(row)) for row in track.get('segments',[])
              if timed(row) and reference_text(row).strip()]
        if not cues:
            raise HTTPException(422,'参考轨中没有可以听校的字幕。')
        project['segments']=cues
        project['language']=track['language']
        project['track']={k:track[k] for k in ('language','source_type','filename','source_note','sha256') if k in track}
        project['track'].update(track_id=uid(),reference_track_id=track_id,official_draft_origin=True,
                                media_id=media['media_id'],confidence='user_declared')
        return {'track_id':track_id,'segment_id':cues[0]['segment_id']}
    return mutate_project(pid,'human','start_from_official_thai',change,undoable=False)
