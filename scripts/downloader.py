#!/usr/bin/env python3
"""Cross-platform media-first downloader with independent subtitle provenance.

Only the entry points differ between macOS and Windows. Full extraction metadata
stays in a temporary directory; public manifests contain sanitized evidence.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import copy
import datetime
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from download_organizer import (FINISHED_PREFIX, choose_programme_date, format_destination_name,
                                publish_file_if_absent, reserve_destination)

PRODUCTION_DIRECTORY = '中文字幕制作'
REVIEW_DIRECTORY = '字幕校对'
DELIVERY_DIRECTORY = '最终交付'
WORK_DIRECTORY = '工作稿'
PLATFORM_SUBTITLE_DIRECTORY = '平台字幕'
FORMAT_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
ENHANCED_BITRATE = re.compile(r'\b(?:premium|enhanced bitrate)\b', re.IGNORECASE)
YOUTUBE_LOGIN_FAILED = 4


def downloads_directory():
    """Respect a redirected Windows Downloads known folder when available."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("data1", wintypes.DWORD), ("data2", wintypes.WORD),
                        ("data3", wintypes.WORD), ("data4", ctypes.c_ubyte * 8)]

        folder_id = GUID.from_buffer_copy(uuid.UUID("374de290-123f-4565-9164-39c4925e467b").bytes_le)
        shell = ctypes.windll.shell32.SHGetKnownFolderPath
        shell.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                          ctypes.POINTER(ctypes.c_wchar_p)]
        shell.restype = ctypes.c_long
        value = ctypes.c_wchar_p()
        if shell(ctypes.byref(folder_id), 0, None, ctypes.byref(value)) == 0:
            try:
                return Path(value.value)
            finally:
                free = ctypes.windll.ole32.CoTaskMemFree
                free.argtypes = [ctypes.c_void_p]
                free(ctypes.cast(value, ctypes.c_void_p))
    return Path.home() / "Downloads"


@dataclass
class DownloadSettings:
    output: Path
    subtitles: str = "yes"
    languages: str = "th.*,zh.*,en.*"
    allow_translated: str = "no"
    proxy: str = ""
    format: str = "bv*+ba/b"
    container: str = "mkv"
    concurrent_fragments: int = 8
    video_format: str | None = None

    @classmethod
    def from_environment(cls):
        configured = os.environ.get("YOUTUBE_DOWNLOAD_DIR")
        output = Path(configured).expanduser() if configured else downloads_directory() / "YouTube"
        return cls(output=output.absolute(), subtitles=os.environ.get("DOWNLOAD_SUBS", "yes"),
                   languages=os.environ.get("SUB_LANGS", "th.*,zh.*,en.*"),
                   allow_translated=os.environ.get("ALLOW_TRANSLATED_SUBS", "no"),
                   proxy=os.environ.get("PROXY_URL", ""))


@dataclass
class DownloadTools:
    ytdlp: list[str]
    ffprobe: list[str]
    js_args: list[str]
    version: str = "unknown"


@dataclass(frozen=True)
class YouTubeLogin:
    option: str
    value: str


def youtube_login_path():
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "SubtitleWorkbench" / "youtube-login.json"


def read_youtube_login(path):
    try:
        login = YouTubeLogin(**json.loads(path.read_text(encoding="utf-8")))
        if (login.option not in ("--cookies-from-browser", "--cookies")
                or not isinstance(login.value, str) or not login.value.strip()):
            raise ValueError("Invalid YouTube login preference")
        return login
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError):
        print("[YouTube 登录] 无法读取保存的登录来源，可在需要登录时重新选择。", file=sys.stderr)
        return None


def save_youtube_login(path, login):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix="youtube-login-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({"option": login.option, "value": login.value}, handle, ensure_ascii=False)
        temporary.replace(path)
        print("[YouTube 登录] 已记住登录来源，下次打开下载器会自动使用。")
    except OSError:
        print("[YouTube 登录] 无法保存设置，本窗口内仍可继续使用。", file=sys.stderr)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def is_youtube_url(url):
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    return host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com")


def youtube_login_error(diagnostic):
    diagnostic = diagnostic.casefold()
    if re.search(r"cookies? database", diagnostic):
        if "could not copy" in diagnostic:
            return "浏览器的 Cookie 数据库可能正在使用。请完全退出 Chrome 或 Edge 后重试。"
        if "could not find" in diagnostic:
            return "找不到浏览器的 Cookie 数据库。请确认浏览器名称，并使用在 YouTube 登录过的用户配置。"
    if "failed to decrypt" in diagnostic or "could not decrypt" in diagnostic:
        return "无法解密浏览器 Cookie。可使用已登录 YouTube 的 Firefox，或选用本机的 YouTube Cookie 文件。"
    if "netscape format" in diagnostic and "cookie" in diagnostic:
        return "Cookie 文件格式有误，请选择有效的 Netscape 格式文件。"
    if "unsupported browser specified" in diagnostic or "invalid cookies-from-browser arguments" in diagnostic:
        return "浏览器参数无效，请填写支持的浏览器名称，例如 chrome、edge 或 firefox。"
    if ("sign in to confirm" in diagnostic or "--cookies-from-browser or --cookies for the authentication" in diagnostic
            or "login required" in diagnostic):
        return "YouTube 要求验证登录。请在与下载器使用同一网络出口的浏览器里登录，确认视频能播放。"
    return None


