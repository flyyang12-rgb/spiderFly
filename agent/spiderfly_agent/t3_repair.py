"""Poll controller for remote T3 maintenance jobs and run them via local T3 CLI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

import requests

from .api import Api, ApiError

_ID = re.compile(r'[\w][\w:%.+-]{0,511}')
_DESKTOP_COMMAND = re.compile(
    r'^[ \t]*"([^"\r\n]+\.exe)"[ \t]+"([^"\r\n]+[\\/]bin\.mjs)"[ \t]+%\*[ \t]*$',
    re.I | re.M,
)
_TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted', 'rolled_back'}


def find_cli() -> Path | None:
    for candidate in (os.getenv('T3CODE_CLI_PATH'), Path.home() / '.t3/bin/t3.cmd', shutil.which('t3')):
        if candidate and Path(candidate).is_absolute() and Path(candidate).is_file():
            return Path(candidate)
    return None


def _entry_exists(entry: Path) -> bool:
    if entry.is_file():
        return True
    for archive in entry.parents:
        if archive.suffix.lower() != '.asar' or not archive.is_file():
            continue
        try:
            with archive.open('rb') as stream:
                size = int.from_bytes(stream.read(16)[12:16], 'little')
                if not 0 < size <= 16 * 1024 * 1024:
                    return False
                node = json.loads(stream.read(size))
            for name in entry.relative_to(archive).parts:
                node = node['files'][name]
            return 'offset' in node and 'size' in node
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return False


def _desktop_command(cli: Path) -> list[str] | None:
    try:
        match = _DESKTOP_COMMAND.search(cli.read_text(encoding='utf-8-sig'))
        if match:
            exe, entry = map(Path, match.groups())
            if exe.is_absolute() and entry.is_absolute() and exe.is_file() and _entry_exists(entry):
                return [str(exe), str(entry)]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def run_t3(args: list[str], stdin_text: str = '', *, cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    cli = find_cli()
    if not cli:
        raise RuntimeError('本机未找到 T3 命令行工具（~/.t3/bin/t3.cmd）')
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {'SYSTEMROOT', 'TEMP', 'TMP', 'PATH', 'HOME', 'USERPROFILE',
                         'APPDATA', 'LOCALAPPDATA', 'T3CODE_HOME'}
    }
    command = [str(cli)]
    if cli.suffix.lower() in {'.cmd', '.bat'}:
        desktop = _desktop_command(cli)
        if desktop:
            command = desktop
            env.update(
                ELECTRON_RUN_AS_NODE='1',
                T3CODE_DESKTOP_CLI_LAUNCHER='1',
                T3CODE_CLI_PATH=str(cli),
            )
            env.setdefault('T3CODE_HOME', str(Path.home() / '.t3'))
    return subprocess.run(
        [*command, *args],
        cwd=str(cwd) if cwd else None,
        shell=False,
        input=stdin_text,
        text=True,
        encoding='utf-8',
        errors='replace',
        env=env,
        capture_output=True,
        timeout=timeout,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )


def ensure_department_project(department: str) -> Path:
    safe_name = re.sub(r'[\\/:*?"<>|\r\n]+', '_', (department or '').strip()) or 'RemoteWorkspace'
    folder = Path.home() / '.t3' / 'projects' / safe_name
    folder.mkdir(parents=True, exist_ok=True)
    probe = run_t3(['thread', 'list', '--project', str(folder), '--json'], cwd=folder)
    if probe.returncode != 0:
        added = run_t3(['project', 'add', '--title', safe_name, str(folder)], cwd=folder)
        if added.returncode != 0:
            raise RuntimeError((added.stderr or added.stdout or '无法在 T3 中登记部门工作台').strip()[:200])
    return folder


def _find_existing_thread(folder: Path, title: str) -> dict | None:
    res = run_t3(['thread', 'list', '--project', str(folder), '--json'], cwd=folder)
    if res.returncode != 0:
        return None
    try:
        rows = json.loads(res.stdout)
    except ValueError:
        return None
    matches = [r for r in rows if isinstance(r, dict) and r.get('title') == title]
    return matches[0] if len(matches) == 1 else None


def _read_thread(thread_id: str, *, messages: int = 20) -> dict:
    res = run_t3(['thread', 'show', '--messages', str(messages), '--json', thread_id])
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or 'T3 查询对话失败').strip()[:200])
    return json.loads(res.stdout)


def _extract_assistant_text(snapshot: dict) -> str:
    messages = snapshot.get('messages') or []
    parts = [
        str(m.get('text') or '').strip()
        for m in messages
        if isinstance(m, dict) and m.get('role') == 'assistant' and str(m.get('text') or '').strip()
    ]
    if not parts:
        return ''
    return parts[-1][-6000:]


class T3RepairWorker:
    def __init__(self, api: Api):
        self.api = Api(api.server, api.key, api.host_id)
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._waiting_reported: set[str] = set()

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='t3-repair-worker', daemon=True)
            self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=15)
            self.thread = None
        self.api.session.close()

    def _report(self, case_id: str, payload: dict) -> None:
        self.api.request('POST', f'/api/agent/t3-repairs/{case_id}/report', payload)

    def _handle_dispatch(self, item: dict) -> None:
        case_id = item['case_id']
        try:
            folder = ensure_department_project(item['department'])
            existing = _find_existing_thread(folder, item['title'])
            if existing and _ID.fullmatch(str(existing.get('threadId') or '')):
                thread_id = existing['threadId']
                run_id = existing.get('latestRunId') or ''
            else:
                args = [
                    'thread', 'start', '--json',
                    '--provider', item['provider'],
                    '--model', item['model'],
                    '--title', item['title'],
                    str(folder), '-',
                ]
                res = run_t3(args, item['prompt'], cwd=folder, timeout=45)
                if res.returncode != 0:
                    raise RuntimeError((res.stderr or res.stdout or 'T3 启动对话失败').strip()[:200])
                reply = json.loads(res.stdout)
                thread_id = reply.get('threadId') or ''
                run_id = reply.get('runId') or ''
                if not _ID.fullmatch(thread_id):
                    raise RuntimeError('T3 未返回有效对话编号')
            link = ''
            try:
                meta = _read_thread(thread_id, messages=0).get('thread') or {}
                link = str(meta.get('link') or '')
            except Exception:
                pass
            self._report(case_id, {
                'event': 'started',
                'thread_id': thread_id,
                'run_id': run_id,
                'thread_link': link,
                'status': 'running',
            })
        except Exception as exc:
            try:
                self._report(case_id, {'event': 'error', 'error': str(exc)[:300]})
            except Exception:
                pass

    def _handle_track(self, item: dict) -> None:
        case_id = item['case_id']
        thread_id = item.get('thread_id') or ''
        try:
            if not thread_id:
                folder = ensure_department_project(item['department'])
                found = _find_existing_thread(folder, item['title'])
                if not found:
                    return
                thread_id = found.get('threadId') or ''
                if not thread_id:
                    return
            snapshot = _read_thread(thread_id, messages=20)
            meta = snapshot.get('thread') or {}
            status = str(meta.get('status') or '')
            link = str(meta.get('link') or '')
            run_id = str(meta.get('latestRunId') or item.get('run_id') or '')
            if meta.get('pendingRequestCount') or meta.get('waitingForInput') or status == 'waiting':
                if case_id not in self._waiting_reported:
                    self._waiting_reported.add(case_id)
                    self._report(case_id, {
                        'event': 'waiting',
                        'thread_id': thread_id,
                        'run_id': run_id,
                        'thread_link': link,
                        'status': status or 'waiting',
                    })
                return
            if meta.get('activeRunId') or meta.get('pendingBackgroundTasks') or status in {'queued', 'preparing', 'starting', 'running'}:
                if not item.get('thread_id'):
                    self._report(case_id, {
                        'event': 'started',
                        'thread_id': thread_id,
                        'run_id': run_id,
                        'thread_link': link,
                        'status': status,
                    })
                return
            if status in _TERMINAL:
                self._waiting_reported.discard(case_id)
                self._report(case_id, {
                    'event': 'finished',
                    'status': status,
                    'thread_id': thread_id,
                    'run_id': run_id,
                    'thread_link': link,
                    'assistant_text': _extract_assistant_text(snapshot),
                })
        except Exception:
            pass

    def tick(self) -> None:
        response = self.api.request('POST', '/api/agent/t3-repairs/poll', {'cli_available': find_cli() is not None})
        dispatch = response.get('dispatch')
        if isinstance(dispatch, dict) and dispatch.get('case_id'):
            self._handle_dispatch(dispatch)
        for item in response.get('track') or []:
            if self.stop_event.is_set():
                break
            if isinstance(item, dict) and item.get('case_id'):
                self._handle_track(item)

    def _loop(self) -> None:
        failed = False
        while not self.stop_event.is_set():
            try:
                self.tick()
                if failed:
                    print('远程 T3 维护通道已恢复。', flush=True)
                failed = False
            except (OSError, ValueError, ApiError, requests.RequestException):
                if not failed:
                    print('远程 T3 维护通道暂时无法连接，稍后自动重试。', flush=True)
                failed = True
            self.stop_event.wait(3)
