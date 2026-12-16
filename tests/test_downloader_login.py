"""Offline regression coverage for the YouTube login recovery path."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import downloader


YOUTUBE_URL = 'https://www.youtube.com/watch?v=FyL6BBpmguY'
OTHER_URL = 'https://www.youtube.com.example.test/watch?v=FyL6BBpmguY'
LOGIN_ERROR = "ERROR: [youtube] FyL6BBpmguY: Sign in to confirm you’re not a bot."


class DownloaderLoginTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='downloader-login-')))
        self.output = root / 'downloads'
        self.preference = root / 'prefs' / 'youtube-login.json'
        self.cookie_file = root / 'selected cookies.txt'
        self.cookie_file.write_bytes(
            b'# Netscape HTTP Cookie File\n'
            b'.youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tsynthetic-fixture\n'
        )
        self.settings = downloader.DownloadSettings(output=self.output)
        self.tools = downloader.DownloadTools(['yt-dlp'], ['ffprobe'], [])
        stack.enter_context(patch.dict(os.environ, {}))
        stack.enter_context(patch.object(downloader, 'youtube_login_path', return_value=self.preference))
        stack.enter_context(patch.object(downloader.DownloadSettings, 'from_environment', return_value=self.settings))
        stack.enter_context(patch.object(downloader, 'check_dependencies', return_value=self.tools))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))

    def test_browser_recovery_retries_same_link_with_subtitles_and_remembers_browser(self):
        self.settings.proxy = 'http://proxy.example.test:8080'
        with patch.object(downloader, 'download_video', side_effect=[downloader.YOUTUBE_LOGIN_FAILED, 0]) as download:
            with patch('builtins.input', side_effect=[YOUTUBE_URL, 'b', '', 'q']) as read:
                self.assertEqual(downloader.main(['--video-format', '616']), 0)

        initial, recovered = download.call_args_list
        self.assertEqual(initial.args, (YOUTUBE_URL,))
        self.assertEqual(recovered.args, (YOUTUBE_URL,))
        self.assertIsNone(initial.kwargs.get('login'))
        login = downloader.YouTubeLogin('--cookies-from-browser', 'chrome')
        self.assertEqual(recovered.kwargs['login'], login)
        self.assertIn(recovered.kwargs.get('with_subs'), (None, 'yes'))
        self.assertEqual(recovered.kwargs['settings'].subtitles, 'yes')
        self.assertEqual(recovered.kwargs['settings'].proxy, 'http://proxy.example.test:8080')
        self.assertEqual(recovered.kwargs['settings'].video_format, '616')
        prompts = [prompt.args[0] for prompt in read.call_args_list]
        self.assertTrue(any('回车' in prompt and 'chrome' in prompt.lower() for prompt in prompts))
        self.assertFalse(any('仅重试视频' in prompt for prompt in prompts))

        with patch.object(downloader, 'download_video', return_value=0) as download:
            self.assertEqual(downloader.main(['--simulate', YOUTUBE_URL]), 0)
            self.assertEqual(download.call_args.kwargs['login'], login)

            self.assertEqual(downloader.main(['--simulate', '--cookies-from-browser', 'firefox:other', YOUTUBE_URL]), 0)
            self.assertEqual(download.call_args.kwargs['login'], downloader.YouTubeLogin('--cookies-from-browser', 'firefox:other'))

            self.assertEqual(downloader.main(['--simulate', '--cookies', str(self.cookie_file), YOUTUBE_URL]), 0)
            self.assertEqual(download.call_args.kwargs['login'], downloader.YouTubeLogin('--cookies', str(self.cookie_file)))

            self.assertEqual(downloader.main(['--clear-login']), 0)
            self.assertFalse(self.preference.exists())
            self.assertEqual(downloader.main(['--simulate', YOUTUBE_URL]), 0)
            self.assertIsNone(download.call_args.kwargs.get('login'))

    def test_failed_login_retry_does_not_store_or_repeat_credentials(self):
        with patch.object(downloader, 'download_video', return_value=downloader.YOUTUBE_LOGIN_FAILED) as download:
            with patch('builtins.input', side_effect=[YOUTUBE_URL, 'c', str(self.cookie_file), 'q']) as read:
                self.assertEqual(downloader.main([]), 0)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(download.call_args.args, (YOUTUBE_URL,))
        self.assertEqual(download.call_args.kwargs['login'], downloader.YouTubeLogin('--cookies', str(self.cookie_file)))
        self.assertFalse(self.preference.exists())
        self.assertFalse(any('仅重试视频' in prompt.args[0] for prompt in read.call_args_list))

    def test_ordinary_failure_keeps_video_only_retry(self):
        with patch.object(downloader, 'download_video', side_effect=[1, 0]) as download:
            with patch('builtins.input', side_effect=[YOUTUBE_URL, 'r', 'q']):
                self.assertEqual(downloader.main([]), 0)
        first, retry = download.call_args_list
        self.assertEqual(first.args[0], YOUTUBE_URL)
        self.assertEqual(retry.args[0], YOUTUBE_URL)
        self.assertEqual(retry.kwargs['with_subs'], 'no')

    def test_detects_youtube_login_challenge_and_leaves_other_errors_unchanged(self):
        for url, error, expected in (
            (YOUTUBE_URL, LOGIN_ERROR, downloader.YOUTUBE_LOGIN_FAILED),
            (YOUTUBE_URL, 'ERROR: Could not copy Chrome cookie database.', downloader.YOUTUBE_LOGIN_FAILED),
            (YOUTUBE_URL, 'ERROR: Failed to decrypt with DPAPI.', downloader.YOUTUBE_LOGIN_FAILED),
            (YOUTUBE_URL, 'ERROR: [youtube] HTTP Error 403: Forbidden', 1),
            (OTHER_URL, LOGIN_ERROR, 1),
        ):
            with self.subTest(url=url, error=error):
                failed = subprocess.CompletedProcess(['yt-dlp'], 1, '', error)
                with patch.object(downloader.subprocess, 'run', return_value=failed):
                    self.assertEqual(downloader.download_video(url, simulate=True), expected)
                self.assertFalse(self.output.exists())

    def test_authentication_options_are_scoped_and_cookie_source_is_preserved(self):
        login = downloader.YouTubeLogin('--cookies', str(self.cookie_file))
        original = self.cookie_file.read_bytes()
        cookie_copies = []
        info = {'id': 'FyL6BBpmguY', 'title': 'Fixture', 'extractor_key': 'Youtube'}

        def simulate_yt_dlp(command, **_):
            if command[-1] == YOUTUBE_URL:
                copied = Path(command[command.index('--cookies') + 1])
                cookie_copies.append(copied)
                self.assertNotEqual(copied, self.cookie_file)
                self.assertEqual(copied.read_bytes(), original)
                copied.write_bytes(b'Simulate yt-dlp updating the copy')
            else:
                self.assertNotIn('--cookies', command)
                self.assertNotIn('--cookies-from-browser', command)
            return subprocess.CompletedProcess(command, 0, json.dumps(info), '')

        with patch.object(downloader.subprocess, 'run', side_effect=simulate_yt_dlp):
            self.assertEqual(downloader.download_video(YOUTUBE_URL, simulate=True, login=login), 0)
            self.assertEqual(downloader.download_video(OTHER_URL, simulate=True, login=login), 0)
            browser = downloader.YouTubeLogin('--cookies-from-browser', 'firefox')
            self.assertEqual(downloader.download_video(OTHER_URL, simulate=True, login=browser), 0)
        self.assertEqual(self.cookie_file.read_bytes(), original)
        self.assertEqual(len(cookie_copies), 1)
        self.assertFalse(cookie_copies[0].exists())
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
