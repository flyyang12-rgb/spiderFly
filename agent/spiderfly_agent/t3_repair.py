"""Poll controller for remote T3 maintenance jobs and run them via local T3 CLI."""
from __future__ import annotations

from hashlib import sha256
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


def _extract_assistant_text(snapshot: dict, run: str) -> str:
    messages = snapshot.get('messages') or []
    parts = [
        str(m.get('text') or '').strip()
        for m in messages
        if isinstance(m, dict) and m.get('role') == 'assistant' and m.get('runId') == run and str(m.get('text') or '').strip()
    ]
    if not parts:
        return ''
    return parts[-1][-6000:]


class T3RepairWorker:
    def __init__(self, api: Api, ready=lambda: True):
        self.ready = ready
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
        return self.api.request('POST', f'/api/agent/t3-repairs/{case_id}/report', payload)

    def _handle_dispatch(self, item: dict) -> None:
        key = item['case_id']
        request = item.get('request', key)
        sent = False
        try:
            if not self.ready():
                raise ValueError()
            folder = ensure_department_project(item['department'])
            args = ['thread', 'start', '--json', '--provider', item['provider'],
                    '--model', item['model'], '--title', item['title'], str(folder), '-']
            if self.stop_event.is_set() or not self.ready():
                self._report(key, dict(event='busy', request=request))
                return
            sent = True
            try:
                res = run_t3(args, item['prompt'], cwd=folder, timeout=45)
            except (OSError, RuntimeError):
                # Missing CLI or a failed process creation never submitted the turn.
                sent = False
                raise
            reply = json.loads(res.stdout)
            thread_id = reply.get('threadId') or item.get('thread_id') or ''
            run_id = reply.get('runId') or ''
            if (res.returncode or not _ID.fullmatch(thread_id) or not _ID.fullmatch(run_id)
                    or reply.get('delivery') in ('queued', 'answered')
                    or (item.get('thread_id') and item['thread_id'] != thread_id)
                    or run_id == item.get('run_id')):
                raise ValueError()
            link = ''
            try:
                link = str(_read_thread(thread_id, messages=0)['thread'].get('link') or '')
            except Exception:
                pass
            self._report(key, dict(event='started', request=request, thread_id=thread_id,
                                   run_id=run_id, thread_link=link, status='running'))
        except Exception:
            # An unconfirmed start must be reconciled by the original prompt, never resent.
            if not sent:
                self._abort(item)

    def _abort(self, item):
        key = item['case_id']
        self._report(key, dict(event='error', request=item.get('request', key), error='未确认 Python 排查对话'))

    def _handle_track(self, item: dict) -> None:
        key = item['case_id']
        thread_id = item.get('thread_id') or ''
        request = item.get('request', key)
        try:
            if not thread_id:
                found = _find_existing_thread(ensure_department_project(item['department']), item['title'])
                if not found or not found.get('threadId'):
                    return
                thread_id = found['threadId']
            snapshot = _read_thread(thread_id, messages=100)
            meta = snapshot['thread']
            run = item.get('run_id')
            if item.get('await_start'):
                matches = [m['runId'] for m in snapshot.get('messages', []) if m.get('role') == 'user'
                           and sha256(m['text'].encode()).hexdigest() == item['prompt_hash']]
                if len(matches) != 1 or matches[0] == run:
                    return
                run = matches[0]
                self._report(key, dict(event='started', request=request, thread_id=thread_id, run_id=run,
                                       thread_link=meta.get('link') or '', status='running'))
            status = str(meta.get('status') or '')
            event = dict(request=request, thread_id=thread_id, run_id=run,
                         thread_link=meta.get('link') or '', status=status)
            if meta.get('pendingRequestCount') or meta.get('waitingForInput') or status == 'waiting':
                if request not in self._waiting_reported:
                    self._report(key, dict(event, event='waiting'))
                    self._waiting_reported.add(request)
                return
            if meta.get('activeRunId') or meta.get('pendingBackgroundTasks') or status not in _TERMINAL:
                return
            self._waiting_reported.discard(request)
            if (meta.get('threadId') != thread_id or meta.get('latestRunId') != run
                    or (item.get('provider') and meta.get('providerInstanceId') != item['provider'])
                    or (item.get('model') and meta.get('model') != item['model'])
                    or meta.get('movedTo') or meta.get('title', item['title']) != item['title']):
                self._abort(item)
                return
            text = _extract_assistant_text(snapshot, run)
            result = dict(event, event='finished', assistant_text=text)
            self._report(key, result)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError,
                ApiError, requests.RequestException):
            # No new start is issued after transport failure. Keep tracking the same turn.
            return

    def tick(self) -> None:
        response = self.api.request('POST', '/api/agent/t3-repairs/poll', {'ready': bool(self.ready())})
        dispatch = response.get('dispatch')
        if isinstance(dispatch, dict) and dispatch.get('kind') == 'python' and dispatch.get('case_id'):
            self._handle_dispatch(dispatch)
        for item in response.get('track') or []:
            if self.stop_event.is_set():
                break
            if isinstance(item, dict) and item.get('kind') == 'python' and item.get('case_id'):
                self._handle_track(item)

    def _loop(self) -> None:
        failed = False
        while not self.stop_event.is_set():
            try:
                self.tick()
                if failed:
                    print('远程 T3 维护通道已恢复。', flush=True)
                failed = False
            except (OSError, ValueError, KeyError, TypeError, ApiError, requests.RequestException):
                if not failed:
                    print('远程 T3 维护通道暂时无法连接，稍后自动重试。', flush=True)
                failed = True
            self.stop_event.wait(3)
