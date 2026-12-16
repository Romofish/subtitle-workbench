"""Import videos and reference subtitles from local downloads."""
from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import media
from .store import create_project, linked_projects, now, uid
from .subtitles import parse_subtitles


router = APIRouter(prefix='/api/projects/folders')
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.webm', '.mov', '.m4v', '.avi', '.ts', '.m2ts'}
SUBTITLE_EXTENSIONS = {'.srt', '.vtt', '.ass', '.ssa'}
TEXT_SUBTITLE_CODECS = {'subrip', 'webvtt', 'ass', 'ssa', 'mov_text', 'text'}
EXCLUDED_DIRS = {'中文字幕制作', '工作稿', '字幕校对', '最终交付', 'sources-history'}
REFERENCE_DIR = Path('中文字幕制作') / '工作稿' / '平台字幕'
FINISHED_PREFIX = 'finished '
DATED_NAME = re.compile(r'^(\d{4}-\d{2}-\d{2})(?:_(\d+))?(?=$|[ _.–-])')
LANGUAGE_SUFFIX = re.compile(r'(?i)(?:\d{8}T\d{6}Z-[0-9a-f]+\.)?([a-z]{2,3}(?:-[a-z0-9]{2,8})*)')
SOURCE_TYPES = {'platform_subtitles': 'platform_regular', 'platform_automatic_asr': 'platform_auto',
                'platform_automatic_translation': 'auto_translation'}
SUBTITLE_LIMIT = 20 * 1024 * 1024


