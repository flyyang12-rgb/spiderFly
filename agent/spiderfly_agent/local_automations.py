"""Read this Windows user's schedules on an independent, read-only connection."""
import importlib
import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import threading
import time

import requests

from .api import Api, ApiError


def reader_modules():
    package = __package__
    if importlib.util.find_spec(package + '.local_automation_sources') is None:
        # Source checkout and installation share the same portable reader files.
        directory = Path(__file__).resolve().parents[2] / 'backend' / 'app' / 'services'
        if not (directory / 'local_automation_sources.py').is_file():
            raise OSError('本机任务读取文件不完整，请重新升级 Agent')
        package = '_spiderfly_local_readers'
        if package not in sys.modules:
            spec = importlib.util.spec_from_loader(package, loader=None, is_package=True)
            module = importlib.util.module_from_spec(spec)
            module.__path__ = [str(directory)]
            sys.modules[package] = module
    return (importlib.import_module(package + '.local_automation_sources'),
            importlib.import_module(package + '.local_automation_evidence'))


def collect(cache=None):
    cache = {} if cache is None else cache
    deadline = time.monotonic() + 25
    present = set()
    sources, evidence = reader_modules()
    payload = sources.overview(force_refresh=True)
    payload['format'] = 1
    for task in payload['tasks']:
        run = task.get('latest_run')
        if not run or run['state']['kind'] in ('pending', 'running', 'stopped'):
            continue
        identity = hashlib.sha256(json.dumps([task['source_id'], task['id'], task.get('_account_scope'),
                                             task.get('_source_scope'), run], sort_keys=True).encode()).hexdigest()
        present.add(identity)
        previous = cache.get(identity)
        if previous and previous[0] > time.monotonic():
            task.update(previous[1])
            continue
        if time.monotonic() + 8 > deadline:
            task['_remote_evidence_error'] = '正在读取这台电脑的运行结果，请稍后刷新'
            continue
        try:
            requirement, output = evidence.read_evidence(task)
            if max(len(requirement), len(output)) > 120000:
                raise ValueError('本次结果超过读取上限，请在原软件查看')
            task['_remote_evidence'] = {'requirement': requirement, 'output': output}
        except (OSError, ValueError):
            task['_remote_evidence_error'] = '本次完整结果暂时无法读取，请在原软件核对'
        cache[identity] = (time.monotonic() + 60, {key: value for key, value in task.items()
                                                if key in ('_remote_evidence', '_remote_evidence_error')})
    for identity in list(cache):
        if identity not in present:
            del cache[identity]
    if len(payload['tasks']) > 1000 or len(json.dumps(payload, ensure_ascii=False).encode('utf-8')) > 2 * 1024 * 1024:
        payload['tasks'] = []
        for source in payload['sources']:
            source.update(status='unavailable', count=None, message='本机任务资料超过读取上限，请在原软件查看')
    return payload


class Reporter:
    def __init__(self, api):
        self.api = Api(api.server, api.key, api.host_id)
        self.stop_event = threading.Event()
        self.thread = None
        self.evidence_cache = {}

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, name='local-task-reader', daemon=True)
            self.thread.start()

    def _loop(self):
        failed = False
        while not self.stop_event.is_set():
            try:
                payload = collect(self.evidence_cache)
                if not self.stop_event.is_set():
                    self.api.request('POST', '/api/agent/local-automations', payload)
                if failed:
                    print('本机定时任务读取已恢复。', flush=True)
                failed = False
            except (ImportError, OSError, ValueError, ApiError, requests.RequestException):
                if not failed:
                    print('本机定时任务暂时无法同步，稍后自动重试。', flush=True)
                failed = True
            self.stop_event.wait(30)

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=25)
        self.api.session.close()
