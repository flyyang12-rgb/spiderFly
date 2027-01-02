"""Ownership of Python failures. All writes below share the caller's short transaction."""
from __future__ import annotations

from datetime import datetime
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
    conn.execute("""CREATE TABLE IF NOT EXISTS t3_trials(
        case_id TEXT PRIMARY KEY REFERENCES repair_cases(id), kind TEXT NOT NULL,
        run INTEGER NOT NULL, version_id INTEGER NOT NULL, digest TEXT NOT NULL,
        changes TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(kind,run))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS t3_notice_reads(
        case_id TEXT NOT NULL REFERENCES repair_cases(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        read_at TEXT NOT NULL, PRIMARY KEY(case_id, user_id))""")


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
    if kind not in ('local', 'remote') or not db.table_exists(conn, 'local_t3_grants'):
        return
    grant = conn.execute("""SELECT g.generation,g.binding,t.version FROM local_t3_grants g
        JOIN tasks t ON t.id=g.task_id WHERE g.task_id=?""", (task_id,)).fetchone()
    if not grant:
        return
    from . import linked_t3
    binding = linked_t3.freeze(conn, task_id, json.loads(grant['binding']))
    conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version)
        VALUES(?,?,?,?,?,?)""", (kind, run, task_id, grant['generation'],
                                  json.dumps(binding, ensure_ascii=False), grant['version']))


def busy(conn, task_id, execution=None):
    return db.table_exists(conn, 'local_t3_runs') and bool(conn.execute("""
        SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
        WHERE r.kind IN ('local','remote') AND r.task_id=? AND (? IS NULL OR (r.kind='local' AND r.run=?))
        AND c.state IN ('queued','analyzing','uncertain','verifying') LIMIT 1""",
        (task_id, execution, execution)).fetchone())


def _original(conn, kind, run):
    if kind == 'remote':
        return conn.execute("""SELECT task_id,status,started_at,finished_at AS ended,host_id,exit_code,
            project_digest AS package,code_version_id AS code,stop_requested AS stopped,error
            FROM remote_runs WHERE id=?""", (run,)).fetchone()
    row = conn.execute("""SELECT task_id,status,started_at,ended_at AS ended,NULL AS host_id,
        result_code IN ('FORCE_STOPPED','READONLY_INPUT_ERROR') AS stopped,
        error_message AS error,maintenance_snapshot,script_path_snapshot,exit_code,business_outcome,retryable,
        result_source,result_code,result_message,manual_code,manual_action_url
        FROM executions WHERE id=?""", (run,)).fetchone()
    if row:
        package = project_packages.for_execution(conn, run)
        snapshot = {} if package else json.loads(row['maintenance_snapshot'] or '{}')
        if not isinstance(snapshot, dict):
            raise ValueError('运行版本快照无效')
        return dict(row, package=package and package['digest'], code=snapshot.get('code_version_id'),
                    project=package, snapshot_task=snapshot.get('task_id'), snapshot_version=snapshot.get('task_version'))


def digest(conn, row):
    if row['package']:
        return row['package']
    version = conn.execute("SELECT digest FROM task_code_versions WHERE task_id=? AND id=?",
                           (row['task_id'], row['code'])).fetchone()
    return version and version[0]


def check(conn, frozen, *, trial=None):
    """Recheck at admission and immediately before sending. Never follow a rebind."""
    kind, run = frozen['kind'], frozen['run']
    if kind not in ('local', 'remote'):
        return '不支持的任务类型'
    task = conn.execute("""SELECT t.* FROM tasks t JOIN local_t3_grants g ON g.task_id=t.id
        WHERE t.id=? AND g.generation=? AND t.enabled=1 AND t.archived=0""",
        (frozen['task_id'], frozen['generation'])).fetchone()
    if not task:
        return '已暂停或授权已变更'
    binding = json.loads(frozen['binding'])
    if binding.get('t3_environment'):
        from . import linked_t3
        if binding['t3_environment'] != linked_t3.environment():
            return 'T3 维护电脑配置已变更，请核对'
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
    after = run
    resume = binding.get('manual_resume') if kind == 'local' else None
    if resume:
        # An operator may acknowledge cancelled attempts, never a newer result or a live run.
        after = resume['latest']
        if (after < run or conn.execute("""SELECT 1 FROM executions e
                LEFT JOIN execution_settlements s ON s.execution_id=e.id
                WHERE e.task_id=? AND e.id>? AND e.id<=? AND
                  (e.status<>'cancelled' OR e.ended_at IS NULL OR s.cleanup_confirmed IS NOT 1) LIMIT 1""",
                (task['id'], run, after)).fetchone()):
            return '后续运行未全部取消并收尾，未重跑'
        if conn.execute("SELECT date(?,'+8 hours')<>?", (db.utc_now(), resume['day'])).fetchone()[0]:
            return '已跨业务日，未重跑'
    if conn.execute(f"SELECT 1 FROM {table} WHERE task_id=? AND id>? AND id<>? LIMIT 1",
                    (task['id'], after, trial or 0)).fetchone():
        return '已有更新的运行，请核对原批次'
    if row['package']:
        current = project_packages.for_task(conn, task['id'])
        expected_digest = binding['baseline'] if resume or binding.get('already_published') else row['package']
        if not current or current['digest'] != expected_digest:
            return '项目包已变化'
    else:
        policy = conn.execute('SELECT * FROM maintenance_policies WHERE task_id=?', (task['id'],)).fetchone()
        expected_code = binding['base_id'] if binding.get('already_published') else row['code']
        if not policy or policy['mode'] == 'off' or policy['active_version_id'] != expected_code:
            return '维护策略或脚本版本已变化'
    return ''


def project_asset(path):
    canonical = os.path.normcase(os.path.normpath(path))
    return 'python-' + hashlib.sha256(canonical.encode()).hexdigest()


def project_busy(conn, asset):
    return conn.execute("""SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
        WHERE c.asset=? AND r.kind IN ('local','remote') AND (r.thread_pending=1 OR c.state IN ('analyzing','review','uncertain','verifying','queued'))""",
        (asset,)).fetchone()


def offer(conn, kind, run):
    """True means this run belongs to T3, including a manual stop. Never fall through to old AI."""
    if kind not in ('local', 'remote') or not db.table_exists(conn, 'local_t3_runs'):
        return False
    if is_trial(conn, kind, run):
        return True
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
    if binding.get('t3_environment'):
        machine = 't3:' + binding['t3_environment']
    conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,
        machine,owner,state,note,created) VALUES (?,?,?,?,'',?,'execution',?,?,?,?,?)""",
        (key, asset, binding['department'], f'{kind}:{run}', baseline or '', machine, task['owner'],
         'human' if reason else 'queued', reason, row['ended'] or db.utc_now()))
    conn.execute("UPDATE local_t3_runs SET case_id=?,fingerprint=? WHERE kind=? AND run=?",
                 (key, signature, kind, run))
    return True


