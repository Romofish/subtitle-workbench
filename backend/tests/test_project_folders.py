import json
import os

from fastapi.testclient import TestClient

from app import media, project_folders
from app.main import app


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
        assert record['archive_source'] == {'date': '2026-11-17', 'platform': 'YouTube'}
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