def check_dependencies():
    if os.name == "nt":
        # Standard-library tool discovery; no Studio .env, packages or service.
        from windows_environment import configure_tools
        configure_tools()
    missing = [name for name in ("yt-dlp", "ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        for name in missing:
            print(f"[缺少依赖] 找不到 {name}，请先安装并确保它在 PATH 中。")
        print("Windows：复用已安装工具，或仅安装缺失的 yt-dlp、FFmpeg/ffprobe、Deno；"
              "可用全局 Python 3.11+ 运行 scripts/install_windows_tools.py --only core。")
        print("Mac：brew install yt-dlp ffmpeg python deno。下载器不需要 Studio setup。")
        return None
    deno = shutil.which("deno")
    if not deno:
        print("[提示] 未找到 Deno，部分 YouTube 视频可能解析失败。")
    command = [shutil.which("yt-dlp")]
    result = subprocess.run([*command, "--version"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30)
    if result.returncode:
        print("[依赖错误] yt-dlp 无法运行，请重新检查安装。")
        return None
    return DownloadTools(command, [shutil.which("ffprobe")],
                         ["--js-runtimes", f"deno:{deno}"] if deno else [], result.stdout.strip())


def show_settings(settings, tools):
    print(f"yt-dlp：{tools.ytdlp[0]}\n版本：{tools.version}")
    print(f"ffmpeg：{shutil.which('ffmpeg')}")
    print("代理：已显式指定。" if settings.proxy else "代理：未显式指定，使用环境与 yt-dlp 默认配置。")
    print(f"保存到：{settings.output}/节目日期_序号 原始节目名/（同日按首次下载顺序编号）")
    print("日期：节目明确播出日期 → 平台首播/发布日期 → 节目日期未知；不使用下载日期。")
    print("封面：独立保存 cover.jpg，已有封面保留。")
    print(f"字幕语言：{settings.languages}；字幕下载：{settings.subtitles}；允许自动翻译：{settings.allow_translated}")
    print(f"平台 SRT：{PRODUCTION_DIRECTORY}/{WORK_DIRECTORY}/{PLATFORM_SUBTITLE_DIRECTORY}/；媒体、字幕与封面分别报告。")


def remove_empty_work_directories(path):
    """Keep failed media fragments; remove only empty directories from this run."""
    if path.exists():
        for directory, _, _ in os.walk(path, topdown=False):
            try:
                Path(directory).rmdir()
            except OSError:
                pass
    try:
        path.parent.rmdir()
    except OSError:
        pass


def has_video(item):
    return item.get('vcodec') not in (None, 'none')


def enhanced_video_at_same_resolution(formats, video):
    width, height = video.get('width'), video.get('height')
    if not (width and height):
        return None
    audio_only_available = any(item.get('vcodec') == 'none' and item.get('acodec') not in (None, 'none')
                               and not item.get('has_drm') for item in formats)
    # yt-dlp lists formats from worst to best. Keep its ordering among enhanced streams.
    for item in reversed(formats):
        note = (item.get('format_note') or '').lower()
        if not (has_video(item) and (item.get('width'), item.get('height')) == (width, height)
                and ENHANCED_BITRATE.search(note) and FORMAT_ID.fullmatch(item.get('format_id') or '')):
            continue
        if item.get('has_drm') or 'damaged' in note or 'missing pot' in note:
            continue
        audio_codec = item.get('acodec')
        if audio_codec and (audio_codec != 'none' or audio_only_available):
            return item
    return None


def select_video_format(video_id):
    # yt-dlp stores numeric-looking format IDs as strings.
    return f'bv[format_id="{video_id}"]+ba/b[format_id="{video_id}"]'


def print_video_formats(info, video, show_candidates):
    def describe(item):
        fields = [str(item.get('format_id') or '格式编号未知'),
                  f"{item.get('width') or '?'}×{item.get('height') or '?'}", item['vcodec']]
        if item.get('fps'):
            fields.append(f"{item['fps']:g} fps")
        video_only = item.get('acodec') == 'none'
        bitrate = item.get('vbr') or (item.get('tbr') if video_only else None)
        if bitrate:
            fields.append(f"视频约 {bitrate:,.0f} kbps")
        elif item.get('tbr'):
            fields.append(f"音视频合计约 {item['tbr']:,.0f} kbps")
        else:
            fields.append('未报告码率')
        if ENHANCED_BITRATE.search(item.get('format_note') or ''):
            fields.append('Premium')
        return ' | '.join(fields)

    if video:
        print('[选中视频] ' + describe(video), flush=True)
    if show_candidates:
        height = (video or {}).get('height') or 0
        print('[可选视频] 当前会话可见的同档或更高分辨率，以及已标记的 Premium 格式')
        for item in info.get('formats') or []:
            if has_video(item) and ((item.get('height') or 0) >= height
                                    or ENHANCED_BITRATE.search(item.get('format_note') or '')):
                print('  ' + describe(item))


def download_video(url, with_subs=None, simulate=False, *, settings=None, tools=None, info=None,
                   private_source=False, login=None):
    settings = settings or DownloadSettings.from_environment()
    tools = tools or check_dependencies()
    if tools is None:
        return 1
    youtube = not private_source and is_youtube_url(url)
    if login is None or not youtube:
        return _download_video(url, with_subs, simulate, settings, tools, info, private_source)

    # yt-dlp writes its cookie jar back to --cookies. Use a private copy shared by this run's stages.
    cookie_file = login.option == "--cookies"
    cookie_storage = tempfile.TemporaryDirectory(prefix="subtitle-youtube-login-") if cookie_file else nullcontext()
    with cookie_storage as scratch:
        value = login.value
        if cookie_file:
            copy_path = Path(scratch) / "cookies.txt"
            try:
                shutil.copyfile(value, copy_path)
            except (OSError, ValueError):
                print("[YouTube 登录] 无法读取 Cookie 文件，请重新选择。", file=sys.stderr)
                return YOUTUBE_LOGIN_FAILED
            value = str(copy_path)
        tools = replace(tools, ytdlp=[*tools.ytdlp, "--no-cookies-from-browser", "--no-cookies", login.option, value])
        return _download_video(url, with_subs, simulate, settings, tools, info, private_source)


def _download_video(url, with_subs, simulate, settings, tools, info, private_source):
    with_subs = settings.subtitles if with_subs is None else with_subs
    video_id = settings.video_format
    format_selector = select_video_format(video_id) if video_id else settings.format
    # Frozen Windows yt-dlp executables may ignore PYTHONUTF8. Set their own
    # output encoding too, so non-Latin titles survive captured output.
    args = ["--encoding", "utf-8", "--no-playlist", "--abort-on-error", "--embed-metadata",
            "--merge-output-format", settings.container, "--concurrent-fragments", str(settings.concurrent_fragments),
            "--retries", "3", "--fragment-retries", "3", "--socket-timeout", "20",
            "--no-write-subs", "--no-write-auto-subs", "--no-embed-subs",
            "--no-write-thumbnail", "--no-embed-thumbnail", "--no-write-info-json"]
    if settings.allow_translated != "yes":
        args += ["--extractor-args", "youtube:skip=translated_subs"]
    if settings.proxy:
        args += ["--proxy", settings.proxy]
    if private_source:
        args = ["--ignore-config", "--abort-on-unavailable-fragments", "--no-progress", *args]
    try:
        if info is None:
            print("[解析] 正在读取节目日期和可用格式……", flush=True)
            extracted = subprocess.run([*tools.ytdlp, *tools.js_args, *args, "-f", format_selector,
                                        "--simulate", "--dump-single-json", "--", url],
                                       capture_output=True, text=True, encoding="utf-8", errors="replace")
            if extracted.returncode and not private_source and is_youtube_url(url):
                reason = youtube_login_error(extracted.stderr)
                if reason:
                    print(f"[YouTube 登录] {reason}", file=sys.stderr, flush=True)
                    return YOUTUBE_LOGIN_FAILED
            if extracted.stderr and not private_source:
                print(extracted.stderr, end="", file=sys.stderr, flush=True)
            if extracted.returncode:
                return extracted.returncode
            info = json.loads(extracted.stdout)
        if not isinstance(info, dict) or not info.get('id') or info.get('_type') in ('playlist', 'multi_video'):
            raise ValueError('Expected one video')
    except (ValueError, TypeError):
        print('[解析失败] 未取得单个视频的有效元数据，未创建下载目录。')
        return 1
    date_info = choose_programme_date(info)
    date_label = date_info['date'] or '节目日期未知'
    date_sources = {'title': '标题中的节目日期', 'description': '简介中的播出日期',
                    'release_date': '平台首播日期', 'upload_date': '平台发布日期',
                    'unknown': '未找到可靠日期'}
    if not private_source:
        video = next((item for item in info.get('requested_formats') or [info] if has_video(item)), None)
        if video and not video_id and info.get('extractor_key') == 'Youtube':
            enhanced = enhanced_video_at_same_resolution(info.get('formats') or [], video)
            if enhanced:
                video = enhanced
                video_id = enhanced['format_id']
                format_selector = select_video_format(video_id)
        print_video_formats(info, video, show_candidates=simulate)
    if simulate:
        # Preview must not reserve a sequence number or create output artifacts.
        preview_name = format_destination_name(date_label, '序号', info.get('title'))
        print(f"[日期预览] {date_label}；依据：{date_sources[date_info['source']]}")
        print(f"[目录预览] {settings.output / preview_name}（序号在实际下载时分配）")
        print('[诊断完成] 未下载媒体、字幕或封面。')
        return 0
    destination = reserve_destination(settings.output, info, date_info)
    organization = json.loads((destination / '.download.json').read_text(encoding='utf-8'))
    print('[节目日期] {}；依据：{}'.format(organization['programme_date'] or '节目日期未知',
                                       date_sources.get(organization['date_source'], '已保存的日期依据')), flush=True)
    print(f'[节目目录] {destination}', flush=True)
    with tempfile.TemporaryDirectory(prefix="subtitle-sources-") as scratch:
        metadata = Path(scratch)
        run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12]
        media_temp = settings.output / ".yt-dlp-work" / run_id
        # Store signed media addresses only in private temporary files. Removing
        # webpage_url prevents yt-dlp's load-info error fallback from re-extracting.
        loaded = copy.deepcopy(info)
        for key in ('webpage_url', 'requested_downloads', 'requested_subtitles', 'filepath',
                    '_filename', 'filename', '__files_to_move'):
            loaded.pop(key, None)
        source = metadata / 'source.info.json'
        source.write_text(json.dumps(loaded, ensure_ascii=False), encoding='utf-8')
        (metadata / 'organization.json').write_text(json.dumps(organization, ensure_ascii=False), encoding='utf-8')
        # Preserve the original date-and-sequence media basename when retrying a finished folder.
        media_stem = destination.name.removeprefix(FINISHED_PREFIX).partition(' ')[0]
        if video_id:
            # Keep a previously archived ordinary stream and reuse the exact variant on retry.
            media_stem += f'.f{video_id}'
        template_directory = destination.name.replace('%', '%%')
        template = f'{template_directory}/{media_stem}.%(ext)s'
        # Supply fallback identity/path evidence even if media fails before video:.
        selected = {key: info.get(key) for key in ('id', 'title', 'webpage_url', 'extractor_key', 'language',
                                                 'subtitles', 'automatic_captions')}
        selected['_filename'] = str(destination / (media_stem + '.' + str(info.get('ext') or settings.container)))
        (metadata / 'selected.jsonl').write_text(json.dumps(selected, ensure_ascii=False)+'\n', encoding='utf-8')
        args += ["-f", format_selector, "-P", "home:" + str(settings.output), "-o", template,
                 "-P", "temp:" + str(media_temp),
                 "--print-to-file", "video:%(.{id,title,webpage_url,extractor_key,language,subtitles,automatic_captions,requested_subtitles,_filename,filename,ext})j", str(metadata / "selected.jsonl"),
                 "--print-to-file", "video:%()j", str(metadata / "media-info.jsonl"),
                 "--print-to-file", "before_dl:%(.{id,requested_subtitles,__files_to_move})j", str(metadata / "before_dl.jsonl"),
                 "--print-to-file", "after_move:%(.{id,filepath,requested_subtitles})j", str(metadata / "after_move.jsonl"),
                 "--no-simulate"]
        try:
            print("[媒体阶段] 先下载媒体；字幕失败不会阻断媒体。", flush=True)
            # yt-dlp appends print-to-file snapshots; fallback evidence is written
            # separately and restored only if no video-stage snapshot is produced.
            fallback = (metadata / 'selected.jsonl').read_text(encoding='utf-8')
            (metadata / 'selected.jsonl').unlink()
            media = subprocess.run([*tools.ytdlp, *tools.js_args, *args,
                                    "--load-info-json", str(source)],
                                   capture_output=private_source)
            status = media.returncode
            if status and private_source:
                print_private_download_error(media.stderr.decode('utf-8', errors='replace'))
            if not (metadata / 'selected.jsonl').is_file():
                (metadata / 'selected.jsonl').write_text(fallback, encoding='utf-8')
            final = metadata / "after_move.jsonl"
            media_completed = status == 0 and final.is_file() and bool(final.stat().st_size)
            if media_completed:
                download_cover_phase(metadata, info, destination, settings.proxy, tools=tools)
                production = destination / PRODUCTION_DIRECTORY
                try:
                    for name in (REVIEW_DIRECTORY, DELIVERY_DIRECTORY, WORK_DIRECTORY):
                        (production / name).mkdir(parents=True, exist_ok=True)
                    print(f'[字幕制作] {production}（校对、交付、工作稿）', flush=True)
                except OSError as error:
                    print(f'[字幕制作] 无法建齐制作目录：{error}。媒体下载结果仍会记录。', file=sys.stderr)
            else:
                (metadata / 'cover-results.json').write_text(json.dumps({'status': 'not_attempted_media_failed', 'path': None}), encoding='utf-8')
            if with_subs == "yes":
                if media_completed:
                    download_subtitle_phase(str(metadata), str(settings.output), settings.languages,
                                            settings.allow_translated, run_id, settings.proxy,
                                            ytdlp_command=[*tools.ytdlp, '--ignore-config'] if private_source else tools.ytdlp,
                                            private_source=private_source)
                else:
                    (metadata / "subtitle-results.json").write_text(json.dumps({
                        "status": "not_attempted_media_failed", "exit_code": None, "rate_limited": False,
                        "attempted_count": 0, "files": []}), encoding="utf-8")
            record_status = write_source_manifest(str(metadata), url, with_subs, settings.languages,
                                                  status, tools.version, run_id, settings.allow_translated,
                                                  ffprobe_command=tools.ffprobe)
            if status:
                return status
            if record_status:
                print("[注意] 媒体阶段已结束，但来源记录/结果核对未完成；已下载文件保留。")
                return 1
            return 0
        finally:
            remove_empty_work_directories(media_temp)


def download_cover_phase(scratch, info, destination, proxy, *, tools):
    """Best-effort thumbnail sidecar; failed cover requests never undo media."""
    root, destination = Path(scratch), Path(destination)
    target = destination / 'cover.jpg'
    result = {'status': 'not_available', 'path': None, 'yt_dlp_exit_code': None}
    try:
        if os.path.lexists(target):
            result.update(status='preserved_existing', path=str(target))
        elif info.get('thumbnail') or info.get('thumbnails'):
            stage = root / 'cover'
            stage.mkdir()
            loaded = copy.deepcopy(info)
            for key in ('webpage_url', 'requested_downloads', 'requested_subtitles', 'filepath',
                        '_filename', 'filename', '__files_to_move'):
                loaded.pop(key, None)
            source = stage / 'cover.info.json'
            source.write_text(json.dumps(loaded, ensure_ascii=False), encoding='utf-8')
            template = str(stage / 'cover').replace('%', '%%') + '.%(ext)s'
            args = [*tools.ytdlp, '--encoding', 'utf-8', '--load-info-json', str(source),
                    '--skip-download', '--no-simulate', '--no-playlist', '--abort-on-error', '--write-thumbnail',
                    '--convert-thumbnails', 'jpg', '--no-write-subs', '--no-write-auto-subs',
                    '--no-embed-subs', '--no-embed-metadata', '--no-embed-thumbnail',
                    '--no-write-info-json', '--retries', '0', '--socket-timeout', '20',
                    '-o', template, '-o', 'thumbnail:' + template]
            if proxy:
                args += ['--proxy', proxy]
            print('[封面阶段] 保存独立 cover.jpg……', flush=True)
            response = subprocess.run(args, capture_output=True, text=True, encoding='utf-8',
                                      errors='replace', timeout=90)
            result['yt_dlp_exit_code'] = response.returncode
            picture = stage / 'cover.jpg'
            if response.returncode == 0 and picture.is_file() and picture.stat().st_size:
                # Publish only complete files; never retain a partial copy as cover.jpg.
                saved = publish_file_if_absent(picture, target)
                result.update(status='saved' if saved else 'preserved_existing', path=str(target))
            else:
                result['status'] = 'download_or_conversion_failed'
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result.update(status='download_or_conversion_failed', error_type=type(error).__name__)
    (root / 'cover-results.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    if result['status'] == 'saved':
        print('[封面] ' + str(target), flush=True)
    elif result['status'] == 'preserved_existing':
        print('[封面] 保留已有 cover.jpg。', flush=True)
    elif result['status'] == 'not_available':
        print('[封面] 平台未提供封面，视频继续保留。', flush=True)
    else:
        print('[封面] 下载或转换未完成；视频已保留，详情见来源记录。', flush=True)
    return result

def write_source_manifest(scratch, input_url, with_subs, patterns, exit_code, ytdlp_version, run_id, allow_translated="no", *, ffprobe_command=None):
    ffprobe_command = ffprobe_command or ["ffprobe"]
    allow_translated = allow_translated == 'yes'
    exit_code = int(exit_code)

    def snapshot(name):
        path = Path(scratch, name + '.jsonl')
        if not path.is_file():
            return {}
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if len(rows) > 1:
            raise ValueError('本次返回多个视频，无法安全生成单视频来源记录')
        return rows[0] if rows else {}

    def safe_url(value):
        """Only persist a public page URL; never media/caption signatures or cookies."""
        parts = urlsplit(value or '')
        host = (parts.hostname or '').lower()
        if parts.scheme not in ('http', 'https') or not host:
            return None
        query = parse_qs(parts.query)
        keep = {'v': query['v'][-1]} if host in ('youtube.com', 'www.youtube.com', 'm.youtube.com') and query.get('v') else {}
        return urlunsplit((parts.scheme, host, parts.path, urlencode(keep), ''))

    def params(track):
        query = parse_qs(urlsplit(track.get('url') or '').query)
        # Whitelist tiny, meaningful fields rather than exposing the signed URL.
        return {key: values[-1] for key, values in query.items()
                if key in ('lang', 'tlang', 'kind') and values
                and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', values[-1])}

    def same_track(selected, candidate):
        if selected.get('url'):
            return selected.get('url') == candidate.get('url') and selected.get('ext') == candidate.get('ext')
        return bool(selected.get('data')) and selected.get('data') == candidate.get('data') and selected.get('ext') == candidate.get('ext')

    def source_of(language, selected, info):
        ordinary = any(same_track(selected, candidate) for candidate in (info.get('subtitles') or {}).get(language, []))
        automatic = any(same_track(selected, candidate) for candidate in (info.get('automatic_captions') or {}).get(language, []))
        query = params(selected)
        catalog = 'subtitles' if ordinary else ('automatic_captions' if automatic else 'unknown')
        if catalog == 'unknown':
            category = 'unknown'
        elif query.get('tlang'):
            category = 'platform_automatic_translation'
        elif ordinary:
            category = 'platform_subtitles'
        elif query.get('kind') == 'asr':
            category = 'platform_automatic_asr'
        else:
            category = 'unknown'
        return {
            'category': category,
            'catalog': catalog,
            'evidence': query,
            'same_language_regular_preferred': ordinary and language in (info.get('automatic_captions') or {}),
            'original_audio_language_verified': False,
        }

    def existing_path(raw):
        if not isinstance(raw, str) or not raw:
            return None
        path = Path(raw).expanduser().absolute()
        return path if path.is_file() else None

    def resolved_subtitle_path(language, actual, downloaded):
        path = existing_path(actual.get('filepath'))
        if path:
            return path
        # MoveFiles changes the media filepath but leaves requested_subtitles paths
        # at their old temp locations. Resolve only the captured move mapping plus
        # the converter-confirmed extension; never glob nearby/older subtitle files.
        original = ((downloaded.get('requested_subtitles') or {}).get(language) or {}).get('filepath')
        destination = (downloaded.get('__files_to_move') or {}).get(original)
        extension = actual.get('ext')
        reported_path = actual.get('filepath')
        if not (original and destination and reported_path and isinstance(extension, str)
                and re.fullmatch(r'[A-Za-z0-9]+', extension)):
            return None
        converted_original = Path(original).with_suffix('.' + extension).absolute()
        if Path(reported_path).absolute() != converted_original:
            return None
        return existing_path(str(Path(destination).with_suffix('.' + extension)))

    def inspect_media(path):
        result = {'path': str(path) if path else None, 'exists': bool(path),
                  'probe_status': 'not_available', 'tracks': {'video': [], 'audio': [], 'subtitle': []}}
        if not path:
            return result
        result['size_bytes'] = path.stat().st_size
        try:
            probe = subprocess.run([*ffprobe_command, '-v', 'error', '-show_streams', '-of', 'json', str(path)],
                                   capture_output=True, text=True, encoding='utf-8', errors='replace', check=True, timeout=30)
            for stream in json.loads(probe.stdout).get('streams', []):
                kind = stream.get('codec_type')
                if kind not in result['tracks']:
                    continue
                item = {key: stream[key] for key in ('index', 'codec_name', 'width', 'height', 'sample_rate', 'channels') if key in stream}
                item['language'] = (stream.get('tags') or {}).get('language')
                result['tracks'][kind].append(item)
            result['probe_status'] = 'ok'
        except (OSError, ValueError, subprocess.SubprocessError):
            result['probe_status'] = 'failed'
        return result

    def ffprobe_version():
        try:
            result = subprocess.run([*ffprobe_command, '-version'], capture_output=True, text=True, encoding='utf-8', errors='replace', check=True, timeout=5)
            first_line = result.stdout.splitlines()[0]
            return first_line.split(' Copyright')[0] if first_line.startswith('ffprobe version ') else 'unknown'
        except (OSError, IndexError, subprocess.SubprocessError):
            return 'unknown'

    def write_json_atomic(destination, document):
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=destination.parent,
                                             prefix='.' + destination.name + '.', delete=False) as output:
                temporary = output.name
                json.dump(document, output, ensure_ascii=False, indent=2)
                output.write('\n')
            os.replace(temporary, destination)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    try:
        before = snapshot('selected')
        downloaded = snapshot('before_dl')
        final = snapshot('after_move')
        if not before:
            print('[来源记录] 未取得素材元数据，无法生成记录；不把本次视为成功。')
            return 1
        if any(info and info.get('id') != before.get('id') for info in (downloaded, final)):
            raise ValueError('下载前后的素材 ID 不一致')

        final_path = existing_path(final.get('filepath'))
        expected = before.get('_filename') or before.get('filename')
        manifest_base = Path(final.get('filepath') or expected or '').expanduser().absolute()
        if not (final.get('filepath') or expected):
            raise ValueError('无法确定来源记录保存位置')
        # Failure records have a different name, preserving an earlier successful record.
        completed = exit_code == 0 and bool(final_path)
        suffix = '.sources.json' if completed else '.sources.failed.json'
        destination = manifest_base.with_suffix(suffix)
        safe_id = re.sub(r'[^A-Za-z0-9_-]', '_', str(before.get('id') or 'unknown'))[:80]
        safe_run = re.sub(r'[^A-Za-z0-9_-]', '_', run_id)
        history_path = destination.parent / 'sources-history' / (safe_id + '.' + safe_run + '.json')
        media = inspect_media(final_path)
        selected = before.get('requested_subtitles') or {}
        phase_path = Path(scratch, 'subtitle-results.json')
        phase = json.loads(phase_path.read_text(encoding='utf-8')) if phase_path.is_file() else None
        plan_path = Path(scratch, 'subtitle-plan.json')
        plan = json.loads(plan_path.read_text(encoding='utf-8')) if plan_path.is_file() else None
        organization_path = Path(scratch, 'organization.json')
        organization = json.loads(organization_path.read_text(encoding='utf-8')) if organization_path.is_file() else None
        cover_path = Path(scratch, 'cover-results.json')
        cover = json.loads(cover_path.read_text(encoding='utf-8')) if cover_path.is_file() else {'status': 'not_requested', 'path': None}
        if plan is not None:
            selected = {item['language']: item['track'] for item in plan['selected']}
        after_subs = final.get('requested_subtitles') or {}
        downloaded_subs = downloaded.get('requested_subtitles') or {}
        subtitles = []
        if with_subs == 'yes':
            for language, track in selected.items():
                actual = after_subs.get(language) if final else downloaded_subs.get(language)
                actual = actual or {}
                path = resolved_subtitle_path(language, actual, downloaded) if final else existing_path(actual.get('filepath'))
                saved_srt = bool(final and path and path.stat().st_size > 0 and actual.get('ext') == 'srt' and path.suffix.lower() == '.srt')
                status = 'saved_srt' if saved_srt else ('saved_other_format' if path else 'not_saved_or_not_confirmed')
                if path and not final:
                    status = 'downloaded_conversion_or_embedding_not_confirmed'
                subtitles.append({
                    'language': language,
                    'source': source_of(language, track, before),
                    'status': status,
                    'path': str(path) if path else None,
                    'format': actual.get('ext') if path else None,
                })
        if phase is not None:
            # Per-track completion evidence is authoritative; do not guess paths from old files.
            subtitles = []
            for result in phase.get('files', []):
                language = result['language']
                track = selected.get(language, {})
                path = existing_path(result.get('path'))
                confirmed = result.get('status') == 'saved_srt' and result.get('phase_confirmed') and result.get('yt_dlp_exit_code') == 0 and path and path.stat().st_size > 0 and path.suffix.lower() == '.srt' and run_id in path.name
                status = 'saved_srt' if confirmed else result.get('status', 'not_saved_or_not_confirmed')
                if status == 'saved_srt' and not confirmed:
                    status = 'not_saved_or_not_confirmed'
                    path = None
                subtitles.append({'language': language, 'source': source_of(language, track, before),
                                  'status': status, 'path': str(path) if path else None,
                                  'format': path.suffix[1:] if path else None,
                                  'yt_dlp_exit_code': result.get('yt_dlp_exit_code'),
                                  'phase_confirmed': bool(confirmed), 'error': result.get('error')})
        saved_count = sum(item['status'] == 'saved_srt' for item in subtitles)
        if with_subs != 'yes':
            subtitle_status = 'disabled'
        elif phase and phase.get('status') in ('selection_failed', 'not_attempted_media_failed'):
            subtitle_status = phase['status']
        elif not selected:
            subtitle_status = 'no_matching_subtitles'
        elif saved_count == len(subtitles):
            subtitle_status = 'saved_srt'
        elif saved_count:
            subtitle_status = 'partial'
        else:
            subtitle_status = 'not_ready'

        document = {
            'schema_version': 2,
            'run_id': run_id,
            'history_path': str(history_path),
            'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'tools': {'yt_dlp': ytdlp_version, 'ffprobe': ffprobe_version(), 'python': sys.version.split()[0]},
            'source': {'id': before.get('id'), 'title': before.get('title'),
                       'page_url': safe_url(before.get('webpage_url') or input_url),
                       'extractor': before.get('extractor_key'),
                       'audio_language_reported_by_extractor': before.get('language')},
            'download': {'status': 'completed' if completed else 'failed_or_incomplete',
                         'yt_dlp_exit_code': exit_code, 'after_move_confirmed': bool(final)},
            'media': media,
            'organization': organization,
            'cover': cover,
            'subtitles': {'enabled': with_subs == 'yes', 'requested_language_patterns': patterns,
                          'allow_translated_subs': allow_translated, 'delivery': 'sidecar_only_no_new_embedded_tracks',
                          'rate_limited': bool(phase and phase.get('rate_limited')),
                          'phase_exit_code': phase.get('exit_code') if phase else None,
                          'attempted_count': phase.get('attempted_count') if phase else None,
                          'excluded_by_policy': (plan or {}).get('excluded', []),
                          'status': subtitle_status, 'selected_count': len(subtitles),
                          'saved_srt_count': saved_count,
                          'available_languages': {
                              'platform_subtitles': sorted((before.get('subtitles') or {}).keys()),
                              'platform_automatic_captions': sorted((before.get('automatic_captions') or {}).keys()),
                          }, 'files': subtitles},
            'notes': [
                'platform_subtitles 表示平台普通字幕，不保证官方、人工制作或原语。',
                '自动翻译依据所选字幕 URL 的 tlang；自动识别依据 automatic_captions 与 kind=asr；不足以确认则标 unknown。',
                '语言代码、文件名及平台字幕类别均不能单独证明字幕与原始音频语言相同。',
                '仅记录本次逐轨阶段确认存在的独立字幕；内嵌轨道来自 ffprobe，不据此反推本次字幕成功或来源。',
                '本次不新增内嵌字幕，避免重写已完成媒体；独立 SRT 可直接导入工作台。',
                '字幕 429 可能是平台自动翻译接口限制，不保证延时或升级能解决；遇到 429 立即停止余下字幕请求。',
                '字幕复用媒体阶段元数据；长视频下载后签名地址可能过期，失败不自动刷新元数据或高频重试。',
            ],
        }
        # Keep each run's provenance even when a later subtitle-disabled run updates latest.
        write_json_atomic(history_path, document)
        write_json_atomic(destination, document)

        print('[视频完成] ' + str(final_path) if completed else '[下载未完成] 见 yt-dlp 错误；来源记录不将现存旧视频视为本次成功。')
        if final_path and media['probe_status'] == 'ok':
            print('[轨道] 视频 {} / 音频 {} / 内嵌字幕 {}'.format(*(len(media['tracks'][kind]) for kind in ('video', 'audio', 'subtitle'))))
        elif final_path:
            print('[轨道] ffprobe 读取失败；已保留视频，轨道类型尚未确认。')
        labels = {'disabled': '本次关闭字幕', 'no_matching_subtitles': '未取得匹配语言字幕，不代表平台没有字幕',
                  'saved_srt': '已确认保存 {} 份 SRT'.format(saved_count), 'partial': '仅部分 SRT 已确认保存',
                  'not_ready': '字幕下载、转换或保存未完成，不能视为原文字幕已就绪',
                  'selection_failed': '字幕选择或阶段执行失败，媒体结果单独报告',
                  'not_attempted_media_failed': '媒体阶段未完成，本次未请求字幕'}
        print('[字幕] ' + labels[subtitle_status])
        print('[字幕交付] 独立 SRT；本次不新增内嵌轨。')
        if phase and phase.get('rate_limited'):
            print('[字幕限流] 收到 HTTP 429，已停止剩余字幕请求；已成功媒体和字幕保留。此问题可能来自平台接口限制，不保证延时或升级能解决。')
        source_labels = {'platform_subtitles': '平台普通字幕（不保证官方或人工制作）', 'platform_automatic_asr': '平台自动识别',
                         'platform_automatic_translation': '平台自动翻译', 'unknown': '来源类型无法确认'}
        for item in subtitles:
            print('  {}：{}；{}'.format(item['language'], source_labels[item['source']['category']], item['path'] or item['status']))
        print('[来源记录] ' + str(destination))
        if completed and subtitle_status in ('partial', 'not_ready'):
            print('[提示] 视频已保存，但字幕尚未齐备；请先检查来源记录再决定是否进行语音识别。')
        return 0 if completed else 1
    except (OSError, ValueError, TypeError, KeyError) as error:
        print('[来源记录失败] 无法生成完整记录；已下载媒体保留，请勿据此认定字幕齐备。')
        return 1


def print_private_download_error(stderr):
    """Report the failure class without exposing signed URLs in tool diagnostics."""
    status = re.search(r'(?i)HTTP(?:\s+Error)?\s+(\d{3})\b', stderr)
    detail = f'HTTP {status[1]}' if status else '请检查流是否可用、播放授权是否已过期'
    if 'DRM' in stderr:
        detail = '提取器报告 DRM'
    print(f'[下载失败] {detail}。', file=sys.stderr, flush=True)


def download_subtitle_phase(scratch, output, patterns, allow_translated, run_id, proxy, *,
                            ytdlp_command=None, private_source=False):
    ytdlp_command = ytdlp_command or ["yt-dlp"]
    root, destination = Path(scratch), Path(output).expanduser().absolute()
    results = {'status': 'completed', 'exit_code': 0, 'rate_limited': False,
               'attempted_count': 0, 'files': []}

    def save_results():
        (root / 'subtitle-results.json').write_text(json.dumps(results, ensure_ascii=False), encoding='utf-8')

    def one_snapshot(path):
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if len(rows) != 1:
            raise ValueError('Expected exactly one video snapshot')
        return rows[0]

    def query(track):
        return parse_qs(urlsplit(track.get('url') or '').query)

    def acceptable(track, catalog, language):
        if allow_translated == 'yes':
            return True
        params = query(track)
        if params.get('tlang'):
            return False
        return catalog == 'subtitles' or params.get('kind') == ['asr'] or language.endswith('-orig')

    def pick_format(tracks):
        for extension in ('vtt', 'srt'):
            matches = [track for track in tracks if track.get('ext') == extension]
            if matches:
                return matches[-1]
        return tracks[-1]

    try:
        info = one_snapshot(root / 'media-info.jsonl')
        completed_media = one_snapshot(root / 'after_move.jsonl')
        media_path = Path(completed_media['filepath']).expanduser().absolute()
        if completed_media.get('id') != info.get('id') or not media_path.is_file():
            raise ValueError('Media completion does not match subtitle source')
        # Follow yt-dlp's actual sanitized directory, never reconstruct it from title.
        media_path.relative_to(destination)
        destination = media_path.parent / PRODUCTION_DIRECTORY / WORK_DIRECTORY / PLATFORM_SUBTITLE_DIRECTORY
        available, excluded = {}, []
        normal = info.get('subtitles') or {}
        automatic = info.get('automatic_captions') or {}
        # Platform ordinary subtitles take precedence for an identical language.
        # Keep a distinct -orig ASR resource even when an ordinary same-language track
        # exists: language labels do not verify actual content. Deduplicate exact resources only.
        # Prefer the -orig ASR alias before its duplicate URL without the suffix.
        automatic_languages = sorted(automatic, key=lambda key: not key.endswith('-orig'))
        for catalog, values, languages in (('subtitles', normal, list(normal)),
                                          ('automatic_captions', automatic, automatic_languages)):
            for language in languages:
                if language in available:
                    continue
                tracks = [track for track in values[language] if acceptable(track, catalog, language)]
                if not tracks:
                    excluded.append({'language': language, 'reason': 'translated_or_unconfirmed_automatic_track'})
                    continue
                available[language] = {'language': language, 'catalog': catalog, 'track': pick_format(tracks)}
        chosen = []
        for expression in patterns.split(','):
            expression = expression.strip()
            if not expression:
                continue
            negative = expression.startswith('-')
            pattern = expression[1:] if negative else expression
            matches = list(available) if pattern == 'all' else [language for language in available if re.fullmatch(pattern, language)]
            if negative:
                chosen = [language for language in chosen if language not in matches]
            else:
                chosen.extend(language for language in matches if language not in chosen)
        selected, seen = [], set()
        for language in chosen:
            item = available[language]
            track = item['track']
            fingerprint = (track.get('url'), track.get('data'), track.get('ext'))
            if fingerprint in seen:
                excluded.append({'language': language, 'reason': 'duplicate_caption_resource'})
                continue
            seen.add(fingerprint)
            selected.append(item)
        plan = {'allow_translated_subs': allow_translated == 'yes', 'selected': selected, 'excluded': excluded}
        (root / 'subtitle-plan.json').write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
        if not selected:
            results['status'] = 'no_matching_subtitles'
        else:
            destination.mkdir(parents=True, exist_ok=True)
        print('[字幕阶段] 已完成媒体；将独立请求 {} 条字幕，逐轨转换为 SRT。'.format(len(selected)), flush=True)
        for index, item in enumerate(selected):
            language = item['language']
            result = {'language': language, 'status': 'not_attempted', 'path': None,
                      'yt_dlp_exit_code': None, 'phase_confirmed': False, 'error': None}
            results['files'].append(result)
            if results['rate_limited']:
                result.update(status='not_attempted_rate_limit', error='Stopped after an earlier HTTP 429')
                save_results()
                continue
            selected_info = copy.deepcopy(info)
            # Do not re-use stale per-download paths or selection state from the media phase.
            for key in ('webpage_url', 'requested_downloads', 'requested_subtitles', 'filepath', '_filename', 'filename', '__files_to_move'):
                selected_info.pop(key, None)
            selected_info['subtitles'] = {language: [item['track']]} if item['catalog'] == 'subtitles' else {}
            selected_info['automatic_captions'] = {language: [item['track']]} if item['catalog'] == 'automatic_captions' else {}
            source = root / f'caption-{index}.info.json'
            source.write_text(json.dumps(selected_info, ensure_ascii=False), encoding='utf-8')
            before = root / f'caption-{index}.before.jsonl'
            after = root / f'caption-{index}.after.jsonl'
            # Every media and sidecar template includes this run's random identity.
            # No globbing, inferred filenames, or old neighboring files count as evidence.
            template = str(destination / (media_path.stem + '.' + run_id)).replace('%', '%%') + '.%(ext)s'
            args = [*ytdlp_command, '--encoding', 'utf-8', '--load-info-json', str(source), '--skip-download', '--no-playlist',
                    '--abort-on-error',
                    '--write-subs', '--write-auto-subs', '--no-embed-subs', '--no-embed-metadata',
                    '--no-write-thumbnail', '--no-embed-thumbnail', '--no-write-info-json',
                    '--sub-langs', '^' + re.escape(language) + '$', '--sub-format', 'vtt/srt/best',
                    '--convert-subs', 'srt', '--retries', '0', '--fragment-retries', '0',
                    '--socket-timeout', '20', '--no-simulate', '-P', 'home:' + str(destination),
                    '-o', template, '-o', 'subtitle:' + template,
                    '--print-to-file', 'before_dl:%(.{id,requested_subtitles,__files_to_move})j', str(before),
                    '--print-to-file', 'after_video:%(.{id,requested_subtitles,requested_downloads})j', str(after)]
            if proxy:
                args += ['--proxy', proxy]
            results['attempted_count'] += 1
            print('[字幕请求] ' + language, flush=True)
            response = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace')
            if response.stdout and not private_source:
                print(response.stdout, end='', flush=True)
            if response.returncode and private_source:
                print_private_download_error(response.stderr)
            elif response.stderr and not private_source:
                print(response.stderr, end='', file=sys.stderr, flush=True)
            result['yt_dlp_exit_code'] = response.returncode
            final_info = one_snapshot(after) if after.is_file() else {}
            actual = (final_info.get('requested_subtitles') or {}).get(language) or {}
            for downloaded in final_info.get('requested_downloads') or []:
                if (downloaded.get('requested_subtitles') or {}).get(language):
                    actual = downloaded['requested_subtitles'][language]
            path = Path(actual.get('filepath') or '')
            valid_path = bool(actual.get('filepath') and path.is_file() and path.stat().st_size > 0 and run_id in path.name and path.absolute().parent == destination)
            if response.returncode == 0 and final_info.get('id') == info.get('id') and valid_path and actual.get('ext') == 'srt' and path.suffix.lower() == '.srt':
                result.update(status='saved_srt', path=str(path.absolute()), phase_confirmed=True)
            else:
                result.update(status='download_or_conversion_failed', error='Caption request/conversion did not finish; cached signed URL may have expired. No automatic retry.')
                results['exit_code'] = response.returncode or 1
                # Preserve independently downloaded source captions even when conversion fails.
                # This is partial evidence, never a successfully completed SRT.
                if before.is_file():
                    downloaded = one_snapshot(before)
                    raw = (downloaded.get('requested_subtitles') or {}).get(language) or {}
                    raw_path = Path(raw.get('filepath') or '')
                    if raw.get('filepath') and raw_path.is_file() and raw_path.stat().st_size > 0 and run_id in raw_path.name and raw_path.absolute().parent == destination:
                        result['path'] = str(raw_path.absolute())
                        result['status'] = 'downloaded_conversion_not_confirmed'
            if re.search(r'(?i)(?:HTTP(?:\s+Error)?|status(?:\s+code)?)[^\n]{0,24}\b429\b|Too Many Requests', response.stdout + '\n' + response.stderr):
                results.update(rate_limited=True, status='rate_limited', exit_code=response.returncode or 1)
                result.update(status='rate_limited', error='HTTP 429; remaining subtitle requests were stopped')
            save_results()
        save_results()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        results.update(status='selection_failed', exit_code=1)
        save_results()
        # Exception details can contain a signed URL; keep public diagnostics bounded.
        print('[字幕阶段失败] 无法完成字幕选择或逐轨处理；媒体保留，详情已记录为未完成。', file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    parser = argparse.ArgumentParser(description="YouTube 高画质下载器（Mac / Windows）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="仅检查本地依赖")
    mode.add_argument("--simulate", action="store_true", help="仅解析视频和格式，不下载文件")
    mode.add_argument("--clear-login", action="store_true", help="清除下载器保存的 YouTube 登录来源")
    parser.add_argument("--video-format", metavar="ID", help="选用指定视频格式，另存为带格式编号的文件")
    auth = parser.add_mutually_exclusive_group()
    auth.add_argument("--cookies-from-browser", metavar="BROWSER", help="使用已登录的本地浏览器会话，例如 chrome")
    auth.add_argument("--cookies", metavar="FILE", type=Path, help="使用本地 Netscape 格式 YouTube Cookie 文件")
    parser.add_argument("url", nargs="?", help="单个视频链接；省略则进入交互模式")
    args = parser.parse_args(argv)
    login_path = youtube_login_path()
    if args.clear_login:
        if args.url or args.video_format or args.cookies_from_browser or args.cookies:
            parser.error("--clear-login 请单独使用")
        login_path.unlink(missing_ok=True)
        print("[YouTube 登录] 已清除下载器保存的登录来源。")
        return 0
    if args.check and args.url:
        parser.error("--check 不接受视频链接")
    if args.simulate and not args.url:
        parser.error("--simulate 需要视频链接")
    if args.url and urlsplit(args.url).scheme not in ("http", "https"):
        parser.error("视频链接须使用 http:// 或 https://")
    if args.video_format and not FORMAT_ID.fullmatch(args.video_format):
        parser.error("--video-format 需要填写单个格式编号")
    if args.cookies_from_browser:
        login = YouTubeLogin("--cookies-from-browser", args.cookies_from_browser)
    elif args.cookies:
        login = YouTubeLogin("--cookies", str(args.cookies.expanduser().absolute()))
    else:
        login = read_youtube_login(login_path)
    tools = check_dependencies()
    if tools is None:
        return 1
    settings = DownloadSettings.from_environment()
    settings.video_format = args.video_format
    show_settings(settings, tools)
    if login:
        source = "浏览器会话" if login.option == "--cookies-from-browser" else "Cookie 文件"
        print(f"YouTube 登录来源：{source}。")
    if args.check:
        print("[检查完成] 必需命令可用；此检查不会验证代理或连接 YouTube。")
        return 0
    if args.url:
        if args.simulate:
            print("[诊断] 仅解析视频和格式，不下载文件。")
        status = download_video(args.url, simulate=args.simulate, settings=settings, tools=tools, login=login)
        if status == YOUTUBE_LOGIN_FAILED:
            print("[提示] 可省略视频链接进入交互模式更换登录来源，或指定 --cookies-from-browser / --cookies。")
        return status
    while True:
        try:
            url = input("\n请粘贴 YouTube 视频链接（输入 q 退出）: ").strip()
        except EOFError:
            break
        if url.lower() == "q":
            break
        if not url or urlsplit(url).scheme not in ("http", "https"):
            print("[提示] 请输入 http:// 或 https:// 视频链接。")
            continue
        status = download_video(url, settings=settings, tools=tools, login=login)
        if status == 0:
            continue
        if status == YOUTUBE_LOGIN_FAILED:
            try:
                reply = input("输入 b 使用已登录的浏览器，c 使用 Cookie 文件，回车换链接，q 退出: ").strip().lower()
                if reply == "q":
                    break
                if reply == "b":
                    browser = input("按回车使用 Chrome，或输入其他浏览器名称（如 edge 或 firefox）: ").strip() or "chrome"
                    candidate = YouTubeLogin("--cookies-from-browser", browser)
                elif reply == "c":
                    value = input("本机 YouTube Cookie 文件路径: ").strip().strip('"')
                    if not value:
                        continue
                    candidate = YouTubeLogin("--cookies", str(Path(value).expanduser().absolute()))
                else:
                    continue
            except EOFError:
                break
            if download_video(url, settings=settings, tools=tools, login=candidate) == 0:
                login = candidate
                save_youtube_login(login_path, login)
            else:
                print("[提示] 同一链接已重试一次。核对上方错误后可重新粘贴链接。")
            continue
        print("[失败] 请查看上方具体错误；已完成媒体和字幕保留。")
        if settings.subtitles == "yes":
            try:
                reply = input("输入 r 仅重试视频（不下载字幕），回车换链接，q 退出: ").strip().lower()
            except EOFError:
                break
            if reply == "q":
                break
            if reply == "r":
                download_video(url, with_subs="no", settings=settings, tools=tools, login=login)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n[取消] 已停止；已完成文件与未完成媒体分片保留。")
        raise SystemExit(130)
    except (OSError, subprocess.SubprocessError) as error:
        # Never print command arguments or exceptions containing proxy credentials.
        print(f"[运行失败] {type(error).__name__}；请检查本地工具、网络和文件权限。", file=sys.stderr)
        raise SystemExit(1)