def is_trial(conn, kind, run):
    return db.table_exists(conn, 't3_trials') and conn.execute(
        'SELECT 1 FROM t3_trials WHERE kind=? AND run=?', (kind, run)).fetchone() is not None


def _timings(row):
    """Only completed intervals with observed endpoints, using the original timeout clock."""
    analysis, trial, finished = row['analysis_started_at'], row['trial_started_at'], row['finished']
    stages = [('排队', row['created'], analysis), ('排错', analysis, trial or finished),
              ('重跑', trial, finished)]
    timings = []
    for label, start, end in stages:
        if not start or not end:
            continue
        try:
            duration = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        except (TypeError, ValueError):
            continue
        if duration.total_seconds() >= 0:
            timings.append(dict(label=label, seconds=int(duration.total_seconds())))
    return timings


def status(conn, kind, run):
    if not db.table_exists(conn, 'local_t3_runs'):
        return None
    row = conn.execute("""SELECT c.state,c.note,c.id,c.thread_id,r.thread_pending,c.created,r.finished,
        json_extract(r.binding,'$.analysis_started_at') AS analysis_started_at,t.created_at AS trial_started_at,
        json_extract(r.binding,'$.title') AS title FROM local_t3_runs r
        LEFT JOIN repair_cases c ON r.case_id=c.id LEFT JOIN t3_trials t ON t.case_id=c.id
        WHERE r.kind=? AND r.run=?""", (kind, run)).fetchone()
    if not row:
        return None
    labels = {'queued': '等待排错', 'analyzing': 'T3 排错中', 'review': '待核验', 'verifying': '原机验证中',
              'uncertain': '需核对原对话', 'human': '需人工处理', 'succeeded': '维护成功',
              'failed': '失败', 'stale': '已停止', 'banned': '账号封禁，任务已停用'}
    state = row['state']
    note = row['note']
    if state == 'human' and note == '项目源码或执行版本与确认时不同，请核对':
        from .linked_t3 import environment
        if environment():
            note = '版本不一致，未启动自动修复，请人工处理。'
    show_title = (state in ('analyzing','uncertain','review','verifying','succeeded')
                  or (state == 'failed' and (row['thread_id'] or row['thread_pending'])))
    status = dict(label=labels.get(state, '待核对维护状态'),
                note=note if state in ('human','uncertain','banned','review','failed','stale') else '',
                title=(row['title'] or '自动修复 ' + row['id']) if show_title else '')
    if timings := _timings(row):
        status['timings'] = timings
    return status


