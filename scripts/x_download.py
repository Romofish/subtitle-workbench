#!/usr/bin/env python3
"""Download videos from X posts without re-encoding."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from downloader import downloads_directory


POST_URL = re.compile(
    r"https?://(?:(?:www|mobile)\.)?(?:x\.com|twitter\.com)"
    r"(?P<path>/(?:i/web|[a-z0-9_]+)/status/[0-9]+(?:/video/[1-9][0-9]*)?)"
    r"/?(?:[?#].*)?",
    re.IGNORECASE,
)
FORMAT = "bv*+ba/bv*"
FORMAT_SORT = "res,br,fps"
FILENAME = "%(display_id,id)s_%(id)s_%(format_id)s.%(ext)s"


def main():
    parser = argparse.ArgumentParser(description="下载 X（Twitter）帖子的最高可用画质视频。")
    parser.add_argument("url", nargs="?", help="X 或 Twitter 帖子链接。省略时提示粘贴。")
    parser.add_argument("-o", "--output", type=Path, help="保存目录，默认使用系统下载目录下的 X 文件夹。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="检查本机下载工具和保存目录。")
    mode.add_argument("--simulate", action="store_true", help="预览选中的分辨率和格式，不下载视频。")
    args = parser.parse_args()

    url = args.url
    if not args.check:
        if url is None:
            try:
                url = input("请粘贴 X 视频帖子链接，按 Enter 下载：")
            except EOFError:
                parser.error("请提供一个 X 或 Twitter 帖子链接。")
        match = POST_URL.fullmatch(url.strip())
        if not match:
            parser.error("请提供 x.com 或 twitter.com 的帖子链接（含 /status/ 和帖子编号）。")
        url = "https://x.com" + match["path"]

    if os.name == "nt":
        from windows_environment import configure_tools

        configure_tools()
    ytdlp = shutil.which("yt-dlp")
    ffmpeg = shutil.which("ffmpeg")
    if not ytdlp or not ffmpeg:
        missing = ", ".join(name for name, path in (("yt-dlp", ytdlp), ("ffmpeg", ffmpeg)) if not path)
        print(f"缺少下载工具：{missing}。请将工具加入 PATH，或配置 WORKBENCH_TOOLS_DIR。", file=sys.stderr)
        return 1

    configured = os.environ.get("X_DOWNLOAD_DIR")
    output = args.output or (Path(configured) if configured else downloads_directory() / "X")
    output = output.expanduser().absolute()
    if args.check:
        print(f"yt-dlp：{ytdlp}\nFFmpeg：{ffmpeg}\n保存目录：{output}", flush=True)
        return subprocess.call([ytdlp, "--ignore-config", "--version"])

    command = [
        ytdlp, "--ignore-config", "--encoding", "utf-8",
        "--no-playlist",  # Honor /video/N. A bare post URL still selects every clip.
        "--format", FORMAT, "--format-sort-force", "--format-sort", FORMAT_SORT,
        "--ffmpeg-location", str(Path(ffmpeg).parent), "--merge-output-format", "mp4/mkv",
        "--windows-filenames", "--paths", f"home:{output}", "--output", FILENAME,
        "--no-overwrites", "--abort-on-unavailable-fragments",
        "--socket-timeout", "20", "--retries", "3", "--fragment-retries", "3",
        "--no-quiet",
        "--print", "video:选定画质 %(id)s：%(resolution)s | 格式 %(format_id)s",
    ]
    if proxy := os.environ.get("PROXY_URL"):
        command += ["--proxy", proxy]
    if args.simulate:
        command += ["--simulate"]
    else:
        command += ["--no-simulate", "--progress", "--print", "after_move:已保存：%(filepath)s"]
    return subprocess.call([*command, "--", url])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError as error:
        print(f"无法启动下载工具：{error}", file=sys.stderr)
        sys.exit(1)
