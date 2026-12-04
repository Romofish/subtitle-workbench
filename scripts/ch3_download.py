#!/usr/bin/env python3
"""Archive CH3+ videos from an authorized HLS playback session."""
from __future__ import annotations

import argparse
from dataclasses import replace
from getpass import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

from ch3_credentials import read_login, save_login
from downloader import (DownloadSettings, check_dependencies, download_video,
                        downloads_directory, print_private_download_error)


ORIGIN = 'https://ch3plus.com'
ACCOUNTS_ORIGIN = 'https://accounts.ch3plus.com'
PREMIUM_HEADING = 'คอนเทนต์นี้รับชมได้เฉพาะ 3Plus Premium เท่านั้น'
MY_SAFE_ZONE = {
    '259146': ('24 ตุลาคม', '2025/10/545323414268'),
    '259609': ('31 ตุลาคม', '2025/10/439067074824'),
    '260116': ('7 พฤศจิกายน', '2025/11/681058972486'),
    '260636': ('14 พฤศจิกายน', '2025/11/726758234782'),
    '261197': ('21 พฤศจิกายน', '2025/11/980496720389'),
    '261753': ('28 พฤศจิกายน', '2025/11/236814629361'),
    '262247': ('5 ธันวาคม', '2025/12/257129548606'),
    '262784': ('12 ธันวาคม', '2025/12/692378160205'),
}


def programme_metadata(identifier):
    if identifier not in MY_SAFE_ZONE:
        return {}
    episode = list(MY_SAFE_ZONE).index(identifier) + 1
    date, cover = MY_SAFE_ZONE[identifier]
    return {
        'title': f'Behind the scene รักสุดท้าย My Safe Zone EP.{episode}',
        'air_date': f'ออกอากาศ ศุกร์ที่ {date} 2568',
        'thumbnail': f'https://assets.ch3plus.com/rerun/{cover}.jpg',
    }


def playback_url(url):
    parts = urlsplit(url)
    return (not any(character.isspace() for character in url)
            and parts.scheme == 'https' and parts.username is None and parts.password is None
            and parts.hostname is not None and parts.hostname.endswith('.byteark.com')
            and parts.path.lower().endswith('.m3u8'))


def page_identifier(url):
    parts = urlsplit(url)
    match = re.fullmatch(r'/v/(\d+)/?', parts.path)
    if parts.scheme != 'https' or parts.netloc.lower() != 'ch3plus.com' or not match:
        raise argparse.ArgumentTypeError('请输入 https://ch3plus.com/v/数字 格式的视频链接')
    return match[1]


class LoginRequired(Exception):
    """The official player is showing the Premium access screen."""


def browser_profile(channel):
    if os.name == 'nt':
        local = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        return local / 'SubtitleWorkbench' / ('ch3plus-' + channel)
    return Path.home() / 'Library' / 'Application Support' / 'SubtitleWorkbench' / ('ch3plus-' + channel)


def playback_after_saved_login(page, identifier, browser_error):
    """Submit saved credentials once through the official account form."""
    try:
        login = read_login()
    except (OSError, UnicodeError):
        return None
    current = urlsplit(page.url)
    if login is None or (current.scheme, current.netloc, current.path) != ('https', 'ch3plus.com', f'/v/{identifier}'):
        return None
    try:
        page.locator('.register > a:visible, .svod-login > a:visible').first.click(timeout=6000)
        account_iframe = page.locator(f'iframe[src^="{ACCOUNTS_ORIGIN}/authorize"]:visible')
        form = account_iframe.content_frame.locator('.login-password-form')
        password = form.locator('input[name="password"][type="password"]')
        password.wait_for(timeout=15000)
        if password.evaluate('() => location.origin + location.pathname') != f'{ACCOUNTS_ORIGIN}/login':
            return None
        username = form.locator('input[name="username"]')
        submit = form.get_by_role('button', name=re.compile(r'^(?:เข้าสู่ระบบ|log\s?in|sign\s?in)$', re.I))
        print('[登录] 正在使用本机保存的 CH3+ 登录信息。', flush=True)
        username.fill(login[0], timeout=4000)
        password.fill(login[1], timeout=4000)
        submit.click(timeout=4000)
        account_iframe.wait_for(state='hidden', timeout=16000)
        return capture_playback(page, identifier, browser_error)
    except (browser_error, LoginRequired):
        return None