class Folder(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class FolderItem(Folder):
    video: str = Field(min_length=1, max_length=4096)


def download_folders():
    defaults = (('YouTube', os.getenv('YOUTUBE_DOWNLOAD_DIR'), 'YouTube'),
                ('CH3+', os.getenv('CH3_DOWNLOAD_DIR'), 'CH3Plus'))
    return [{'platform': platform, 'path': str(path)} for platform, configured, name in defaults
            if (path := Path(configured).expanduser() if configured else Path.home() / 'Downloads' / name).is_dir()]


@router.get('/locations')
def locations():
    return download_folders()


@router.post('/pick')
def pick_folder():
    # Tk must own the main thread of its own process, especially on macOS.
    script = """
import sys
from tkinter import Tk, filedialog
window = Tk()
window.withdraw()
window.attributes('-topmost', True)
print(filedialog.askdirectory(parent=window, initialdir=sys.argv[1], title='选择要导入的文件夹'))
window.destroy()
"""
    initial = Path.home() / 'Downloads'
    try:
        result = subprocess.run(
            [sys.executable, '-X', 'utf8', '-c', script, str(initial if initial.is_dir() else Path.home())],
            capture_output=True, encoding='utf-8', check=True, timeout=300,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except subprocess.TimeoutExpired as error:
        raise HTTPException(408, '选择文件夹超时，请重新选择或粘贴路径。') from error
    except (OSError, subprocess.CalledProcessError) as error:
        raise HTTPException(503, '系统文件夹选择器暂不可用，请粘贴文件夹路径。') from error
    return {'path': result.stdout.strip() or None}


def local_folder(raw: str) -> Path:
    try:
        path = Path(raw.strip().strip('"')).expanduser()
        if not path.is_absolute():
            raise HTTPException(422, '请填写本机文件夹的完整路径。')
        path = path.resolve(strict=True)
        if path.is_dir():
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    raise HTTPException(422, '找不到该文件夹，请检查路径。')


def archive_files(directory: Path):
    return {entry.name.casefold(): entry for entry in directory.iterdir()
            if not entry.name.startswith('.') and entry.is_file() and canonical_entry(entry)}


def canonical_entry(path: Path) -> bool:
    try:
        return path.resolve() == path
    except (OSError, RuntimeError, ValueError):
        return False


def object_field(value: dict, key: str) -> dict:
    field = value.get(key)
    return field if isinstance(field, dict) else {}


def read_manifest(path: Path) -> dict:
    try:
        with path.open('rb') as handle:
            data = json.loads(handle.read(2 * 1024 * 1024).decode('utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def manifest_name(raw) -> str:
    return re.split(r'[/\\]', raw)[-1].casefold() if isinstance(raw, str) else ''


def archive_date(*values) -> str | None:
    for value in values:
        match = DATED_NAME.match(str(value or ''))
        if match:
            try:
                return date.fromisoformat(match[1]).isoformat()
            except ValueError:
                continue
    return None


def archive_platform(value) -> str:
    normalized = re.sub(r'[^a-z0-9]', '', str(value).casefold())
    if normalized in ('youtube', 'youtu'):
        return 'YouTube'
    if normalized in ('ch3', 'ch3plus'):
        return 'CH3+'
    return '本地'


def language_code(value) -> str:
    value = str(value or '').lower().replace('_', '-').removesuffix('-orig')
    return {'tha': 'th', 'eng': 'en', 'zho': 'zh', 'chi': 'zh', 'und': 'unknown'}.get(value, value or 'unknown')


def matching_subtitles(video: Path, manifest: dict, files: dict, video_files: list[Path]):
    platform_dir = video.parent / REFERENCE_DIR
    platform_files = archive_files(platform_dir) if platform_dir.is_dir() and canonical_entry(platform_dir) else {}
    subtitle_files = files | platform_files
    listed = []
    entries = object_field(manifest, 'subtitles').get('files')
    for item in entries if isinstance(entries, list) else []:
        if not isinstance(item, dict):
            continue
        name = manifest_name(item.get('path'))
        parts = re.split(r'[/\\]', str(item.get('path', '')))
        expected = platform_files if tuple(parts[-4:-1]) == REFERENCE_DIR.parts else files
        candidate = expected.get(name) or subtitle_files.get(name)
        if candidate and candidate.suffix.lower() in SUBTITLE_EXTENSIONS:
            category = object_field(item, 'source').get('category')
            listed.append((candidate, language_code(item.get('language')), SOURCE_TYPES.get(str(category), 'unknown')))
    if listed:
        return list(dict.fromkeys(listed))

    matches = []
    stems = sorted({file.stem.casefold() for file in video_files}, key=len, reverse=True)
    for candidate in subtitle_files.values():
        if candidate.suffix.lower() not in SUBTITLE_EXTENSIONS:
            continue
        stem = candidate.stem.casefold()
        owner = next((s for s in stems if stem == s or stem.startswith(s + '.')), None)
        if owner != video.stem.casefold():
            continue
        suffix = stem[len(owner) + 1:]
        lang = LANGUAGE_SUFFIX.fullmatch(suffix)
        if lang or not suffix:
            matches.append((candidate, language_code(lang[1] if lang else ''), 'unknown'))
    return matches


def directory_items(directory: Path, root: Path):
    files = archive_files(directory)
    candidates = sorted(file for file in files.values() if file.suffix.lower() in VIDEO_EXTENSIONS)
    if not candidates:
        return []
    reservation = directory / '.download.json'
    planned = read_manifest(reservation) if canonical_entry(reservation) else {}
    manifests = {}
    for key, file in files.items():
        if key.endswith('.sources.json'):
            manifest = read_manifest(file)
            if object_field(manifest, 'download').get('status') != 'completed':
                continue
            name = manifest_name(object_field(manifest, 'media').get('path'))
            if name not in files or files[name].suffix.lower() not in VIDEO_EXTENSIONS:
                stem = key.removesuffix('.sources.json')
                matching = [video for video in candidates if video.stem.casefold() == stem]
                name = matching[0].name.casefold() if len(matching) == 1 else ''
            if name:
                manifests[name] = manifest
    folder_name = directory.name.removeprefix(FINISHED_PREFIX)
    dated_folder = DATED_NAME.match(folder_name)
    dated_media = [video for video in candidates if dated_folder and video.stem == dated_folder[0]]
    originals = [video for video in candidates if video.name.casefold() in manifests] or dated_media or candidates
    items = []
    for video in originals:
        manifest = manifests.get(video.name.casefold(), {})
        organization = object_field(manifest, 'organization') or planned
        source = object_field(manifest, 'source')
        platform = archive_platform(source.get('extractor') or organization.get('extractor') or root.name)
        programme_date = archive_date(organization.get('programme_date'), folder_name, video.stem)
        title = source.get('title') or organization.get('title')
        if not isinstance(title, str) or not title.strip():
            title = folder_name if dated_folder and len(originals) == 1 else video.stem
            title = DATED_NAME.sub('', title).strip(' _.-–') or title
        items.append({
            'video': video.relative_to(root).as_posix(), 'path': video, 'title': title.strip()[:500],
            'platform': platform, 'date': programme_date,
            'subtitles': matching_subtitles(video, manifest, files, candidates),
        })
    return items


def scan_folder(root: Path):
    items = []
    warnings = []

    def unreadable(error):
        warnings.append(f'无法扫描 {Path(error.filename or root).name}')

    for directory, folders, _ in os.walk(root, onerror=unreadable):
        current = Path(directory)
        try:
            folders[:] = sorted(name for name in folders if name not in EXCLUDED_DIRS and not name.startswith('.')
                                and canonical_entry(current / name))
            items.extend(directory_items(current, root))
        except OSError as error:
            unreadable(error)
    items.sort(key=lambda item: (item['date'] or '', item['video'].casefold()), reverse=True)
    return items, warnings


def existing_project(path: Path, linked: dict):
    return linked.get((os.path.normcase(str(path)), *media.file_stamp(path)))


def project_status(match) -> str:
    return 'removed' if match.get('removed_at') else 'existing'


@router.post('/scan')
def scan(body: Folder):
    root = local_folder(body.path)
    items, warnings = scan_folder(root)
    linked = linked_projects()
    output = []
    for item in items:
        try:
            match = existing_project(item['path'], linked)
        except OSError:
            warnings.append(f"无法读取 {item['video']}")
            continue
        output.append({key: item[key] for key in ('video', 'title', 'platform', 'date')} | {
            'status': project_status(match) if match else 'new',
            'subtitles': [language for _, language, _ in item['subtitles']],
        })
    return {'path': str(root), 'items': output, 'warnings': warnings}


def reference_track(raw: bytes, filename: str, language: str, source_type: str, *, parsed_as=None) -> dict:
    return {'track_id': uid(), 'filename': filename, 'language': language, 'source_type': source_type,
            'sha256': hashlib.sha256(raw).hexdigest(),
            'segments': parse_subtitles(raw, parsed_as or filename, allow_srt_blank_lines=True),
            'created_at': now()}


def convert_subtitle(path: Path, stream_index: int | None = None) -> bytes:
    args = ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path)]
    if stream_index is not None:
        args += ['-map', f'0:{stream_index}']
    return subprocess.run(args + ['-c:s', 'srt', '-f', 'srt', 'pipe:1'],
                          capture_output=True, check=True, timeout=90).stdout


def references(item: dict, record: dict):
    tracks, warnings = [], []
    for path, language, source_type in item['subtitles']:
        try:
            if path.suffix.lower() in ('.ass', '.ssa'):
                raw = convert_subtitle(path)
            else:
                with path.open('rb') as handle:
                    raw = handle.read(SUBTITLE_LIMIT + 1)
            tracks.append(reference_track(raw, path.name, language, source_type, parsed_as='track.srt'
                                          if path.suffix.lower() in ('.ass', '.ssa') else None))
        except (OSError, HTTPException, subprocess.SubprocessError):
            warnings.append(f'无法读取字幕 {path.name}')
    for stream in record['streams']:
        if stream['codec_type'] != 'subtitle':
            continue
        label = f"内嵌轨道 #{stream['index']}"
        if stream.get('codec_name') not in TEXT_SUBTITLE_CODECS:
            warnings.append(f'{label}为图像字幕或不支持的格式')
            continue
        try:
            raw = convert_subtitle(item['path'], stream['index'])
            lang = language_code((stream.get('tags') or {}).get('language', ''))
            tracks.append(reference_track(raw, label, lang, 'unknown', parsed_as='track.srt'))
        except (OSError, HTTPException, subprocess.SubprocessError):
            warnings.append(f'无法读取{label}')
    unique = {(track['language'], track['sha256']): track for track in reversed(tracks)}
    return list(reversed(unique.values())), warnings


@router.post('/import')
def import_item(body: FolderItem):
    root = local_folder(body.path)
    relative = Path(body.video)
    if relative.anchor or '..' in relative.parts or any(
        part in EXCLUDED_DIRS or part.startswith('.') for part in relative.parts
    ):
        raise HTTPException(422, '请选择扫描结果中的原视频。')
    path = root / relative
    try:
        if not canonical_entry(path) or not path.is_file():
            raise HTTPException(422, '原视频已移走，请重新扫描。')
        item = next((item for item in directory_items(path.parent, root) if item['path'] == path), None)
        if not item:
            raise HTTPException(422, '请选择扫描结果中的原视频。')
        match = existing_project(path, linked_projects())
        if match:
            return {'status': project_status(match), 'project_id': match['project_id'], 'warnings': []}
        stamp = media.file_stamp(path)
        if not stamp[0]:
            raise HTTPException(422, '原视频是空文件。')
        with path.open('rb') as handle:
            digest = hashlib.file_digest(handle, 'sha256').hexdigest()
        pid = uid()
        record = media.describe(path, path.name, pid, digest)
        record.update(source='folder_import', linked_stat=stamp)
        if record['probe_error'] or not any(stream['codec_type'] == 'video' for stream in record['streams']):
            raise HTTPException(422, '无法检查原视频，请确认文件完整并已安装 ffprobe。')
        tracks, warnings = references(item, record)
        if media.file_stamp(path) != stamp:
            raise HTTPException(409, '原视频在导入时发生变化，请等文件写完后重试。')
    except OSError as error:
        raise HTTPException(422, '无法读取原视频，请检查文件权限后重新扫描。') from error
    timestamp = now()
    collection = root
    if root == path.parent and DATED_NAME.match(root.name.removeprefix(FINISHED_PREFIX)) and any(
        Path(folder['path']).resolve() == root.parent for folder in download_folders()
    ):
        collection = root.parent
    project = create_project({
        'project_id': pid, 'name': item['title'], 'schema_version': 1, 'document_revision': 1,
        'created_at': timestamp, 'updated_at': timestamp, 'target_language': 'zh-Hans', 'language': 'unknown',
        'archive_source': {'date': item['date'], 'platform': item['platform'], 'folder': str(collection)},
        'media': record, 'glossary_version': 0, 'glossary': [],
        'track': {'track_id': uid(), 'language': 'unknown', 'source_type': 'unknown', 'filename': '',
                  'media_id': record['media_id'], 'confidence': 'unverified'},
        'segments': [], 'candidates': [], 'jobs': [], 'revisions': [],
        'reference_tracks': [track | {'media_sha256': digest} for track in tracks], 'exports': [],
    }, reuse_media=True)
    if project['project_id'] != pid:
        return {'status': project_status(project), 'project_id': project['project_id'], 'warnings': []}
    return {'status': 'imported', 'project_id': pid, 'warnings': warnings}
