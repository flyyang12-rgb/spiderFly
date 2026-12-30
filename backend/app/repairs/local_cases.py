"""Ownership of Python failures. All writes below share the caller's short transaction."""
from __future__ import annotations

import hashlib
import json
import os
import re
from uuid import uuid4

from .. import config, database as db, project_packages
from ..services import local_t3


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS local_t3_grants(
        task_id INTEGER PRIMARY KEY, generation TEXT UNIQUE NOT NULL, binding TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS local_t3_runs(
        kind TEXT NOT NULL, run INTEGER NOT NULL, task_id INTEGER NOT NULL,
        generation TEXT NOT NULL, binding TEXT NOT NULL, version INTEGER NOT NULL,
        case_id TEXT UNIQUE REFERENCES repair_cases, fingerprint TEXT,
        finished TEXT, evidence TEXT, thread_pending INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(kind,run))""")
    conn.execute("CREATE INDEX IF NOT EXISTS local_t3_task ON local_t3_runs(task_id, fingerprint)")
    if 'thread_pending' not in {r[1] for r in conn.execute('PRAGMA table_info(local_t3_runs)')}:
        conn.execute("ALTER TABLE local_t3_runs ADD COLUMN thread_pending INTEGER NOT NULL DEFAULT 0")


def path_in(description):
    paths = re.findall(r'(?m)^[^\S\n]*项目目录(?:[^\S\n]*[:：][^\S\n]*|[^\S\n]+)([^\r\n]+)', description)
    return paths[0].strip() if len(paths) == 1 else ''


def controller_workspace():
    # A standalone controller sits beside Workspace. Keep the original nested layout too.
    root = config.PROJECT_ROOT
    return next((p for p in root.parents if p.name.casefold() == 'workspace'), root.parent / 'Workspace')


def project(raw):
    path = local_t3.project_directory(raw)
    root = local_t3.resolve_workspace_root(path)
    guide = path / 'AGENTS.md'
    if (root == path or root.parent.name.casefold() != 'workspace' or
            path.resolve(strict=True) != path or not guide.is_file() or guide.resolve() != guide):
        raise ValueError('请核对部门、项目实际目录和 AGENTS.md')
    return path, root


def identity(task):
    return dict(app=task['app_id'], owner=task['owner_id'] or task['created_by'], path=path_in(task['description']),
                host=task['target_host_id'], name=task['name'])


def capture(conn, kind, run, task_id):
    """Only *new* executions inherit an approval. No filesystem or external calls."""
    if not db.table_exists(conn, 'local_t3_grants'):
        return
    conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version)
        SELECT ?,?,t.id,g.generation,g.binding,t.version FROM local_t3_grants g
        JOIN tasks t ON t.id=g.task_id WHERE g.task_id=?""", (kind, run, task_id))


def busy(conn, task_id, execution=None):
    return db.table_exists(conn, 'local_t3_runs') and bool(conn.execute("""
        SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
        WHERE r.kind!='cloud' AND r.task_id=? AND (? IS NULL OR (r.kind='local' AND r.run=?))
        AND c.state IN ('queued','analyzing','uncertain','verifying') LIMIT 1""",
        (task_id, execution, execution)).fetchone())


def _original(conn, kind, run):
    if kind == 'remote':
        return conn.execute("""SELECT task_id,status,started_at,finished_at AS ended,host_id,exit_code,
            project_digest AS package,code_version_id AS code,stop_requested AS stopped,error
            FROM remote_runs WHERE id=?""", (run,)).fetchone()
    row = conn.execute("""SELECT task_id,status,started_at,ended_at AS ended,NULL AS host_id,
        result_code IN ('FORCE_STOPPED','READONLY_INPUT_ERROR') AS stopped,
        error_message AS error,maintenance_snapshot,exit_code,business_outcome,retryable,
        result_source,result_code,result_message,manual_code,manual_action_url
        FROM executions WHERE id=?""", (run,)).fetchone()
    if row:
        package = project_packages.for_execution(conn, run)
        code = None if package else json.loads(row['maintenance_snapshot'] or '{}').get('code_version_id')
        return dict(row, package=package and package['digest'], code=code)


def digest(conn, row):
    if row['package']:
        return row['package']
    version = conn.execute("SELECT digest FROM task_code_versions WHERE task_id=? AND id=?",
                           (row['task_id'], row['code'])).fetchone()
    return version and version[0]


