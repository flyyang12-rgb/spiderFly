"""Append verified releases to the original project and clean temporary maintenance files."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path
import shutil
import stat

from .. import database as db
from . import linked_t3
from .linked_t3 import Manual

log = logging.getLogger(__name__)


def _is_reparse(path: Path) -> bool:
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _ordinary(path):
    info = path.lstat()
    if (path.resolve() != path or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
        raise Manual('项目收尾路径含链接，请核对')
    return info


def _remove_tree_safe(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if _is_reparse(path):
        return
    if path.is_file():
        path.unlink(missing_ok=True)
        return
    if path.is_dir():
        for child in list(path.iterdir()):
            _remove_tree_safe(child)
        try:
            path.rmdir()
        except OSError:
            pass


def cleanup_backup(case_id: str) -> None:
    try:
        backup_dir = db.DATA_DIR / 't3-sources' / case_id
        if backup_dir.exists() and not _is_reparse(backup_dir) and backup_dir.resolve() == backup_dir:
            shutil.rmtree(backup_dir, ignore_errors=True)
    except OSError:
        pass


def _cleanup_work(project: Path, case_id: str, work_before) -> None:
    work = project / 'work'
    if not work.exists() or _is_reparse(work):
        return
    try:
        if work.resolve() != work or not work.is_dir():
            return
    except OSError:
        return
    scratch = work / ('.spiderfly-' + case_id)
    if scratch.exists():
        _remove_tree_safe(scratch)
    if isinstance(work_before, list):
        keep = set(work_before)
        for child in list(work.iterdir()):
            if child.name not in keep:
                _remove_tree_safe(child)


def cleanup_local(case_id: str, binding: dict) -> None:
    cleanup_backup(case_id)
    try:
        project = Path(binding['task']['path'])
    except (KeyError, TypeError, ValueError):
        return
    _cleanup_work(project, case_id, binding.get('work_before'))


def _append(path, marker, record):
    if path.exists() or path.is_symlink():
        info = _ordinary(path)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Manual('变更记录不是独立文件')
    with path.open('a+b') as stream:
        stream.seek(0)
        previous = stream.read().decode('utf-8-sig')
        if marker in previous:
            return
        newline = '\r\n' if '\r\n' in previous else '\n'
        prefix = '# 变更记录\n\n'
        if previous:
            trailing = previous.replace('\r\n', '\n')[-2:]
            prefix = '' if trailing == '\n\n' else '\n' if trailing.endswith('\n') else '\n\n'
        stream.write((prefix + record + marker + '\n').replace('\n', newline).encode('utf-8'))


def complete(case, trial, result, release):
    binding = json.loads(case['binding'])
    key = case['id']
    direct = linked_t3.controller_source(binding.get('t3_environment'))
    directory = linked_t3.folder(binding, key)
    project = directory.parents[1]
    changes = json.loads(trial['changes'])
    files = '、'.join(f'`{name}`' for name in changes['files']) or '原版补跑，无源码变更'
    if changes.get('entry') == 'updated':
        files += '，已同步 `AGENTS.md`'
    when = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
    if day := case['batch']:
        result = f"业务日期 {day}，{result.removeprefix(day + ' ')}"
    record = (f"## {when}（北京时间） · {release}\n\n"
              f"- 任务 #{case['task_id']}，原运行 {case['job']}，原机验证 {trial['kind']}:{trial['run']}。\n"
              f"- {result}。\n- {files}。\n- 执行包摘要 `{trial['digest']}`\n\n")
    try:
        docs = project / 'docs'
        docs.mkdir(exist_ok=True)
        _ordinary(docs)
        _append(docs / 'CHANGELOG.md', f'<!-- spiderfly:{key} -->', record)
    except Exception as exc:
        if not direct:
            raise
        log.warning('跳过维护变更记录写入 #%s (%s)', case['task_id'], type(exc).__name__)
    if direct:
        cleanup_backup(key)
        _cleanup_work(project, key, binding.get('work_before'))
        return
    for name, digest in binding.get('instructions', {}).items():
        if name not in ('active.md', 'route.json'):
            continue
        path = directory.parent / name
        if path.exists() and _ordinary(path).st_size < 1024 * 1024 and sha256(path.read_bytes()).hexdigest() == digest:
            path.unlink()
