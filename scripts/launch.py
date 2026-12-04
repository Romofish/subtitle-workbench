#!/usr/bin/env python3
"""Run the local API and separate translation worker until Ctrl+C."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.platform_runtime import ProcessTree, backend_revision


def main() -> int:
    parser = argparse.ArgumentParser(description="启动本地字幕工作台")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--port", type=int, help="本地端口，默认 8765，Windows 拒绝绑定时尝试 18765")
    args = parser.parse_args()
    automatic_port = args.port is None
    if automatic_port:
        args.port = 8765
    if not 1024 <= args.port <= 65535:
        parser.error("端口必须在 1024–65535 之间")
    load_dotenv(ROOT / ".env", override=False)
    if os.name == "nt":
        from windows_environment import configure_tools
        configure_tools()
    os.environ.setdefault("SUBTITLE_DATA_DIR", str(ROOT / ".workbench-data"))
    os.environ["PYTHONUNBUFFERED"] = "1"
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONPATH"] = str(ROOT / "backend")
    data_dir = Path(os.environ["SUBTITLE_DATA_DIR"]).expanduser().resolve()
    os.environ["SUBTITLE_DATA_DIR"] = str(data_dir)
    logs_dir = data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    instance = hashlib.sha256(os.fsencode(str(data_dir))).hexdigest()
    revision = backend_revision()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in ([8765, 18765] if automatic_port and os.name == "nt" else [args.port]):
        try:
            with socket.socket() as check:
                check.bind(("127.0.0.1", port))
            args.port = port
            break
        except OSError as error:
            address = f"http://127.0.0.1:{port}"
            try:
                with opener.open(address + "/api/health", timeout=1) as response:
                    health = json.load(response)
                if health.get("service") == "subtitle-workbench" and health.get("instance") == instance:
                    if health.get("backend_revision") != revision:
                        print(f"工作台后端需要重启：{address}。请关闭原启动窗口，再重新启动工作台。",
                              file=sys.stderr, flush=True)
                        return 1
                    print(f"工作台已在运行：{address}", flush=True)
                    if not args.no_open:
                        webbrowser.open(address)
                    return 0
            except (OSError, ValueError):
                pass
            if automatic_port and port == 8765 and getattr(error, "winerror", None) == 10013:
                continue
            print(f"本机无法绑定端口 {port}：{error}。可用 --port 指定另一端口。", file=sys.stderr)
            return 1
    os.environ["SUBTITLE_PORT"] = str(args.port)

    stopped = False

    def request_stop(_signum=None, _frame=None):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, request_stop)
    url = f"http://127.0.0.1:{args.port}"
    with (logs_dir / "api.log").open("a", buffering=1, encoding="utf-8") as api_log, (logs_dir / "worker.log").open("a", buffering=1, encoding="utf-8") as worker_log:
        processes = None
        try:
            processes = ProcessTree()
            api = processes.start_module(
                "uvicorn", ["app.main:app", "--host", "127.0.0.1", "--port", str(args.port)],
                cwd=ROOT / "backend", stdout=api_log, stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 30
            while not stopped and time.monotonic() < deadline:
                if api.poll() is not None:
                    raise RuntimeError(f"API 启动失败，详见 {logs_dir / 'api.log'}")
                try:
                    with opener.open(url + "/api/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.2)
            else:
                if stopped:
                    return 0
                raise RuntimeError(f"API 启动超时，详见 {logs_dir / 'api.log'}")
            worker = processes.start_module(
                "app.worker", cwd=ROOT / "backend",
                stdout=worker_log, stderr=subprocess.STDOUT,
            )
            print(f"字幕工作台已启动：{url}\n项目数据：{data_dir}\n运行日志：{logs_dir}\n保持此窗口打开；按 Ctrl+C 安全关闭 API 与翻译 worker。", flush=True)
            if not args.no_open:
                if not webbrowser.open(url):
                    print(f"浏览器未自动打开，请手动访问 {url}", flush=True)
            while not stopped:
                for name, process in (("API", api), ("worker", worker)):
                    if process.poll() is not None:
                        raise RuntimeError(f"{name} 意外退出，详见 {logs_dir}")
                time.sleep(0.5)
        except (OSError, RuntimeError) as error:
            print(str(error), file=sys.stderr)
            return 1
        finally:
            if processes is not None:
                processes.shutdown()
            print("工作台已关闭。已提交的编辑保留在本地数据目录。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
