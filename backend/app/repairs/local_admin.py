"""Controller-only opt-in. The browser cannot supply a path, workspace, model or contact."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from uuid import uuid4

from . import local_cases as cases, local_dispatch as dispatcher, local_notice as notice, remote_t3
from .policy import Strict, Provider, Identifier
from .. import database as db, project_packages


class Model(Strict):
    provider: Provider
    model: Identifier


def source_digest(path):
    """Detect local source drift without packaging data, reading .env or following junctions."""
    from os import walk
    from pathlib import Path
    def fail(error):
        raise error

    digest = sha256()
    total = 0
    for folder, dirs, files in walk(path, onerror=fail):
        folder = Path(folder)
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d.casefold() not in
                         ('node_modules', 'venv', '__pycache__', 'data', 'logs', 'work', 'docs')
                         and (folder / d).resolve() == folder / d)
        for filename in sorted(files):
            if not filename.lower().endswith(('.py', '.js', '.ts')):
                continue
            file = folder / filename
            total += file.stat().st_size
            if file.resolve() != file or total > 32 * 1024 * 1024:
                raise ValueError('源码含外部链接或过大，请人工核对')
            digest.update(str(file.relative_to(path)).encode() + b'\0' + sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def current(conn, task_id):
    task = conn.execute('SELECT * FROM tasks WHERE id=? AND archived=0', (task_id,)).fetchone()
    if not task or not task['created_by'] or not task['app_id']:
        raise ValueError('任务或负责人不存在')
    package = project_packages.for_task(conn, task_id)
    version = conn.execute("""SELECT v.digest,v.sequence FROM maintenance_policies p
        JOIN task_code_versions v ON v.id=p.active_version_id AND v.task_id=p.task_id
        WHERE p.task_id=? AND v.approved=1""", (task_id,)).fetchone()
    if not version and not package:
        raise ValueError('请先核对已批准的程序版本')
    return cases.identity(task), package['digest'] if package else version['digest'], version and version['sequence']


def prepare(task_id, selection=None, factory=dispatcher.transport, account=notice.cli, *, from_drawer=False):
    if not from_drawer and selection is None:
        raise ValueError('命令行授权需要指定模型')
    with db.connection() as conn:
        task, baseline, _ = current(conn, task_id)
        if from_drawer and not project_packages.for_task(conn, task_id) and not conn.execute(
                "SELECT 1 FROM maintenance_policies WHERE task_id=? AND mode<>'off'", (task_id,)).fetchone():
            raise ValueError('此脚本的维护策略已关闭，请先核对版本和维护策略')
    if not task['path']:
        raise ValueError('请在任务说明中填写一个项目目录')
    path, root = cases.project(task['path'])
    if from_drawer and root.parent != cases.controller_workspace():
        raise ValueError('请绑定主控 Workspace 下的部门项目')
    remote_host = None
    from . import linked_t3
    target = linked_t3.environment()
    if remote_t3.configured_host() and not target:
        with db.connection() as conn:
            try:
                remote_host = remote_t3.require_host(conn)
            except Exception as exc:
                raise ValueError(getattr(exc, 'detail', None) or '请核对维护电脑配置') from None
        workspace = root.name
    else:
        try:
            workspace = dispatcher.workspace(factory(path), root, allow_empty=from_drawer)
        except Exception:
            raise ValueError('请在主控打开 T3 并核对部门工作台') from None
    try:
        identity, _ = notice.account(account)
    except Exception:
        if target == linked_t3.LOCAL:
            identity = ''
        else:
            raise ValueError('请核对主控飞书 CLI 机器人和本人账号') from None
    binding = dict(task=task, department=root.name, workspace=workspace, baseline=baseline,
                   source=source_digest(path), account=identity)
    if from_drawer:
        binding['model_source'] = 'project'
        if target != linked_t3.LOCAL:
            binding.update(linked_t3.LEGACY_MODEL)
    else:
        binding.update(selection.model_dump(), model_source='explicit')
    if remote_host:
        binding['remote_host_id'] = remote_host['id']
    if target:
        binding['t3_environment'] = target
    return binding


def enable(task_id, binding):
    with db.transaction() as conn:
        _enable(conn, task_id, binding)


def _enable(conn, task_id, binding):
    task, baseline, _ = current(conn, task_id)
    if task != binding['task'] or baseline != binding['baseline'] or cases.busy(conn, task_id):
        raise ValueError('绑定或占用状态已变化')
    if conn.execute("""SELECT 1 FROM repair_notices n JOIN local_t3_runs r ON r.case_id=n.case_id
        WHERE r.kind IN ('local','remote') AND r.task_id=? AND (n.state='sending'
            OR (n.state='pending' AND json_extract(r.binding,'$.account')<>''))""", (task_id,)).fetchone():
        raise ValueError('请先核对上一张个人维护卡的投递状态')
    if conn.execute("""SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON r.case_id=c.id
        WHERE r.kind IN ('local','remote') AND r.task_id=? AND (c.state='review' OR r.thread_pending=1)""", (task_id,)).fetchone():
        raise ValueError('请先核对原对话和已有候选')
    conn.execute("""INSERT OR REPLACE INTO local_t3_grants VALUES(?,?,?)""",
                 (task_id, uuid4().hex, json.dumps(binding, ensure_ascii=False)))


def pause(task_id):
    with db.transaction() as conn:
        _pause(conn, task_id)


def _pause(conn, task_id):
    conn.execute("""UPDATE repair_notices SET state='cancelled'
        WHERE state='pending' AND case_id IN (
            SELECT r.case_id FROM local_t3_runs r JOIN local_t3_grants g ON g.generation=r.generation
            WHERE r.kind IN ('local','remote') AND r.task_id=?)""", (task_id,))
    conn.execute('DELETE FROM local_t3_grants WHERE task_id=?', (task_id,))
    conn.execute("""UPDATE repair_cases SET state='stale',note='主控已暂停新派单'
        WHERE state='queued' AND id IN (SELECT case_id FROM local_t3_runs WHERE kind IN ('local','remote') AND task_id=?)""", (task_id,))


def setting(conn, task_id):
    """An opaque revision guards against a stale drawer or another admin replacing a grant."""
    task = conn.execute("""SELECT t.*,g.generation,p.mode,p.active_version_id FROM tasks t
        LEFT JOIN local_t3_grants g ON g.task_id=t.id
        LEFT JOIN maintenance_policies p ON p.task_id=t.id
        WHERE t.id=? AND t.archived=0""", (task_id,)).fetchone()
    if not task:
        raise ValueError('任务不存在或已删除')
    package = project_packages.for_task(conn, task_id)
    snapshot = (task_id, task['version'], cases.identity(task), task['generation'],
                task['mode'], task['active_version_id'], package and package['digest'])
    from .linked_t3 import LOCAL, environment
    target = environment()
    result = dict(enabled=bool(task['generation']), revision=sha256(json.dumps((*snapshot, target)).encode()).hexdigest(),
                  version=task['version'])
    if target and task['generation']:
        saved = json.loads(conn.execute('SELECT binding FROM local_t3_grants WHERE task_id=?', (task_id,)).fetchone()[0])
        if cases.identity(task) != saved['task']:
            result['hint'] = '任务绑定已变化，请核对项目目录和执行电脑，重新确认自动维护'
            return result
        if target == LOCAL:
            result['hint'] = ''
        else:
            result['hint'] = 'T3 关联电脑排错，原机核验后有修改才发版，完成后发飞书'
        recent = conn.execute("""SELECT c.state,c.published,c.note,c.created,r.finished,t.run,t.kind,
            t.created_at AS trial_started_at,n.state AS delivery,
            json_extract(r.binding,'$.analysis_started_at') AS analysis_started_at,
            json_extract(r.evidence,'$.version') AS version
            FROM local_t3_runs r JOIN repair_cases c ON c.id=r.case_id
            JOIN t3_trials t ON t.case_id=c.id
            LEFT JOIN repair_notices n ON n.case_id=c.id AND n.event='succeeded'
            WHERE r.generation=? ORDER BY c.rowid DESC LIMIT 1""", (task['generation'],)).fetchone()
        if recent and recent['state'] in ('verifying','succeeded','human','failed'):
            table = 'executions' if recent['kind'] == 'local' else 'remote_runs'
            if recent['run'] == conn.execute(f'SELECT MAX(id) FROM {table} WHERE task_id=?', (task_id,)).fetchone()[0]:
                result['trial_label'] = {'verifying':'原机验证中', 'succeeded':'维护成功',
                                         'human':'需人工处理', 'failed':'维护失败'}[recent['state']]
                result['hint'] = recent['note']
                if timings := cases._timings(recent):
                    result['timings'] = timings
                if recent['state'] == 'succeeded':
                    if target == LOCAL:
                        result['hint'] = ''
                    else:
                        sent = {'sent':'飞书已送达', 'uncertain':'飞书送达待核对'}.get(recent['delivery'], '飞书待发送')
                        version = ('已启用 ' + recent['published'] if recent['published'] else
                                   '沿用 ' + (recent['version'] or '原版'))
                        result['hint'] = f"验证运行 #{recent['run']} 通过，{version}，{sent}"
        if target == LOCAL and not saved.get('account') and not result.get('hint'):
            result['hint'] = '仅站内提醒。如需飞书私卡，请核对主控飞书 CLI 登录账号后关闭再开启自动维护。'
    return result


def configure(task_id, enabled, revision, actor, audit):
    def checked(conn):
        state = setting(conn, task_id)
        if state['revision'] != revision:
            raise ValueError('任务或自动维护设置已变化，请刷新后重试')
        return state

    with db.connection() as conn:
        before = checked(conn)
    if before['enabled'] == enabled:
        return before
    # Filesystem, T3 and CLI checks never run in a write transaction. Disabling needs none of them.
    if enabled:
        binding = prepare(task_id, factory=dispatcher.transport, account=notice.cli, from_drawer=True)
    with db.transaction() as conn:
        checked(conn)
        if not conn.execute("""SELECT 1 FROM users WHERE id=? AND role='super_admin'
                AND active=1 AND deleted_at IS NULL""", (actor,)).fetchone():
            raise ValueError('管理员权限已变化，请重新登录')
        if enabled:
            _enable(conn, task_id, binding)
        else:
            _pause(conn, task_id)
        audit(conn)
        return setting(conn, task_id)


def close(key):
    with db.transaction() as conn:
        if conn.execute("""UPDATE local_t3_runs SET thread_pending=0 WHERE case_id=? AND thread_pending=1""",
                        (key,)).rowcount:
            return  # Confirming the original thread stopped does not change its failed result.
        changed = conn.execute("""UPDATE repair_cases SET state='stale',note='人工核对结束，未签发成功回执'
            WHERE id=? AND state IN ('review','uncertain','queued')
            AND EXISTS (SELECT 1 FROM local_t3_runs WHERE case_id=?)""", (key, key)).rowcount
        if not changed:
            raise ValueError('原记录已变化或仍有活动运行')
        notice.cancel_attention(conn, key)


def refresh_department(task_ids, project_id, factory=dispatcher.transport):
    """Rebind only the T3 ID for an existing, unchanged department path."""
    from . import linked_t3
    from ..services import cron_runs

    if linked_t3.environment() != linked_t3.LOCAL:
        raise ValueError('仅支持主控部门对话')
    updates = []
    for task_id in task_ids:
        grant = db.fetch_one('SELECT * FROM local_t3_grants WHERE task_id=?', (task_id,))
        if not grant:
            raise ValueError('未授权的任务')
        binding = json.loads(grant['binding'])
        path, root = cases.project(binding['task']['path'])
        if (root.parent != cases.controller_workspace() or root.name != binding['department']
                or dispatcher.workspace(factory(path), root) != project_id):
            raise ValueError('部门或工作台不匹配')
        binding['workspace'] = project_id
        updates.append((grant, binding))
    with db.transaction() as conn:
        for grant, binding in updates:
            task_id = grant['task_id']
            if (current(conn, task_id)[0] != binding['task'] or cron_runs._busy_reason(conn, task_id)
                    or cases.project_busy(conn, cases.project_asset(binding['task']['path']))):
                raise ValueError('任务已变化或正在运行')
            if not conn.execute("""UPDATE local_t3_grants SET binding=?
                    WHERE task_id=? AND generation=? AND binding=?""",
                    (json.dumps(binding, ensure_ascii=False), task_id, grant['generation'], grant['binding'])).rowcount:
                raise ValueError('维护授权已变化')
            conn.execute("""INSERT INTO audit_logs(username,action,target_type,target_id,summary,ip_address,created_at)
                VALUES('system','t3_refresh_department','task',?,?,'',?)""",
                (task_id, f"已核对主控部门工作台 {binding['department']} · {project_id}", db.utc_now()))


def resume_local(run, latest, sequence):
    """Explicit same-day retry of a package failure stopped before a T3 thread was started."""
    from . import linked_t3
    from ..services import cron_runs

    if linked_t3.environment() != linked_t3.LOCAL:
        raise ValueError('仅支持主控部门对话')
    with db.transaction() as conn:
        now = db.utc_now()
        row = conn.execute("""SELECT r.*,c.created,c.asset,c.baseline,c.note,g.binding AS grant_binding,
                t.version AS task_version,date(e.ended_at,'+8 hours') AS day
            FROM local_t3_runs r JOIN repair_cases c ON c.id=r.case_id
            JOIN local_t3_grants g ON g.generation=r.generation AND g.task_id=r.task_id
            JOIN tasks t ON t.id=r.task_id JOIN executions e ON e.id=r.run AND e.task_id=t.id
            JOIN project_executions pe ON pe.execution_id=e.id
            WHERE r.kind='local' AND r.run=? AND e.status='failed' AND t.target_host_id IS NULL
              AND date(e.ended_at,'+8 hours')=date(?,'+8 hours')
              AND c.state='human' AND c.thread_id IS NULL AND c.run_id IS NULL
              AND r.thread_pending=0 AND r.evidence IS NULL
              AND NOT EXISTS (SELECT 1 FROM t3_trials WHERE case_id=c.id)
              AND (SELECT max(id) FROM executions WHERE task_id=t.id)=?""", (run, now, latest)).fetchone()
        if not row:
            raise ValueError('仅能重试今日未开对话的本机项目失败，或最新运行已变化')
        task_id, key = row['task_id'], row['case_id']
        task, digest, active = current(conn, task_id)
        previous = json.loads(row['binding'])
        binding = linked_t3.freeze(conn, task_id, json.loads(row['grant_binding']))
        if (previous.get('manual_resume') or previous['task'] != task or binding['task'] != task
                or digest != binding['baseline'] or sequence != active or not binding['base_id']
                or cases.project_asset(task['path']) != row['asset'] or cases.project_busy(conn, row['asset'])
                or cron_runs._busy_reason(conn, task_id)):
            raise ValueError('维护授权、项目、运行或版本已变化')
        binding['manual_resume'] = dict(latest=latest, day=row['day'], sequence=sequence,
                                        original_digest=row['baseline'], original_time=row['created'])
        payload = json.dumps(binding, ensure_ascii=False)
        frozen = dict(row, binding=payload, version=row['task_version'])
        if reason := cases.check(conn, frozen):
            raise ValueError(reason)
        conn.execute("UPDATE local_t3_runs SET binding=?,version=?,finished=NULL WHERE case_id=?",
                     (payload, row['task_version'], key))
        conn.execute("""UPDATE repair_cases SET state='queued',machine='t3:local',created=?,baseline=?,note=''
                     WHERE id=?""", (now, digest, key))
        notice.cancel_attention(conn, key)
        conn.execute("""INSERT INTO audit_logs(username,action,target_type,target_id,summary,ip_address,created_at)
            VALUES('system','t3_resume_local','task',?,?,'',?)""",
            (task_id, f"原运行 #{run}，已核对至 #{latest}，指定 V{sequence} 重试，原状态：{row['note']}", now))
        return key


def main():
    parser = argparse.ArgumentParser(description='主控本机维护。resume 会触发一次真实的自动维护。')
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('enable')
    add.add_argument('tasks', type=int, nargs='+')
    add.add_argument('--model', required=True)
    add.add_argument('--provider', default='codex')
    commands.add_parser('pause').add_argument('task', type=int)
    commands.add_parser('close').add_argument('case')
    refresh = commands.add_parser('refresh-department', help='核对并更新同一路径的 T3 部门项目编号')
    refresh.add_argument('project_id')
    refresh.add_argument('tasks', type=int, nargs='+')
    retry = commands.add_parser('resume', help='按指定的当前版本恢复今日未派发的维护')
    retry.add_argument('execution', type=int)
    retry.add_argument('--latest', required=True, type=int)
    retry.add_argument('--version', required=True, type=int)
    commands.add_parser('status')
    args = parser.parse_args()
    if not db.DB_PATH.is_file():
        raise SystemExit('找不到主控数据库')
    if args.command == 'enable':
        for task_id in args.tasks:
            binding = prepare(task_id, Model(provider=args.provider, model=args.model))
            print(f"#{task_id} {binding['task']['name']}  {binding['task']['path']}  {binding['department']}")
            print('原版本摘要', binding['baseline'], '工作台', binding['workspace'])
            if input('已核对源码与版本、部门权限、内部重试和当前飞书 CLI 本人账号？输入任务号确认：') == str(task_id):
                enable(task_id, binding)
    elif args.command == 'refresh-department':
        refresh_department(args.tasks, args.project_id)
        print('已核对部门工作台', args.tasks)
    elif args.command == 'resume':
        print('已提交原机维护', resume_local(args.execution, args.latest, args.version))
    elif args.command == 'pause':
        pause(args.task)
    elif args.command == 'close':
        if input('已确认原对话停止且无在途修改？输入完整故障号关闭：') == args.case:
            close(args.case)
    else:
        with db.connection() as conn:
            print('已启用', [r[0] for r in conn.execute('SELECT task_id FROM local_t3_grants')])
            for row in conn.execute("""SELECT r.task_id,c.job,c.id,c.state,r.thread_pending,n.event,n.state FROM local_t3_runs r
                JOIN repair_cases c ON r.case_id=c.id LEFT JOIN repair_notices n ON n.case_id=c.id
                ORDER BY c.rowid DESC LIMIT 50"""):
                print(*row)


if __name__ == '__main__':
    main()