def check(conn, frozen):
    """Recheck at admission and immediately before sending. Never follow a rebind."""
    kind, run = frozen['kind'], frozen['run']
    if kind == 'cloud':
        from . import cloud_maintenance
        return cloud_maintenance.check(conn, frozen)
    task = conn.execute("""SELECT t.* FROM tasks t JOIN local_t3_grants g ON g.task_id=t.id
        WHERE t.id=? AND g.generation=? AND t.enabled=1 AND t.archived=0""",
        (frozen['task_id'], frozen['generation'])).fetchone()
    if not task:
        return '已暂停或授权已变更'
    binding = json.loads(frozen['binding'])
    if task['version'] != frozen['version'] or identity(task) != binding['task']:
        return '任务或项目绑定已变化，请人工核对'
    row = _original(conn, kind, run)
    if (not row or row['task_id'] != task['id'] or row['host_id'] != task['target_host_id']
            or not row['started_at'] or not row['ended'] or row['stopped']
            or row['status'] not in ('failed', 'timeout', 'timed_out')):
        return '未确认本次业务最终失败'
    if kind == 'local':
        from ..native_process import cleanup_confirmed
        if conn.execute('SELECT 1 FROM execution_settlements WHERE execution_id=?', (run,)).fetchone() and not cleanup_confirmed(conn, run):
            return '执行资源收尾待确认'
        if row['retryable'] and row['business_outcome'] != 'manual_required':
            return '执行中断或等待重试'
    elif conn.execute('SELECT 1 FROM remote_maintenance_jobs WHERE rerun_remote_run_id=?', (run,)).fetchone():
        return '维护重跑不重复排错'
    if db.table_exists(conn, 'maintenance_jobs') and conn.execute("""SELECT 1 FROM maintenance_jobs
            WHERE task_id=? AND (status IN ('pending','generating','ready','testing')
            OR (status='activated' AND rerun_execution_id IS NOT NULL AND ended_at IS NULL))""",
            (task['id'],)).fetchone():
        return '原维护尚未结束'
    if db.table_exists(conn, 'remote_maintenance_jobs') and conn.execute("""SELECT 1 FROM remote_maintenance_jobs
            WHERE task_id=? AND status IN ('pending','generating','candidate')""", (task['id'],)).fetchone():
        return '原远程维护或审批尚未结束'
    if row['status'] == 'failed' and row['exit_code'] is None:
        return '业务进程退出状态未确认'
    if conn.execute("""SELECT 1 FROM issue_resolutions WHERE scope='shared'
            AND source='task' AND run_key=?""", (f'{kind}:{run}',)).fetchone():
        return '原故障已处理'
    table = 'remote_runs' if kind == 'remote' else 'executions'
    if conn.execute(f"SELECT 1 FROM {table} WHERE task_id=? AND id>? LIMIT 1", (task['id'], run)).fetchone():
        return '已有更新的运行，请核对原批次'
    if row['package']:
        current = project_packages.for_task(conn, task['id'])
        if not current or current['digest'] != row['package']:
            return '项目包已变化'
    else:
        policy = conn.execute('SELECT * FROM maintenance_policies WHERE task_id=?', (task['id'],)).fetchone()
        if not policy or policy['mode'] == 'off' or policy['active_version_id'] != row['code']:
            return '维护策略或脚本版本已变化'
    return ''


def project_asset(path):
    # Keep existing keys stable when a Python task and a cloud watch share the same source.
    canonical = os.path.normcase(os.path.normpath(path))
    return 'python-' + hashlib.sha256(canonical.encode()).hexdigest()


def project_busy(conn, asset):
    return conn.execute("""SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
        WHERE c.asset=? AND (r.thread_pending=1 OR c.state IN ('analyzing','review','uncertain','verifying','queued'))""",
        (asset,)).fetchone()


def offer(conn, kind, run):
    """True means this run belongs to T3, including a manual stop. Never fall through to old AI."""
    if not db.table_exists(conn, 'local_t3_runs'):
        return False
    frozen = conn.execute("SELECT * FROM local_t3_runs WHERE kind=? AND run=?", (kind, run)).fetchone()
    if not frozen:
        return False
    if frozen['case_id']:
        return True
    row = _original(conn, kind, run)
    if not row or row['status'] not in ('failed', 'timeout', 'timed_out'):
        return False
    binding = json.loads(frozen['binding'])
    task = binding['task']
    baseline = digest(conn, row)
    reason = check(conn, frozen)
    if not baseline:
        reason = '无法确认原版本'
    asset = project_asset(task['path'])
    signature = hashlib.sha256(f"{asset}\0{baseline}\0{row['error'][-2000:]}".encode()).hexdigest()
    if not reason and conn.execute("""SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
            WHERE r.fingerprint=? AND julianday(c.created)>julianday(?)-1
              AND (c.state NOT IN ('human','banned') OR c.thread_id IS NOT NULL)""",
            (signature, db.utc_now())).fetchone():
        reason = '同版本相同故障已登记，请核对原单'
    if not reason and project_busy(conn, asset):
        reason = '该项目已有维护记录，请核对原单'
    key = uuid4().hex
    # A schedule date is not a business day. Only the business verifier can supply the latter.
    machine = f"host:{binding['remote_host_id']}" if binding.get('remote_host_id') else 'controller'
    conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,
        machine,owner,state,note,created) VALUES (?,?,?,?,'',?,'execution',?,?,?,?,?)""",
        (key, asset, binding['department'], f'{kind}:{run}', baseline or '', machine, task['owner'],
         'human' if reason else 'queued', reason, row['ended'] or db.utc_now()))
    conn.execute("UPDATE local_t3_runs SET case_id=?,fingerprint=? WHERE kind=? AND run=?",
                 (key, signature, kind, run))
    return True


def status(conn, kind, run):
    if not db.table_exists(conn, 'local_t3_runs'):
        return None
    row = conn.execute("""SELECT c.state,c.note,c.id,c.thread_id,r.thread_pending,
        json_extract(r.binding,'$.title') AS title FROM local_t3_runs r
        LEFT JOIN repair_cases c ON r.case_id=c.id WHERE r.kind=? AND r.run=?""", (kind, run)).fetchone()
    if not row:
        return None
    labels = {'queued': '等待排错', 'analyzing': 'T3 排错中', 'review': '待核验',
              'uncertain': '需核对原对话', 'human': '需人工处理', 'succeeded': '维护成功',
              'failed': '失败', 'stale': '已停止', 'banned': '账号封禁，任务已停用'}
    state = row['state']
    show_title = (state in ('analyzing','uncertain','review','succeeded')
                  or (state == 'failed' and (row['thread_id'] or row['thread_pending'])))
    status = dict(label=labels.get(state, '待核对维护状态'),
                note=row['note'] if state in ('human','uncertain','banned','review','failed','stale') else '',
                title=(row['title'] or '自动修复 ' + row['id']) if show_title else '')
    if kind == 'cloud':
        status['has_thread'] = bool(row['thread_id'])
        status['busy'] = bool(row['thread_pending'] or state in ('queued','analyzing','uncertain','review'))
    return status
