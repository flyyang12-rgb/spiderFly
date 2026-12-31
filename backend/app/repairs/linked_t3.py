"""Pin the repair workspace independently of the machine running the Python task."""
from __future__ import annotations

import json
from hashlib import sha256
import os
import re

from .. import project_packages
from . import local_cases

IDENTIFIER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}')
T3_ID = re.compile(r'[\w][\w:%.+-]{0,511}')
LOCAL = 'local'
LEGACY_MODEL = {'provider': 'codex', 'model': 'gpt-6.3-astra'}


class Manual(ValueError):
    """Fixed, displayable reasons only. Never pass through a CLI response or file contents."""


def environment():
    target = os.getenv('SPIDERFLY_T3_ENVIRONMENT_ID', '').strip()
    # Old Agent targets now share the controller's existing department thread.
    return LOCAL if re.fullmatch(r'agent:[1-9][0-9]*', target) else target


def freeze(conn, task_id, binding):
    # Grants authorize a project and execution host. Each new execution owns its own version.
    target = environment()
    if not target:
        return binding
    if target == LOCAL and binding.get('remote_host_id') and binding['workspace'] == binding['department']:
        binding['workspace'] = str(local_cases.controller_workspace() / binding['department'])
    binding.pop('remote_host_id', None)
    binding['t3_environment'] = target
    # Only new local runs inherit the department's T3 default. Old run snapshots
    # and explicitly selected CLI models retain their original model checks.
    if binding.get('model_source') == 'project':
        if target == LOCAL:
            binding.pop('provider', None)
            binding.pop('model', None)
        else:
            binding.update(LEGACY_MODEL)
    package = project_packages.for_task(conn, task_id)
    version = conn.execute("""SELECT v.id,v.digest FROM maintenance_policies p JOIN task_code_versions v
        ON v.task_id=p.task_id AND v.id=p.active_version_id WHERE p.task_id=? AND v.approved=1""",
        (task_id,)).fetchone()
    binding['base_id'] = version and version['id']
    binding['baseline'] = package['digest'] if package else (version and version['digest'])
    return binding


def require_link(call, binding):
    target = binding['t3_environment']
    if target != environment() or not IDENTIFIER.fullmatch(target):
        raise Manual('请核对 T3 关联电脑配置')
    result = call(['environment', 'list', '--json'], '')
    rows = json.loads(result.stdout) if result.returncode == 0 else []
    matches = [r for r in rows if isinstance(r, dict) and r.get('environmentId') == target]
    if len(matches) != 1 or matches[0].get('status') != 'reachable':
        raise Manual('T3 关联电脑离线或连接已过期，请在 T3 中核对')
    if matches[0].get('access') not in ('auto-accept-edits', 'auto', 'full-access'):
        raise Manual('T3 关联电脑需要人工授权，请在 T3 中核对')


def folder(binding, key):
    path, root = local_cases.project(binding['task']['path'])
    if (root.name != binding['department'] or not re.fullmatch('[0-9a-f]{32}', key)
            or root.parent != local_cases.controller_workspace()):
        raise Manual('部门工作台或项目目录已变化')
    dest = (path / 'work' / ('.spiderfly-' + key) if binding.get('t3_environment') == LOCAL
            else path / '.spiderfly-repairs' / key)
    if dest.resolve() != dest:
        raise Manual('维护副本路径异常')
    return dest


def dispatcher():
    path = local_cases.controller_workspace() / '.spiderfly-dispatch'
    guide = path / 'AGENTS.md'
    if path.resolve() != path or guide.resolve() != guide or not guide.is_file():
        raise Manual('请核对 T3 自动维护工作台配置')
    return path


def prompt(binding, case, info):
    """Keep the visible message aligned with frontend/src/lib/localT3.js."""
    summary = ' '.join(str(info.get('异常') or '').split())
    details = '异常：' + summary if summary else '日志：\n' + info['日志摘录'].strip()
    if binding.get('t3_environment') == LOCAL:
        instruction = (
            '按 AGENTS.md 修复异常；改完源码后无需手动输密码发版，由 SpiderFly 自动发版覆盖、在原执行机跑一次回写成功状态与日志，并清理临时目录。'
            '若属临时故障或需人工介入，直接说明即可。'
        )
        if retry := binding.get('manual_resume'):
            instruction = (
                f"用户指定重跑今日失败记录 #{case['run']}。当前已发布 V{retry['sequence']}。"
                "先读项目 AGENTS.md，按原日志核对当前版能否安全补跑，已修复就不再改动。"
                "只在此部门对话操作，不另建项目。不要自行执行任务、操作浏览器、发版或发通知。"
                "SpiderFly 将在原执行机实跑一次，沿用程序的去重和飞书回执。"
                "确认安全时简述依据，末行单独写“可安全重跑”。否则回复“需人工”和原因。"
            )
    else:
        instruction = '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。'
    return instruction + '\n目录：' + binding['task']['path'] + '\n' + details