def authorized_rows(identifiers, channel):
    """Let the viewer sign in normally and observe only successful playlist responses."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as error:
        raise RuntimeError('浏览器入口需要 Playwright。请运行 python -m pip install playwright。') from error

    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(
                browser_profile(channel), channel=channel, headless=False, locale='th-TH',
                chromium_sandbox=True, accept_downloads=False,
            )
        except Error as error:
            raise RuntimeError(f'无法打开 {channel} 浏览器。请检查安装，或关闭正在运行的 CH3+ 下载窗口后重试。') from error
        try:
            page = context.pages[0] if context.pages else context.new_page()
            prompted_for_login = False
            attempted_saved_login = False
            for identifier in identifiers:
                try:
                    try:
                        playback = capture_playback(page, identifier, Error)
                    except LoginRequired:
                        playback = None
                        if not attempted_saved_login:
                            attempted_saved_login = True
                            playback = playback_after_saved_login(page, identifier, Error)
                        if playback is None:
                            if prompted_for_login:
                                raise
                            prompted_for_login = True
                            print('[登录] 请在弹出的 Chrome/Edge 中登录 CH3+，确认会员视频可播放。', flush=True)
                            if os.environ.get("STUDIO_CH3_LOGIN") == "1":
                                page.wait_for_function(
                                    "() => Array.from(document.querySelectorAll('video')).some(v => v.readyState >= 2 && !v.paused)",
                                    timeout=300000)
                            else:
                                input('登录后回到下载窗口按回车继续，或按 Ctrl+C 退出。')
                            playback = capture_playback(page, identifier, Error)
                    page.goto('about:blank')
                except LoginRequired:
                    print(f'[CH3+] 当前账号无法播放 {ORIGIN}/v/{identifier}，请检查 3Plus Premium 权限。',
                          file=sys.stderr, flush=True)
                    playback = None
                except Error:
                    print(f'[CH3+] {ORIGIN}/v/{identifier} 未取得播放清单，请确认账号可观看。',
                          file=sys.stderr, flush=True)
                    playback = None
                yield playback
        finally:
            context.close()


def capture_playback(page, identifier, browser_error):
    playlists = []

    def observe(response):
        if response.ok and playback_url(response.url):
            playlists.append(response)

    page.on('response', observe)
    try:
        page.goto(f'{ORIGIN}/v/{identifier}', wait_until='domcontentloaded')
        ready = page.wait_for_function('''heading => {
            const premium = Array.from(document.querySelectorAll('h1,h2,h3,h4,[role="heading"]')).some(node => {
                const text = node.textContent.trim();
                return text === heading || (/3Plus Premium/i.test(text) && /only/i.test(text));
            });
            if (premium) return 'login';
            return document.querySelector('.video-js video') && 'player';
        }''', arg=PREMIUM_HEADING, timeout=25000)
        if ready.json_value() == 'login':
            raise LoginRequired()
        start = page.locator('.video-js button.vjs-big-play-button')
        if start.is_visible():
            start.click(timeout=5000)
        page.wait_for_function('''() => {
            const video = document.querySelector('.video-js video');
            return video && Number.isFinite(video.duration) && video.duration > 0;
        }''', timeout=30000)
        metadata = page.evaluate('''() => ({
            title: document.querySelector('meta[property="og:title"]')?.content,
            air_date: document.body.innerText.split('\\n').find(line => /^(ออกอากาศ|Aired on)/.test(line)),
            thumbnail: document.querySelector('meta[property="og:image"]')?.content,
            duration: document.querySelector('.video-js video').duration
        })''')
        for reply in playlists[:]:
            try:
                text = reply.text()
            except browser_error:
                continue
            if '#EXT-X-STREAM-INF:' in text and 'RESOLUTION=' in text:
                return dict(metadata, id=identifier, master=reply.url)
        raise browser_error('No authorized HLS master playlist')
    finally:
        page.remove_listener('response', observe)


def interactive_identifiers():
    print('CH3+ 视频下载\n\n  1   下载《My Safe Zone》花絮 EP.1–8\n  q   退出\n')
    while True:
        choice = input('输入 1，或粘贴 CH3+ 视频链接（多个链接用空格隔开）: ').strip()
        if choice.lower() == 'q':
            return []
        if choice == '1':
            return list(MY_SAFE_ZONE)
        if choice:
            try:
                return list(dict.fromkeys(page_identifier(url) for url in choice.split()))
            except argparse.ArgumentTypeError as error:
                print(error)


def archive_playback(playback, settings, tools, simulate=False):
    identifier = str(playback.get('id', ''))
    master = playback.get('master')
    if not re.fullmatch(r'\d+', identifier) or not isinstance(master, str) or not playback_url(master):
        raise ValueError('需要 CH3+ 视频编号和官网播放器签发的 ByteArk HLS 清单')
    official = programme_metadata(identifier)
    title = official.get('title') or playback.get('title')
    if not isinstance(title, str) or not title.strip():
        raise ValueError('缺少 CH3+ 官方标题')
    print(f'[CH3+] {title}', flush=True)
    args = [*tools.ytdlp, '--ignore-config', '--encoding', 'utf-8', '--referer', ORIGIN + '/',
            '--socket-timeout', '20', '--retries', '2', '--simulate', '--dump-single-json', '--no-playlist']
    if settings.proxy:
        args += ['--proxy', settings.proxy]
    extract = subprocess.run([*args, '--batch-file', '-'], input=master + '\n', capture_output=True,
                             text=True, encoding='utf-8', errors='replace', timeout=90)
    if extract.returncode:
        print_private_download_error(extract.stderr)
        return extract.returncode
    info = json.loads(extract.stdout)
    if not isinstance(info, dict) or not info.get('formats') or info.get('has_drm'):
        raise ValueError('播放器未提供可用的普通 HLS 视频格式')
    page = f'{ORIGIN}/v/{identifier}'
    thumbnail = official.get('thumbnail') or playback.get('thumbnail')
    if not isinstance(thumbnail, str) or not thumbnail.startswith('https://assets.ch3plus.com/'):
        thumbnail = None
    info.update(id=identifier, title=title, extractor='ch3plus', extractor_key='CH3Plus',
                duration=playback.get('duration') or info.get('duration'), webpage_url=page, original_url=page,
                description=official.get('air_date') or playback.get('air_date') or '',
                thumbnail=thumbnail, thumbnails=[{'url': thumbnail}] if thumbnail else [])
    return download_video(page, settings=settings, tools=tools, simulate=simulate, info=info,
                          private_source=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description='按字幕工作台格式归档 CH3+ 视频')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--list-my-safe-zone', action='store_true', help='列出官方八集花絮')
    source.add_argument('--my-safe-zone', action='store_true', help='登录后依次归档 My Safe Zone 花絮 EP.1–8')
    source.add_argument('--url', type=page_identifier, nargs='+', help='一个或多个 CH3+ 视频页')
    source.add_argument('--playback-stdin', action='store_true', help='从标准输入逐行读取已授权的播放记录')
    source.add_argument('--set-login', action='store_true', help='在 Windows 凭据管理器保存 CH3+ 登录信息')
    parser.add_argument('--output', type=Path, help='归档根目录，默认下载文件夹下的 CH3Plus')
    parser.add_argument('--browser', choices=('chrome', 'msedge'), default='chrome', help='登录用的本机浏览器')
    parser.add_argument('--simulate', action='store_true', help='仅读取格式与预览目录')
    args = parser.parse_args(argv)
    if args.set_login:
        if os.name != 'nt' or not sys.stdin.isatty():
            parser.error('请在 Windows 终端中交互运行 --set-login。')
        username = getpass('CH3+ 账号：').strip()
        password = getpass('CH3+ 密码：')
        try:
            save_login(username, password)
        except (OSError, ValueError):
            print('[CH3+] 保存登录信息失败，请检查账号、密码与 Windows 凭据管理器。', file=sys.stderr)
            return 1
        print('[CH3+] 已保存登录信息。')
        return 0
    if args.list_my_safe_zone:
        for identifier in MY_SAFE_ZONE:
            data = programme_metadata(identifier)
            print(f'{data["title"]}\t{data["air_date"]}\t{ORIGIN}/v/{identifier}')
        return 0
    identifiers = list(MY_SAFE_ZONE) if args.my_safe_zone else list(dict.fromkeys(args.url or []))
    if not identifiers and not args.playback_stdin:
        identifiers = interactive_identifiers()
        if not identifiers:
            return 0
    tools = check_dependencies()
    if tools is None:
        return 1
    output = args.output or Path(os.environ.get('CH3_DOWNLOAD_DIR') or downloads_directory() / 'CH3Plus')
    settings = replace(DownloadSettings.from_environment(), output=output.expanduser().absolute(),
                       languages=os.environ.get('SUB_LANGS', 'all'), concurrent_fragments=6)
    rows = (line for line in sys.stdin if line.strip()) if args.playback_stdin else authorized_rows(identifiers, args.browser)
    failures, total = 0, 0
    try:
        for total, item in enumerate(rows, 1):
            try:
                if isinstance(item, str):
                    item = json.loads(item)
                status = archive_playback(item, settings, tools, simulate=args.simulate) if isinstance(item, dict) else 1
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f'[CH3+] 第 {total} 条未完成（{type(error).__name__}）。', file=sys.stderr, flush=True)
                status = 1
            failures += bool(status)
    except RuntimeError as error:
        print(f'[CH3+] {error}', file=sys.stderr)
        return 1
    except EOFError:
        print('[CH3+] 登录步骤已取消。', file=sys.stderr)
        return 1
    if not total:
        parser.error('标准输入没有已授权的播放记录')
    print(f'[CH3+] 已处理 {total - failures}/{total} 条。', flush=True)
    return int(bool(failures))


if __name__ == '__main__':
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace')
    try:
        raise SystemExit(main())
    except EOFError:
        raise SystemExit(0)
    except KeyboardInterrupt:
        raise SystemExit(130)
