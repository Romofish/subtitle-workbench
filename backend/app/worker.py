"""Single local worker. Run with PYTHONPATH=backend python -m app.worker."""
import argparse
import signal
import time

from fastapi import HTTPException

from .store import data_dir, list_projects, read_project, mutate_project, now
from .ai import run_batch, configuration
from . import asr, studio, studio_drafts
from .platform_runtime import WorkerAlreadyRunning, worker_lock

stopping = False


def stop(*_):
    global stopping
    stopping = True


def project_jobs():
    rows = list_projects(include_removed=True)
    if isinstance(rows, dict):
        rows = rows['projects']
    for row in rows:
        pid = row['project_id']
        try:
            yield pid, read_project(pid).get('jobs', [])
        except HTTPException as error:
            if error.status_code != 404:
                raise


def recover():
    for pid, jobs in project_jobs():
        if not any(j['status'] == 'running' for j in jobs):
            continue
        def update(p):
            for job in p.get('jobs', []):
                if job['status'] == 'running':
                    # Ambiguous external request may have been billed. Require explicit retry.
                    job.update(status='failed', error='worker 中断：已提交批次保留；当前未提交批次需手动重试，可能再次计费', updated_at=now())
        mutate_project(pid, 'worker', 'recover_interrupted_translation', update, undoable=False)


def main():
    global stopping
    stopping = False
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    lock_path = data_dir() / 'worker.lock'
    try:
        with worker_lock(lock_path):
            run(args.once)
    except WorkerAlreadyRunning:
        print('已有字幕 worker 运行。', flush=True)
        return 1
    return 0


def run(once=False):
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, stop)
    recover()
    asr.recover()
    studio.recover_downloads()
    studio_drafts.recover()
    print('字幕 worker 已启动；本地转写无需 AI 密钥，翻译任务按配置执行。', flush=True)
    while not stopping:
        worked = studio.run_download()
        if not stopping:
            worked = asr.run_one(lambda: stopping) or worked
        if not stopping:
            worked = studio_drafts.run_one(lambda: stopping) or worked
        if configuration()['ready']:
            for pid, jobs in project_jobs():
                for job in jobs:
                    if stopping:
                        break
                    if job['status'] == 'queued':
                        try:
                            run_batch(pid, job['job_id'])
                            worked = True
                        except HTTPException as error:
                            if error.status_code != 404:
                                raise
        if once:
            break
        if not worked:
            time.sleep(1)


if __name__ == '__main__':
    raise SystemExit(main())