def instructions(binding, case, message):
    if binding['t3_environment'] == LOCAL:
        binding['instructions'] = {}
        return
    from datetime import datetime
    from .local_guard import LIMIT
    from ..ai_settings import atomic_write

    directory = folder(binding, case['id'])
    project = binding['task']['path']
    expires = (datetime.fromisoformat(case['created']) + LIMIT).isoformat()
    guide = ('# 本次自动维护\n\n'
             f'仅处理 {case["id"]}，截至 {expires}。\n'
             '先读本项目 AGENTS.md 和验收文档。\n'
             '直接在原项目修复下列可打包的 Python 或 JavaScript 文件。保留现有改动，'
             '遵守项目的入库、去重、回查和业务群通知约定。只使用模拟数据做针对性离线测试。'
             f'所有测试临时文件只能写入 work/.spiderfly-{case["id"]}/，不要清空 work 或创建链接。'
             '若修复与尚未发布的改动冲突，或缺少对应源码，请停止并说明。'
             '禁止操作桌面、读取凭据、登录、访问真实业务、降低验收、改依赖或发送通知。'
             '仅当已确认是临时故障、原版无需改动且按原批次重跑不会重复产生业务结果时，'
             '可明确回复“原版可安全重跑”。原因不明、需登录、人工验证、审批或缺少依据时不得这样回复。'
             '返回修改文件相对路径和验证结论，不输出源码、日志或配置。'
             '由平台安排原执行机补数、核验和业务通知，再按需发布、记入项目文档并通知。临时文件保留到用户确认清理。\n\n'
             + '\n'.join('- ' + name for name in binding['workspace_files']))
    scratch = directory.parents[1] / 'work' / ('.spiderfly-' + case['id'])
    if scratch.resolve() != scratch:
        raise Manual('工作目录含链接，请核对')
    scratch.mkdir(parents=True, exist_ok=False)
    binding['instructions'] = {}
    remote = (f"通过 T3 反向委派电脑 A（{os.environ.get('COMPUTERNAME', 'A')}）的{binding['department']}工作台，"
              "先读目录下 .spiderfly-repairs/active.md，按 AGENTS.md 直接修复 A 源码并离线验证。"
              "原机验证、发布和通知由 SpiderFly 接手。\n" + message.split('\n', 1)[1])
    route = dict(environmentId=binding['t3_environment'], department=binding['department'],
                 modelSelection=dict(instanceId=binding['provider'], model=binding['model']),
                 case=case['id'], baseline=case['baseline'], project=project, expires=expires,
                 title=binding['title'], message=remote)
    documents = {'active.md': guide, 'route.json': json.dumps(route, ensure_ascii=False)}
    for name, data in documents.items():
        path = directory.parent / name
        if path.resolve() != path:
            raise Manual('维护任务目录异常')
        atomic_write(path, data.encode('utf-8'))
        binding['instructions'][name] = sha256(data.encode('utf-8')).hexdigest()


def decision(binding, case):
    if binding['t3_environment'] == LOCAL:
        return dict(
            case=case['id'],
            baseline=case['baseline'],
            environmentId=LOCAL,
            department=binding['department'],
            projectId=binding['workspace'],
            threadId=case['thread_id'],
            runId=case['run_id'],
            verified=True,
            files=[],
            action='retry',
        )
    data = folder(binding, case['id']) / 'decision.json'
    if not data.is_file() or data.resolve() != data or data.stat().st_size > 8192:
        raise Manual('未收到修复和离线验证记录，未重跑')
    doc = json.loads(data.read_text(encoding='utf-8-sig'))
    if (not isinstance(doc, dict) or set(doc) - {'action'} != {'case','baseline','environmentId','department',
            'projectId','threadId','runId','files','verified'}
            or doc['verified'] is not True or doc['case'] != case['id'] or doc['baseline'] != case['baseline']
            or doc['environmentId'] != binding['t3_environment'] or doc['department'] != binding['department']
            or not all(isinstance(doc[k], str) and T3_ID.fullmatch(doc[k])
                       for k in ('projectId','threadId','runId'))
            or not isinstance(doc['files'], list) or len(doc['files']) > 20
            or doc.get('action', 'repair') != ('repair' if doc['files'] else 'retry')
            or not all(isinstance(name, str) for name in doc['files'])
            or len(set(doc['files'])) != len(doc['files'])):
        raise Manual('维护对话、修改范围或原版本不匹配')
    return doc
