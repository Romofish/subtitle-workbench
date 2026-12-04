"""Remove one project's data while preserving its original archive."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil

from fastapi import HTTPException

from .store import Conflict, _read, connect, data_dir, uid


PROJECT_TABLES = (
    'studio_codex_chunks', 'studio_comparisons', 'studio_draft_choices',
    'studio_draft_gemini_jobs', 'studio_generated_packages', 'studio_gemini_api_jobs',
    'studio_gloss_jobs', 'studio_glosses', 'studio_layout_chunks', 'studio_special_packs',
    'studio_draft_supplements', 'studio_turn_drafts',
)
SAFE_ID = re.compile(r'[a-zA-Z0-9_-]{1,100}', re.ASCII)


def managed_directory(root: Path, category: str, identifier: str) -> Path:
    if not SAFE_ID.fullmatch(identifier):
        raise Conflict('处理目录的编号无效。')
    path = root / category / identifier
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise Conflict('处理目录的位置发生变化，请检查后再重试。')
    return path


def register_package(pid: str, folder: Path) -> None:
    """Track generated handoff packages saved alongside a download archive."""
    if folder.is_relative_to(data_dir() / 'projects' / pid) or folder.resolve() != folder:
        return
    digest = hashlib.sha256((folder / 'manifest.json').read_bytes()).hexdigest()
    with closing(connect()) as conn, conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS studio_generated_packages (
            pid TEXT NOT NULL, path TEXT NOT NULL, manifest_sha TEXT NOT NULL, PRIMARY KEY(pid,path))''')
        conn.execute('INSERT OR REPLACE INTO studio_generated_packages VALUES (?,?,?)', (pid, str(folder), digest))


def clean_package(folder: Path, digest: str, cache: Path) -> bool:
    from . import studio_gemini

    if (folder.parent.name not in (studio_gemini.PACKAGE_DIRECTORY, 'Gemini特别审查')
            or folder.parent.parent.name != '工作稿' or folder.parent.parent.parent.name != '中文字幕制作'
            or not re.fullmatch(r'[0-9a-f]{24}|R-[0-9a-f]{32}', folder.name)
            or not folder.is_dir() or folder.resolve() != folder or folder.is_junction()):
        return False
    try:
        manifest_path = folder / 'manifest.json'
        if manifest_path.resolve() != manifest_path or manifest_path.is_symlink():
            return False
        manifest_bytes = manifest_path.read_bytes()
        if hashlib.sha256(manifest_bytes).hexdigest() != digest:
            return False
        manifest = json.loads(manifest_bytes)
        entries = {p.relative_to(folder).as_posix(): p for p in folder.rglob('*')}
        if any(p.is_symlink() or p.is_junction() for p in entries.values()):
            return False
        hashes = manifest.get('hashes', manifest.get('files'))
        if hashes is None:
            return studio_gemini.verified_files(folder, folder.name, cache, require_clean_folder=True) is not None
        if not isinstance(hashes, dict):
            return False
        expected = {'manifest.json', *hashes}
        expected |= {p.as_posix() for name in hashes for p in Path(name).parents if p != Path('.')}
        if entries.keys() != expected:
            return False
        for name, digest in hashes.items():
            path = entries[name]
            if not path.is_file() or path.resolve() != path:
                return False
            with path.open('rb') as handle:
                if hashlib.file_digest(handle, 'sha256').hexdigest() != digest:
                    return False
        return True
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return False


def archived_packages(conn, tables, pid, project, project_dir):
    from .studio_gemini import PACKAGE_DIRECTORY, package_root

    packages = {}
    if 'studio_generated_packages' in tables:
        rows = conn.execute('''SELECT path, manifest_sha FROM studio_generated_packages AS p
            WHERE pid=? AND NOT EXISTS (SELECT 1 FROM studio_generated_packages
            WHERE path=p.path AND pid<>?)''', (pid, pid))
        packages.update((Path(path), digest) for path, digest in rows)
    if 'studio_special_packs' in tables:
        rows = conn.execute('SELECT pack_id, manifest_sha FROM studio_special_packs WHERE pid=?', (pid,)).fetchall()
        if rows:
            root = package_root(pid, project).parent / 'Gemini特别审查'
            packages.update((root / name, digest) for name, digest in rows
                            if re.fullmatch(r'R-[0-9a-f]{32}', name))
    handoffs = project_dir / '中文字幕制作' / '工作稿' / PACKAGE_DIRECTORY
    if handoffs.is_dir() and handoffs.resolve() == handoffs:
        for folder in handoffs.iterdir():
            manifest = folder / 'manifest.json'
            if re.fullmatch(r'[0-9a-f]{24}', folder.name) and manifest.is_file() and manifest.resolve() == manifest:
                packages[folder] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    return [folder for folder, digest in packages.items()
            if clean_package(folder, digest, project_dir / 'gemini-audio-cache')]


def remove_path(path: Path) -> None:
    try:
        if path.is_junction():
            path.rmdir()
        elif path.is_symlink() or path.is_file():
            path.unlink()
        else:
            shutil.rmtree(path)
    except FileNotFoundError:
        if path.exists():
            raise


def removal_journal(root: Path, pid: str) -> Path:
    directory = root / 'project-removals'
    if directory.resolve() != directory:
        raise Conflict('清理记录的位置发生变化，请检查后再重试。')
    return directory / f'{pid}.json'


def finish_removal(journal: Path, deleted: bool) -> None:
    if journal.is_symlink():
        raise OSError('Invalid project removal journal')
    if not journal.is_file():
        return
    entries = json.loads(journal.read_text(encoding='utf-8'))
    for original, staged in reversed(entries):
        original, staged = Path(original), Path(staged)
        if (not original.is_absolute() or staged.parent != original.parent or staged.parent.resolve() != staged.parent
                or not re.fullmatch(r'\.workbench-removing-[0-9a-f-]{36}', staged.name)):
            raise OSError('Invalid project removal path')
        if deleted:
            remove_path(staged)
        elif staged.exists() or staged.is_symlink() or staged.is_junction():
            if original.exists() or original.is_symlink() or original.is_junction():
                raise FileExistsError('A file already occupies the original project path')
            staged.rename(original)
    journal.unlink()


def recover_removals():
    root = data_dir()
    journal_dir = root / 'project-removals'
    if not journal_dir.is_dir() or journal_dir.resolve() != journal_dir:
        return
    with closing(connect()) as conn:
        for journal in journal_dir.glob('*.json'):
            if not SAFE_ID.fullmatch(journal.stem) or journal.is_symlink():
                continue
            deleted = not conn.execute('SELECT 1 FROM projects WHERE project_id=?', (journal.stem,)).fetchone()
            try:
                finish_removal(journal, deleted)
            except (OSError, ValueError):
                print(f'未能完成项目清理恢复：{journal.stem}', flush=True)


def remove_project_permanently(pid: str) -> bool:
    from . import studio_gemini_api

    root = data_dir()
    project_dir = managed_directory(root, 'projects', pid)
    journal = removal_journal(root, pid)
    found_project = False
    try:
        with closing(connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            project = _read(conn, pid)
            found_project = True
            finish_removal(journal, deleted=False)
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            preview = ((project.get('media') or {}).get('preview') or {}).get('status')
            if (preview in ('queued', 'running') or any(j['status'] == 'running' for j in project.get('jobs', ()))
                    or ('studio_gloss_jobs' in tables and conn.execute(
                        "SELECT 1 FROM studio_gloss_jobs WHERE pid=? AND status='running'", (pid,)).fetchone())
                    or ('studio_gemini_api_jobs' in tables and conn.execute('''SELECT 1 FROM studio_gemini_api_jobs
                        WHERE pid=? AND json_extract(data,'$.session')=?
                        AND json_extract(data,'$.status') IN ('queued','running')''', (pid, studio_gemini_api.session)).fetchone())):
                raise Conflict('项目还有任务正在运行，请在任务结束后重试。')

            directories = [project_dir]
            if 'asr_tasks' in tables:
                tasks = conn.execute("""SELECT task_id, status FROM asr_tasks WHERE json_extract(document,'$.project_id')=?
                    OR json_extract(document,'$.input_project_id')=?""", (pid, pid)).fetchall()
                if any(status in ('queued', 'running') for _, status in tasks):
                    raise Conflict('本片仍有听写任务，请先取消或等任务结束。')
                for task_id, _ in tasks:
                    directories.extend(managed_directory(root, category, task_id)
                                       for category in ('transcriptions', 'asr-diagnostics'))
            originals = {Path(path).resolve() for (path,) in conn.execute('''SELECT json_extract(document,'$.media.path')
                FROM projects WHERE project_id<>? OR json_extract(document,'$.media.source')='folder_import' ''', (pid,)) if path}
            if 'studio_sources' in tables:
                originals.update(Path(path).resolve() for (path,) in conn.execute(
                    "SELECT json_extract(document,'$._path') FROM studio_sources") if path)
            if any(original.is_relative_to(path) for original in originals for path in directories):
                raise Conflict('项目处理目录内仍有关联的原片。请先把该原片另存并重新关联。')

            packages = archived_packages(conn, tables, pid, project, project_dir)
            packages = [path for path in packages if not any(original.is_relative_to(path) for original in originals)]
            production = project_dir / '中文字幕制作'
            if production.exists() or production.is_symlink() or production.is_junction():
                directories = [entry for entry in project_dir.iterdir() if entry != production] + directories[1:]

            entries = [(path, path.with_name('.workbench-removing-' + uid())) for path in [*packages, *directories]
                       if path.exists() or path.is_symlink() or path.is_junction()]
            if entries:
                journal.parent.mkdir(exist_ok=True)
                temporary = journal.with_suffix('.tmp')
                temporary.write_text(json.dumps([(str(path), str(staged)) for path, staged in entries]), encoding='utf-8')
                temporary.replace(journal)
                for path, staged in entries:
                    try:
                        path.rename(staged)
                    except FileNotFoundError:
                        if path.exists():
                            raise

            for table in PROJECT_TABLES:
                if table in tables:
                    conn.execute(f'DELETE FROM {table} WHERE pid=?', (pid,))
            if 'asr_tasks' in tables:
                conn.execute("""DELETE FROM asr_tasks WHERE json_extract(document,'$.project_id')=?
                    OR json_extract(document,'$.input_project_id')=?""", (pid, pid))
            conn.execute('DELETE FROM removed_projects WHERE project_id=?', (pid,))
            conn.execute('DELETE FROM projects WHERE project_id=?', (pid,))
    except Exception as error:
        try:
            if found_project:
                finish_removal(journal, deleted=False)
        except (OSError, ValueError) as restore_error:
            raise Conflict('有文件无法恢复到原位。请关闭占用文件后重试。') from restore_error
        if isinstance(error, OSError):
            raise Conflict('清理文件时遇到占用或访问问题。请关闭占用文件后重试。') from error
        raise
    try:
        finish_removal(journal, deleted=True)
    except OSError:
        return False
    return True
