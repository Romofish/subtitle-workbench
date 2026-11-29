"""Exercise the public import, review, backup and existing-folder entry points together."""
from io import BytesIO
import wave

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.studio_export import subtitles_for


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(tmp_path / 'data'))
    with TestClient(app) as api:
        yield api


def audio():
    out = BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', ''))
        wav.writeframes(bytes(32000))
    return ('clip.wav', out.getvalue(), 'audio/wav')


def subtitle(text='กลับบ้าน'):
    return ('sub.srt', ('1\n00:00:00,400 --> 00:00:01,400\n'+text+'\n').encode(), 'text/plain')


def test_official_import_edit_audit_and_restore(client):
    files = {'subtitle':subtitle(), 'media':audio()}
    info = {'language':'th','source_type':'official','same_edition':True,'source_note':'节目发布页'}
    r = client.post('/api/projects/import',files=files,data=info)
    assert r.status_code == 201, r.text
    p = r.json()
    api = '/api/projects/'+p['project_id']
    s, t = p['segments'][0], p['reference_tracks'][0]
    assert p['track']['reference_track_id']==t['track_id']
    assert t['media_sha256']==p['media']['sha256'] and p['track']['sha256']==t['sha256']
    assert s['review_status']=='unreviewed' and 'official_pending' in s['risk_flags']
    assert '官方泰文待回听' in subtitles_for(p)[0]['bookmark']
    audit = '/api/studio/projects/'+p['project_id']+'/segments/'+s['segment_id']+'/reference-audit'
    first = client.get(audit).json()
    assert first['audio_available']
    body = dict(status='corrected',base_revision=s['revision'],note='否定词漏写',corrected_thai='ไม่กลับบ้าน',
                signature=first['tracks'][0]['signature'])
    reviewed = client.put(audit+'/'+t['track_id'],json=body)
    assert reviewed.status_code==200, reviewed.text
    p = reviewed.json()['project']
    assert p['segments'][0]['source_text']=='ไม่กลับบ้าน'
    assert p['reference_tracks'][0]['segments'][0]['source_text']=='กลับบ้าน'
    assert 'official_pending' not in p['segments'][0]['risk_flags']
    assert p['segments'][0]['review_status']!='reviewed'
    late = client.patch(api+'/reference-tracks/'+t['track_id']+'/provenance',json={'source_type':'official',
        'source_note':'节目发布页','language':'th','same_edition':True,'base_revision':1})
    assert late.status_code==409
    package = client.get(api+'/backup')
    restored = client.post('/api/projects/restore',files={'file':('bundle.zip',package.content)})
    assert restored.status_code==201, restored.text
    copy = restored.json()
    assert copy['segments'][0]['reference_audits']==p['segments'][0]['reference_audits']
    assert copy['reference_tracks']==p['reference_tracks']


def test_explicit_first_media_binding_and_same_edition(client):
    p = client.post('/api/projects/import',files={'subtitle':subtitle()},data={
        'source_type':'platform_regular','language':'th'}).json()
    api = '/api/projects/'+p['project_id']
    t = p['reference_tracks'][0]
    assert 'official_pending' not in p['segments'][0]['risk_flags']
    url = api+'/reference-tracks/'+t['track_id']+'/provenance'
    origin = {'source_type':'official','language':'th','source_note':'节目组','same_edition':True}
    assert client.patch(url,json={**origin,'base_revision':p['document_revision']}).status_code==422
    assert client.post(api+'/relink',files={'media':audio()}).status_code==422
    r = client.post(api+'/relink',files={'media':audio()},data={'bind_first':'true'})
    assert r.status_code==200, r.text
    p = r.json()['project']
    assert not p['reference_tracks'][0]['media_sha256']
    p = client.patch(url,json={**origin,'base_revision':p['document_revision']}).json()['project']
    assert p['reference_tracks'][0]['imported_source_type']=='platform_regular'
    assert 'official_pending' in p['segments'][0]['risk_flags']
    assert client.post(url.replace('/provenance','/start-thai-draft'),json={'base_revision':p['document_revision']}).status_code==409


def test_foreign_only_project_and_machine_tracks(client):
    p = client.post('/api/projects/import',files={'subtitle':subtitle('not here'), 'media':audio()},
        data={'source_type':'official','language':'en','same_edition':True,'source_note':'Programme channel'}).json()
    assert not p['segments'] and p['reference_tracks'][0]['segments'][0]['source_text']=='not here'
    api = '/api/projects/'+p['project_id']+'/reference-tracks'
    def start(t):
        return client.post(api+'/'+t['track_id']+'/start-thai-draft',json={'base_revision':p['document_revision']})
    assert start(p['reference_tracks'][0]).status_code==422
    p = client.post(api,files={'subtitle':subtitle()},data={'source_type':'platform_auto','language':'th'}).json()['project']
    r = client.patch(api+'/'+p['reference_tracks'][-1]['track_id']+'/provenance',json={
        'base_revision':p['document_revision'],'source_type':'official','source_note':'频道', 'language':'th','same_edition':True})
    assert r.status_code==422
    p = client.post(api,files={'subtitle':subtitle()},data={'source_type':'official','language':'th',
        'source_note':'节目组字幕','same_edition':'true'}).json()['project']
    r = start(p['reference_tracks'][-1])
    assert r.status_code==200, r.text
    p = r.json()['project']
    assert p['track']['source_type']=='official' and p['segments'][0]['source_text']=='กลับบ้าน'
    assert 'official_pending' in p['segments'][0]['risk_flags'] and len(p['reference_tracks'])==3