def inbox(user: dict, *, today_only: bool = True) -> tuple[list[dict], int]:
    """In-app SpiderFly maintenance-reminder items for direct local-T3 auto-maintenance."""
    from ..scheduling import shanghai_day_utc_bounds
    with db.connection() as conn:
        if not db.table_exists(conn, 'repair_cases') or not db.table_exists(conn, 'local_t3_runs'):
            return [], 0
        if not db.table_exists(conn, 't3_notice_reads'):
            conn.execute("""CREATE TABLE IF NOT EXISTS t3_notice_reads(
                case_id TEXT NOT NULL REFERENCES repair_cases(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                read_at TEXT NOT NULL, PRIMARY KEY(case_id, user_id))""")
        is_admin = int(user.get('role') in {'admin', 'super_admin'})
        day_filter = ''
        args: tuple = (user['id'], user['id'], is_admin)
        if today_only:
            start, end = shanghai_day_utc_bounds(db.utc_now())
            day_filter = " AND julianday(COALESCE(r.finished, c.created)) >= julianday(?) AND julianday(COALESCE(r.finished, c.created)) < julianday(?)"
            args = (user['id'], user['id'], is_admin, start, end)
        scope = f"""FROM repair_cases c
            JOIN local_t3_runs r ON r.case_id=c.id
            JOIN tasks t ON t.id=r.task_id
            LEFT JOIN t3_trials tr ON tr.case_id=c.id
            LEFT JOIN t3_notice_reads nr ON nr.case_id=c.id AND nr.user_id=?
            WHERE c.machine='t3:local' AND c.state IN ('succeeded','failed','human','banned')
              AND (c.owner=? OR ?=1){day_filter}"""
        rows = conn.execute(
            """SELECT c.id, r.task_id, t.name AS task_name, c.state, c.note,
                      COALESCE(r.finished, c.created) AS occurred_at,
                      json_extract(r.binding, '$.title') AS thread_title,
                      COALESCE(tr.kind, json_extract(r.evidence, '$.kind')) AS trial_kind,
                      COALESCE(tr.run, CAST(json_extract(r.evidence, '$.run') AS INTEGER)) AS trial_run_id,
                      nr.read_at """ + scope + " ORDER BY (nr.read_at IS NULL) DESC, occurred_at DESC LIMIT 50",
            args,
        ).fetchall()
        unread = conn.execute("SELECT COUNT(*) " + scope + " AND nr.read_at IS NULL", args).fetchone()[0]
    status_labels = {
        'succeeded': '自动维护成功',
        'failed': '自动维护失败',
        'human': '自动维护需人工处理',
        'banned': '账号封禁，任务已停用',
    }
    items = []
    for row in rows:
        title = (row['thread_title'] or '').strip() or row['task_name']
        state = row['state']
        if state == 'succeeded':
            message = f'「{title}」重跑成功了，请查收'
        else:
            detail = (row['note'] or '').strip() or status_labels.get(state, '自动维护已停止')
            message = f'「{title}」{detail}' if row['thread_title'] else detail
        items.append({
            'id': row['id'],
            'task_id': row['task_id'],
            'task_name': row['task_name'],
            'status': state,
            'status_label': status_labels.get(state, '自动维护'),
            'thread_title': title,
            'message': message,
            'occurred_at': row['occurred_at'],
            'read_at': row['read_at'],
            'trial_kind': row['trial_kind'],
            'trial_run_id': row['trial_run_id'],
        })
    return items, int(unread)


def mark_notice_read(conn, case_id: str, user: dict) -> int:
    if not db.table_exists(conn, 'repair_cases') or not db.table_exists(conn, 'local_t3_runs'):
        return 0
    if not db.table_exists(conn, 't3_notice_reads'):
        conn.execute("""CREATE TABLE IF NOT EXISTS t3_notice_reads(
            case_id TEXT NOT NULL REFERENCES repair_cases(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            read_at TEXT NOT NULL, PRIMARY KEY(case_id, user_id))""")
    is_admin = int(user.get('role') in {'admin', 'super_admin'})
    row = conn.execute(
        """SELECT c.id FROM repair_cases c JOIN local_t3_runs r ON r.case_id=c.id
           WHERE c.id=? AND c.machine='t3:local' AND c.state IN ('succeeded','failed','human','banned')
             AND (c.owner=? OR ?=1)""",
        (case_id, user['id'], is_admin),
    ).fetchone()
    if not row:
        return 0
    conn.execute(
        "INSERT OR IGNORE INTO t3_notice_reads(case_id, user_id, read_at) VALUES(?,?,?)",
        (case_id, user['id'], db.utc_now()),
    )
    return 1
