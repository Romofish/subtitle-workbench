from contextlib import closing
import hashlib
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from app import asr, media, project_folders, studio, studio_gemini
from app.main import app
from app.project_removal import register_package
from app.store import connect, mutate_project, now
from app.subtitles import parse_subtitles


SRT = b'1\n00:00:00,500 --> 00:00:01,500\nEnglish reference\n'
VTT = b'WEBVTT\n\n00:01.000 --> 00:03.000\nSecond reference\n'
AUTO_SRT = (b'1\n00:00:00,500 --> 00:00:01,500\n \nEnglish reference\n\n'
            b'2\n00:00:01,500 --> 00:00:01,510\n\n \n\n'
            b'3\n00:00:01,510 --> 00:00:02,500\nNext line\n')


def test_scan_relocated_archives_and_ignore_production_outputs(tmp_path, monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(tmp_path / 'data'))
    root = tmp_path / 'CH3Plus'
    episode = root / '2025-10-24_01 Behind the scenes'
    platform = episode / '中文字幕制作' / '工作稿' / '平台字幕'
    platform.mkdir(parents=True)
    (episode / '2025-10-24_01.mp4').write_bytes(b'video')
    (episode / 'extra delivery.mp4').write_bytes(b'previous delivery')
    (platform / '2025-10-24_01.eng.srt').write_bytes(SRT)
    (platform / 'review-cut.mp4').write_bytes(b'clip')
    (episode / '2025-10-24_01.sources.json').write_text(json.dumps({
        'download': {'status': 'completed'},
        'media': {'path': r'D:\Previous\2025-10-24_01.mp4'},
        'source': {'extractor': 'CH3Plus', 'title': 'Episode 1'},
        'organization': {'programme_date': '2025-10-24'},
        'subtitles': {'files': [{'path': r'D:\Previous\平台字幕\2025-10-24_01.eng.srt',
                                 'language': 'eng', 'source': {'category': 'platform_subtitles'}}]},
    }, ensure_ascii=False), encoding='utf-8')
    newer = root / '2025-12-12 New'
    newer.mkdir()
    (newer / 'original.mkv').write_bytes(b'new')
    (newer / 'original.vtt').write_bytes(VTT)

    with TestClient(app) as client:
        result = client.post('/api/projects/folders/scan', json={'path': str(root)})
        assert result.status_code == 200, result.text
        assert [(item['date'], item['title'], item['subtitles']) for item in result.json()['items']] == [
            ('2025-12-12', 'New', ['unknown']), ('2025-10-24', 'Episode 1', ['en']),
        ]
        assert client.post('/api/projects/folders/import', json={'path': str(root), 'video': '../escape.mp4'}).status_code == 422
        assert client.post('/api/projects/folders/import', json={
            'path': str(root), 'video': str((platform / 'review-cut.mp4').relative_to(root)),
        }).status_code == 422


