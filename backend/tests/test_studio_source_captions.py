"""Source intake must preserve evidence without converting publisher identity into text approval."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import asyncio
import json
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi import HTTPException, UploadFile

from app import asr, studio
from app import studio_source_captions as captions
from app.store import read_project
from app.subtitles import parse_subtitles


def srt(text):
    return f'1\n00:00:00,100 --> 00:00:01,000\n{text}\n'.encode()


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR',str(tmp_path/'studio'))
    archive=tmp_path/'archive'
    archive.mkdir()
    path=archive/'video.mkv'
    path.write_bytes(b'original-media-fixture')
    streams=[{'index':0,'codec_type':'video'},{'index':1,'codec_type':'audio'},
             {'index':2,'codec_type':'audio'},{'index':3,'codec_type':'subtitle','codec_name':'subrip','tags':{'language':'tha'}}]
    monkeypatch.setattr(studio.media,'probe',lambda _: {'streams':streams,'duration_ms':2000,'probe_error':None})
    row={'id':'source','created':'today','origin':'YouTube','folder':str(archive)}
    studio.ready(row,path,path.name)
    with closing(studio.database()) as conn, conn:
        studio.save_source(conn,row)
    return row


def upload(source,language,kind,note,text):
    raw=srt(text)
    file=UploadFile(BytesIO(raw),filename=language+'.srt')
    rows=asyncio.run(studio.add_caption(source['id'],file,language,kind,note))
    return next(row for row in rows if row['sha256']==sha256(raw).hexdigest())


def make_project(source,primary,others=None):
    return studio.caption_project(source['id'],studio.CaptionProject(primary_id=primary['id'],
                                caption_ids=[t['id'] for t in others or []],audio_track=2))


def test_manifest_identity_and_independent_listening_draft(source):
    directory=Path(source['folder'])
    platform=directory/'中文字幕制作'/'工作稿'/'平台字幕'
    platform.mkdir(parents=True)
    files=[]
    for name,language,category,text in (
            ('thai','th','platform_subtitles','ที่นี่'),('english','eng','platform_subtitles','Here'),
            ('machine','th','platform_automatic_asr','เสียง'),('translated','th','platform_automatic_translation','แปล')):
        path=platform/(name+'.srt')
        path.write_bytes(srt(text))
        files.append({'language':language,'source':{'category':category},'status':'saved_srt','path':str(path)})
    outside=directory.parent/'outside.srt'
    outside.write_bytes(srt('ข้างนอก'))
    files.append({**files[0],'path':str(outside)})
    outside_edition=directory/'other.srt'
    outside_edition.write_bytes(srt('อื่น'))
    doc={'download':{'status':'completed'},'media':{'path':source['_path']},
         'source':{'page_url':'https://example.org/episode'},'subtitles':{'files':files}}
    (directory/'video.sources.json').write_text(json.dumps(doc))
    (directory/'other.sources.json').write_text(json.dumps({**doc,'media':{'path':str(directory/'different.mkv')},
          'subtitles':{'files':[{**files[0],'path':str(outside_edition)}]}}))
    result=studio.source_captions(source['id'])
    assert result['embedded']==[{'index':3,'codec':'subrip','language':'th','extractable':True}]
    tracks={row['filename']:row for row in result['items']}
    assert {name:t['source_type'] for name,t in tracks.items()}=={
        'thai.srt':'platform_regular','english.srt':'platform_regular','machine.srt':'platform_auto','translated.srt':'auto_translation'}
    assert tracks['english.srt']['language']=='en'
    thai=tracks['thai.srt']
    with pytest.raises(HTTPException,match='听校底稿'):
        make_project(source,thai)
    evidence=studio.OfficialEvidence(source_note='发布方片尾列明同版泰文字幕')
    for name in ('machine.srt','translated.srt'):
        with pytest.raises(HTTPException,match='自动'):
            studio.confirm_caption(source['id'],tracks[name]['id'],evidence)
    studio.confirm_caption(source['id'],thai['id'],evidence)
    result=studio.source_captions(source['id'])
    assert len(result['items'])==4
    project=make_project(source,thai,[tracks['english.srt']])
    assert project['track']['source_type']=='official'
    assert project['track']['official_draft_origin'] is True
    assert [t['language'] for t in project['reference_tracks']]==['th','en']
    original=project['reference_tracks'][0]
    assert project['track']['reference_track_id']==original['track_id']
    assert original['original_source_note']=='https://example.org/episode'
    assert original['source_note']==evidence.source_note
    assert original['sha256']==sha256(srt('ที่นี่')).hexdigest()
    assert original['media_sha256']==project['media']['sha256']==source['sha256']
    assert project['media']['selected_audio_track']==2
    path=Path(project['media']['path'])
    assert path.read_bytes()==Path(source['_path']).read_bytes()
    assert (path.parent/'original-subtitle').read_bytes()==srt('ที่นี่')
    working=project['segments'][0]
    assert working['source_text']=='ที่นี่' and working['review_status']=='needs_review' and not working['zh_text']
    assert working['segment_id']!=original['segments'][0]['segment_id']
    assert read_project(project['project_id'])['segments'][0]['source_text']=='ที่นี่'


def test_manual_evidence_language_and_changed_media(source):
    with pytest.raises(HTTPException,match='依据'):
        upload(source,'th','official','   ','สวัสดี')
    english=upload(source,'eng','official','发布方英文','Hi')
    with pytest.raises(HTTPException,match='听校底稿'):
        make_project(source,english)
    wrong_language=upload(source,'th','official','发布方','English')
    with pytest.raises(HTTPException,match='泰文'):
        make_project(source,wrong_language)
    thai=upload(source,'tha','official','同版片方泰文','สวัสดี')
    with pytest.raises(HTTPException,match='找不到选中'):
        captions.snapshots({**source,'id':'unrelated'},[thai['id']])
    Path(source['_path']).write_bytes(b'different edition')
    with pytest.raises(HTTPException,match='变化'):
        make_project(source,thai)


def test_asr_stores_only_selected_reference_snapshot(source,monkeypatch):
    thai=upload(source,'th','human_import','','สวัสดี')
    upload(source,'en','official','片方','Hi')
    monkeypatch.setattr(studio.studio_audio,'settings',lambda *args: {'ready':True})
    task=studio.analyze(source['id'],studio.Options(audio_track=2,diarizer='manual',caption_ids=[thai['id']]))
    # A later provenance confirmation belongs to subsequent projects.
    studio.confirm_caption(source['id'],thai['id'],studio.OfficialEvidence(source_note='后续核实'))
    assert asr.transition(task['task_id'],status='running')
    full=asr.get_task(task['task_id'])
    directory=studio.data_dir()/'transcriptions'/task['task_id']
    (directory/'transcription.json').write_text('{}')
    (directory/'turns.rttm').touch()
    raw=srt('ฟัง')
    media=studio.media.describe(Path(source['_path']),source['name'],task['task_id'],source['sha256'])
    media['selected_audio_track']=2
    asr._finish(full,media,parse_subtitles(raw,'asr.srt'),raw,{},dict(engine='fixture',model='fixture'))
    project=read_project(asr.get_task(task['task_id'])['project_id'])
    assert project['track']['source_type']=='local_asr' and project['segments'][0]['source_text']=='ฟัง'
    assert len(project['reference_tracks'])==1
    ref=project['reference_tracks'][0]
    assert (ref['segments'][0]['source_text'],ref['source_type'],ref['media_sha256'])==('สวัสดี','human_import',source['sha256'])


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='local FFmpeg required')
def test_embedded_text_requires_publisher_confirmation(tmp_path,monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR',str(tmp_path/'data'))
    file=tmp_path/'thai.srt'
    file.write_bytes(srt('สวัสดี'))
    video=tmp_path/'media.mkv'
    subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=black:s=64x64:d=1.5',
                    '-f','lavfi','-i','sine=duration=1.5','-i',str(file),'-map','0:v','-map','1:a',
                    '-map','2:s','-c:v','libx264','-c:a','flac','-c:s','srt','-metadata:s:s:0','language=tha',
                    str(video)],check=True)
    record={'id':'embedded','created':'today','origin':'本机'}
    studio.ready(record,video,video.name)
    with closing(studio.database()) as conn, conn:
        studio.save_source(conn,record)
    inventory=studio.source_captions('embedded')
    assert inventory['items']==[]
    stream=inventory['embedded'][0]
    assert stream['extractable'] and stream['language']=='th'
    track=studio.extract_caption('embedded',stream['index'],'th')[0]
    assert track['source_type']=='unknown' and track['count']==1
    studio.confirm_caption('embedded',track['id'],studio.OfficialEvidence(source_note='同版署名'))
    project=studio.caption_project('embedded',studio.CaptionProject(primary_id=track['id'],audio_track=1))
    assert project['segments'][0]['source_text']=='สวัสดี'
    assert project['media']['duration_ms']==1500 or abs(project['media']['duration_ms']-1500)<100
    assert next(s['index'] for s in project['media']['streams'] if s['codec_type']=='audio')==1
