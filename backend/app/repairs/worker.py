"""Standalone, externally isolated T3 candidate worker. Never start this inside the controller."""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import Field
import requests

from ..instance_lock import acquire_instance_lock
from . import codex
from .candidate import Draft, snapshot, build_diff
from .policy import Strict, Identifier, Provider, Digest


class Settings(Strict):
    controller: str
    asset: Identifier
    workspace: Identifier
    provider: Provider
    model: Identifier
    cli: str
    t3_home: str
    root: str
    state_dir: str
    context: list[str] = Field(min_length=1, max_length=80)
    editable: list[str] = Field(min_length=1, max_length=40)


class Ticket(Strict):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')
    baseline: Digest
    batch: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    category: Literal['missing_rows','mismatch','login','execution']
    expected: int | None
    actual: int | None


def exchange(controller, asset, token):
    url = urlsplit(controller)
    if (not url.hostname or url.username or url.password or url.query or url.fragment or
            url.path not in ('','/') or len(token) < 32 or
            (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1','::1')))):
        raise ValueError('需要 HTTPS 主控或回环测试地址及独立身份')
    base = controller.rstrip('/') + '/api/repair-exchange/' + asset + '/'

    def post(action, data):
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(base + action, headers={'Authorization': 'Bearer ' + token},
                                    json=data, timeout=(5, 20), allow_redirects=False)
            if response.status_code != 200:
                raise RuntimeError('主控拒绝请求')
            return response.json()
    return post


def save(path, data):
    temp = path.with_suffix('.tmp')
    with temp.open('wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temp, path)


class Worker:
    def __init__(self, settings, transport, post):
        self.cfg, self.transport, self.post = settings, transport, post
        self.root, self.store = Path(settings.root), Path(settings.state_dir)
        if not self.store.is_absolute() or self.store.resolve().is_relative_to(self.root.resolve()):
            raise ValueError('回执目录必须在项目外')
        self.store.mkdir(exist_ok=True, parents=True)
        self.journal = self.store / (settings.asset + '.json')
        self.identity = sha256(settings.model_dump_json().encode()).hexdigest()

    def record(self, data):
        save(self.journal, json.dumps(data, ensure_ascii=False).encode())

    def threads(self, project):
        response = self.transport(['thread','list','--project',project,'--json'], '')
        if response.returncode:
            raise RuntimeError('隔离工作台当前不可用')
        rows = json.loads(response.stdout)
        if not isinstance(rows, list) or any(not isinstance(row,dict) or row.get('projectId') != self.cfg.workspace
                                             for row in rows):
            raise RuntimeError('项目目录与工作台登记不一致')
        return rows

    def preflight(self):
        # An empty path listing contains no project id. Confirm the registered id separately.
        if not self.threads(str(self.root)) and self.threads(self.cfg.workspace):
            raise RuntimeError('项目目录与工作台登记不一致')

    def start(self, ticket):
        cfg = self.cfg
        schema = self.store / (ticket.id + '.schema.json')
        save(schema, json.dumps(Draft.model_json_schema()).encode())
        args = codex.command(workspace=cfg.workspace, provider=cfg.provider, model=cfg.model,
                             request_id=ticket.id, schema=str(schema))
        payload = dict(**ticket.model_dump(), context=cfg.context, editable=cfg.editable)
        prompt = ('在当前隔离副本先读 AGENTS.md 和 context 中的约束，核实源码与业务日期。'
                  '只返回结构化修改建议，不直接写文件、不执行任务、不联网、不操作桌面、不发消息、不发布。'
                  '仅能建议修改 editable 中的文件，before 必须是原文件唯一匹配的原文，after 是替换文本。'
                  '原因和修改用简短中文，不含路径、账号、金额和原始日志。request_id 对应 id，保留 baseline。'
                  '需登录、材料不足或无法确定修改范围时 action 选 human 并返回空 edits。以下为核验数据。\n'
                  + json.dumps(payload, ensure_ascii=False))
        result = self.transport(args, prompt)
        reply = json.loads(result.stdout)
        # Persist the structured response only. Never retain CLI logs or free-form replies.
        return dict(thread=reply['threadId'], run=reply['runId'], status=reply['status'],
                    output=reply.get('output') if result.returncode == 0 else None)

    def reconcile(self, ticket, reply):
        cfg = self.cfg
        if not reply:
            matches = [row for row in self.threads(cfg.workspace)
                       if row.get('title') == '自动修复 ' + ticket.id]
            if len(matches) != 1:
                raise codex.Unconfirmed()
            reply = dict(thread=matches[0]['threadId'], run=matches[0]['latestRunId'])
        if not reply.get('run'):
            raise codex.Unconfirmed()
        meta = codex.inspect_thread(self.transport, thread=reply['thread'], run=reply['run'],
                                    workspace=cfg.workspace, provider=cfg.provider, model=cfg.model, case=ticket.id)
        result = dict(thread=meta['threadId'], run=meta['latestRunId'])
        if meta['status'] != 'completed':
            return dict(**result, state='failed')
        if reply.get('status') != 'completed' or not reply.get('output'):
            return dict(**result, state='human')
        try:
            draft = Draft.model_validate(reply['output'])
            baseline, files = snapshot(self.root, cfg.context, cfg.editable)
            if (draft.request_id != ticket.id or draft.baseline != ticket.baseline
                    or baseline != ticket.baseline):
                raise ValueError('请求或基线已变化')
            if draft.action == 'human':
                return dict(**result, state='human', reason=draft.cause)
            patch = build_diff(files, cfg.editable, draft)
            save(self.store / (ticket.id + '.patch'), patch)
            return dict(**result, state='review', reason=draft.cause, change=draft.change,
                        digest=sha256(patch).hexdigest())
        except (ValueError, SyntaxError, OSError, RecursionError):
            return dict(**result, state='human', reason='候选未通过范围、版本或语法检查')

    def step(self):
        cfg = self.cfg
        recovering = self.journal.exists()
        if recovering:
            job = json.loads(self.journal.read_bytes())
            if job['identity'] != self.identity:
                raise RuntimeError('在途任务的工作台或绑定已变更')
        else:
            if not self.post('available', {})['available']:
                return 'idle'
            baseline, _ = snapshot(self.root, cfg.context, cfg.editable)
            job = dict(identity=self.identity, attempt=uuid4().hex, baseline=baseline)
        if 'ticket' not in job:
            self.preflight()
            self.record(job)
            request = dict(attempt=job['attempt'], workspace=cfg.workspace, provider=cfg.provider,
                           model=cfg.model, baseline=job['baseline'])
            grant = self.post('claim', request)['ticket']
            if not grant:
                if recovering:
                    # A grant may have been lost before a stop or a business recovery.
                    self.post('decline', dict(attempt=job['attempt']))
                self.journal.unlink()
                return 'idle'
            ticket = Ticket.model_validate(grant)
            if ticket.baseline != job['baseline'] or snapshot(self.root, cfg.context, cfg.editable)[0] != ticket.baseline:
                self.post('decline', dict(attempt=job['attempt']))
                self.journal.unlink()
                return 'stale'
            # Any interruption from here on must only reconcile. Never repeat thread start.
            job['ticket'] = grant
            self.record(job)
            try:
                job['reply'] = self.start(ticket)
                self.record(job)
            except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
                pass
        ticket = Ticket.model_validate(job['ticket'])
        if 'receipt' not in job:
            try:
                result = self.reconcile(ticket, job.get('reply'))
            except (codex.Unconfirmed, OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
                if not job.get('uncertain'):
                    self.post('finish', dict(case=ticket.id, attempt=job['attempt'], state='uncertain'))
                    job['uncertain'] = True
                    self.record(job)
                return 'uncertain'
            job['receipt'] = dict(case=ticket.id, attempt=job['attempt'], **result)
            self.record(job)
        outcome = self.post('finish', job['receipt'])
        if outcome['state'] not in ('human','failed','review','stale'):
            raise RuntimeError('终态未确认')
        self.journal.unlink()
        return outcome['state']


def main():
    parser = argparse.ArgumentParser(description='隔离环境 Codex 候选工作进程')
    parser.add_argument('config', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--baseline', action='store_true')
    mode.add_argument('--preflight', action='store_true', help='只核对副本、T3 项目与主控连接，不领取任务')
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--watch', action='store_true')
    args = parser.parse_args()
    cfg = Settings.model_validate_json(args.config.read_text(encoding='utf-8-sig'))
    root, home = Path(cfg.root), Path(cfg.t3_home)
    if args.baseline:
        print(snapshot(root, cfg.context, cfg.editable)[0])
        return
    if (not home.is_absolute() or not home.is_dir() or home.resolve() == (Path.home()/'.t3').resolve()
            or home.resolve().is_relative_to(root.resolve()) or args.config.resolve().is_relative_to(root.resolve())
            or (root / '.env').exists()):
        raise ValueError('需配置独立 T3 数据目录和脱敏工作台')
    transport = codex.worker_transport(Path(cfg.cli), root, base_dir=home)
    client = exchange(cfg.controller, cfg.asset, os.environ.pop('SF_REPAIR_WORKER_KEY', ''))
    with closing(acquire_instance_lock(key='SpiderFly.T3.' + cfg.workspace)):
        worker = Worker(cfg, transport, client)
        if args.preflight:
            snapshot(root, cfg.context, cfg.editable)
            worker.preflight()
            client('available', {})
            print('副本、工作台查询和主控连接检查通过，未领取任务。')
            return
        while True:
            try:
                status = worker.step()
                if status != 'idle' or args.once:
                    print(status, flush=True)
            except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError):
                print('无法确认工作进程状态，保留在途记录。', file=sys.stderr, flush=True)
                if args.once:
                    raise SystemExit(1)
            if args.once:
                break
            time.sleep(30)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        sys.exit('请检查隔离工作台、服务身份和项目登记。')