def test_import_and_restore_visibility_preserve_archives(tmp_path, monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(media, 'probe', lambda _: {'duration_ms': 3000, 'probe_error': None, 'streams': [
        {'index': 0, 'codec_type': 'video'}, {'index': 2, 'codec_type': 'subtitle', 'codec_name': 'mov_text',
                                            'tags': {'language': 'tha'}},
    ]})
    monkeypatch.setattr(project_folders, 'convert_subtitle', lambda path, stream_index: SRT.replace(b'English', b'Thai'))
    root = tmp_path / 'YouTube'
    root.mkdir()
    original = root / '2026-11-17.mp4'
    original.write_bytes(b'same video')
    (root / '2026-11-17.en.srt').write_bytes(AUTO_SRT)
    (root / '2026-11-17.de.srt').write_bytes(b'broken caption')
    payload = {'path': str(root), 'video': original.name}

    with TestClient(app) as client:
        result = client.post('/api/projects/folders/import', json=payload)
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'imported'
        assert '2026-11-17.de.srt' in result.json()['warnings'][0]
        pid = result.json()['project_id']
        record = client.get(f'/api/projects/{pid}').json()
        assert record['segments'] == []
        assert record['archive_source'] == {'date': '2026-11-17', 'platform': 'YouTube', 'folder': str(root.resolve())}
        assert {track['language'] for track in record['reference_tracks']} == {'en', 'th'}
        english = next(track for track in record['reference_tracks'] if track['language'] == 'en')
        assert [(cue['start_ms'], cue['source_text']) for cue in english['segments']] == [
            (500, 'English reference'), (1510, 'Next line'),
        ]
        media_response = client.get(f'/api/projects/{pid}/media', headers={'Range': 'bytes=0-3'})
        assert (media_response.status_code, media_response.content) == (206, b'same')
        assert not (tmp_path / 'data' / 'projects' / pid).exists()
        assert client.post('/api/projects/folders/import', json=payload).json()['status'] == 'existing'

        assert client.put(f'/api/projects/{pid}/visibility', json={'removed': True}).status_code == 204
        assert client.get('/api/projects').json()['projects'] == []
        assert client.get('/api/projects?include_removed=true').json()['projects'][0]['removed_at']
        assert client.post('/api/projects/folders/scan', json={'path': str(root)}).json()['items'][0]['status'] == 'removed'
        assert client.post('/api/projects/folders/import', json=payload).json()['status'] == 'removed'
        assert client.put(f'/api/projects/{pid}/visibility', json={'removed': False}).status_code == 204
        assert client.get(f'/api/projects/{pid}').json() == record
        assert original.read_bytes() == b'same video'

        exported = client.get(f'/api/projects/{pid}/json').json()
        assert 'path' not in exported['media'] and 'linked_stat' not in exported['media']
        assert 'folder' not in exported['archive_source']
        original.write_bytes(b'replaced video')
        assert client.get(f'/api/projects/{pid}').json()['media']['status'] == 'missing'
        assert client.get(f'/api/projects/{pid}/media').status_code == 404


def test_video_only_and_duplicates_at_different_paths(tmp_path, monkeypatch):
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(media, 'probe', lambda _: {'duration_ms': 3000, 'probe_error': None, 'streams': [
        {'index': 0, 'codec_type': 'video'},
    ]})
    original, copy = tmp_path / 'first.mp4', tmp_path / 'second.mp4'
    original.write_bytes(b'video only')
    copy.write_bytes(original.read_bytes())
    os.utime(copy, ns=(copy.stat().st_atime_ns, original.stat().st_mtime_ns))
    with TestClient(app) as client:
        first = client.post('/api/projects/folders/import', json={'path': str(tmp_path), 'video': original.name}).json()
        second = client.post('/api/projects/folders/import', json={'path': str(tmp_path), 'video': copy.name}).json()
        assert first['status'] == 'imported'
        assert second['status'] == 'existing'
        assert first['project_id'] == second['project_id']
        assert client.get(f"/api/projects/{first['project_id']}").json()['reference_tracks'] == []


def test_imported_archive_analysis_fills_the_same_project(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    root = tmp_path / 'CH3Plus'
    episode = root / '2025-10-31 Episode 2'
    episode.mkdir(parents=True)
    original = episode / 'original.mp4'
    original.write_bytes(b'linked original media')
    (episode / 'original.en.srt').write_bytes(SRT)
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(data))
    monkeypatch.setenv('CH3_DOWNLOAD_DIR', str(root))
    monkeypatch.setattr(media, 'probe', lambda _: {'duration_ms': 3000, 'probe_error': None, 'streams': [
        {'index': 0, 'codec_type': 'video'}, {'index': 1, 'codec_type': 'audio', 'tags': {'language': 'eng'}},
        {'index': 2, 'codec_type': 'audio', 'tags': {'language': 'tha'}},
    ]})
    monkeypatch.setattr(studio.studio_audio, 'settings', lambda *_: dict(ready=True, engine='fixture', model='fixture'))
    monkeypatch.setattr(asr, 'run_command', lambda args, *_: Path(args[-1]).write_bytes(b'fixture wave'))

    def recognize(task, work, *_):
        assert task['audio_track'] == 2 and Path(task['_path']) == original
        assert not (work / 'reference-tracks.json').exists()
        (work / 'transcription.json').write_text('{}', encoding='utf-8')
        (work / 'turns.rttm').write_text('fixture turns', encoding='utf-8')
        raw = '1\n00:00:00,100 --> 00:00:01,900\nสวัสดีค่ะ\n'.encode()
        return parse_subtitles(raw, 'speech.srt'), raw, {}

    monkeypatch.setattr(studio.studio_audio, 'analyze', recognize)
    with TestClient(app) as client:
        import_body = {'path': str(episode), 'video': original.name}
        pid = client.post('/api/projects/folders/import', json=import_body).json()['project_id']
        endpoint = f'/api/projects/{pid}'
        source = f'/api/studio/projects/{pid}/source'
        before = client.get(endpoint).json()
        assert before['archive_source']['folder'] == str(root)
        assert before['reference_tracks'][0]['language'] == 'en'
        record = client.get(source).json()
        assert record['awaiting_analysis'] and record['name'] == original.name
        assert [stream['index'] for stream in record['tracks']] == [1, 2]
        assert client.post(source + '/analyze', json={'audio_track': 0}).status_code == 422

        queued = client.post(source + '/analyze', json={'audio_track': 2})
        assert queued.status_code == 202, queued.text
        assert queued.json()['input_project_id'] == pid
        assert client.post(source + '/analyze', json={'audio_track': 2}).status_code == 409
        assert client.delete(endpoint).status_code == 409
        mutate_project(pid, 'test', 'edit_note', lambda project: project.update(episode_note='retain during ASR'))
        assert asr.run_one()

        completed = client.get(f"/api/transcriptions/{queued.json()['task_id']}").json()
        assert (completed['status'], completed['project_id']) == ('completed', pid), completed
        after = client.get(endpoint).json()
        assert after['reference_tracks'] == before['reference_tracks']
        assert after['archive_source'] == before['archive_source']
        assert after['episode_note'] == 'retain during ASR'
        assert after['media']['path'] == str(original)
        assert after['media']['selected_audio_track'] == 2
        assert after['segments'][0]['source_text'] == 'สวัสดีค่ะ'
        assert after['track']['asr']['studio']['asr_model'] == 'whisper_th'
        assert (data / 'projects' / pid / 'turns.rttm').is_file()
        assert len(client.get('/api/projects').json()['projects']) == 1
        assert not client.get(source).json()['awaiting_analysis']
        assert client.post(source + '/analyze', json={'audio_track': 2}).status_code == 409
        assert original.read_bytes() == b'linked original media'


def test_permanent_removal_preserves_download_and_allows_fresh_import(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    monkeypatch.setenv('SUBTITLE_DATA_DIR', str(data))
    monkeypatch.setattr(media, 'probe', lambda _: {'duration_ms': 3000, 'probe_error': None, 'streams': [
        {'index': 0, 'codec_type': 'video'},
    ]})
    root = tmp_path / 'YouTube' / '2026-11-25 Test'
    root.mkdir(parents=True)
    original = root / 'original.mp4'
    original.write_bytes(b'original download')
    subtitle = root / 'original.en.srt'
    subtitle.write_bytes(SRT)
    work = root / '中文字幕制作' / '工作稿'
    work.mkdir(parents=True)
    note = work / '制作笔记.md'
    note.write_text('handwritten', encoding='utf-8')
    payload = {'path': str(root), 'video': original.name}

    with TestClient(app) as client:
        pid = client.post('/api/projects/folders/import', json=payload).json()['project_id']
        owned = data / 'projects' / pid
        (owned / 'voices').mkdir(parents=True)
        (owned / 'voices' / 'A.wav').write_bytes(b'generated split')
        task_id = 'completed-asr'
        for category in ('transcriptions', 'asr-diagnostics'):
            task_folder = data / category / task_id
            task_folder.mkdir(parents=True)
            (task_folder / 'result.json').write_bytes(b'{}')
        with closing(asr._connect()) as conn, conn:
            conn.execute('INSERT INTO asr_tasks VALUES (?,?,?,?)',
                         (task_id, now(), 'completed', json.dumps({'project_id': pid})))
            conn.execute('CREATE TABLE studio_layout_chunks (pid TEXT, result TEXT)')
            conn.executemany('INSERT INTO studio_layout_chunks VALUES (?,?)', [(pid, 'draft'), ('other', 'keep')])

        def handoff(number):
            folder = work / studio_gemini.PACKAGE_DIRECTORY / f'{number:024x}'
            folder.mkdir(parents=True)
            body = b'generated video'
            (folder / 'clip.mp4').write_bytes(body)
            (folder / 'manifest.json').write_text(json.dumps({'files': {'clip.mp4': hashlib.sha256(body).hexdigest()}}))
            register_package(pid, folder)
            return folder

        generated, edited, shared = (handoff(number) for number in range(1, 4))
        (edited / 'manual.txt').write_text('keep', encoding='utf-8')
        register_package('other', shared)
        mutate_project(pid, 'test', 'start', lambda project: project['jobs'].append({'status': 'running'}))
        assert client.delete(f'/api/projects/{pid}').status_code == 409
        assert owned.is_dir() and generated.is_dir()
        mutate_project(pid, 'test', 'stop', lambda project: project['jobs'].clear())

        assert client.put(f'/api/projects/{pid}/visibility', json={'removed': True}).status_code == 204
        original_rename = Path.rename
        def blocked(path, target):
            if path == owned:
                raise PermissionError('simulated file lock')
            return original_rename(path, target)
        with monkeypatch.context() as locked:
            locked.setattr(Path, 'rename', blocked)
            assert client.delete(f'/api/projects/{pid}').status_code == 409
            assert owned.is_dir() and generated.is_dir()
            assert client.get(f'/api/projects/{pid}').status_code == 200

        assert client.delete(f'/api/projects/{pid}').json() == {'cleanup_pending': False}
        assert client.get('/api/projects?include_removed=true').json()['projects'] == []
        assert client.get(f'/api/projects/{pid}').status_code == 404
        assert client.get('/api/transcriptions').json()['tasks'] == []
        assert not owned.exists()
        assert not (data / 'transcriptions' / task_id).exists()
        assert not (data / 'asr-diagnostics' / task_id).exists()
        assert not generated.exists()
        assert (edited / 'manual.txt').read_text(encoding='utf-8') == 'keep'
        assert shared.is_dir()
        assert original.read_bytes() == b'original download'
        assert subtitle.read_bytes() == SRT
        assert note.read_text(encoding='utf-8') == 'handwritten'
        with closing(connect()) as conn:
            assert [row[0] for row in conn.execute('SELECT pid FROM studio_layout_chunks')] == ['other']

        assert client.post('/api/projects/folders/scan', json={'path': str(root)}).json()['items'][0]['status'] == 'new'
        again = client.post('/api/projects/folders/import', json=payload).json()
        assert again['status'] == 'imported' and again['project_id'] != pid
