"""One frozen trial on the original executor. Promote only its successful revision."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
import re

from .. import ai_settings, database as db, maintenance, project_archive, project_packages, project_release, task_versions
from ..services import cron_runs, execution_queue, host_dispatch
from . import linked_t3, local_cases, local_guard, local_notice, local_outcome, project_checks, project_finish, queue, repair_sources
from .linked_t3 import Manual

log = logging.getLogger(__name__)


def _case(conn, key):
    row = conn.execute("""SELECT c.*,r.task_id,r.kind,r.run,r.binding,r.version,r.generation
        FROM repair_cases c JOIN local_t3_runs r ON r.case_id=c.id
        WHERE c.id=? AND c.machine LIKE 't3:%' AND r.kind IN ('local','remote')""", (key,)).fetchone()
    return dict(row) if row else None


def _guard(conn, case, trial=None):
    if not case or not case['thread_id'] or not case['run_id'] or case['state'] != ('verifying' if trial else 'review'):
        raise Manual('原维护状态已变化')
    if local_guard.expired(case['created'], db.utc_now()):
        raise Manual('本次维护已超过时限')
    reason = local_cases.check(conn, case, trial=trial)
    if reason:
        raise Manual(reason)
    binding = json.loads(case['binding'])
    direct = binding.get('t3_environment') == linked_t3.LOCAL
    task = maintenance.task_record(conn, case['task_id'])
    policy = conn.execute('SELECT * FROM maintenance_policies WHERE task_id=?', (task['id'],)).fetchone()
    if (not policy or policy['active_version_id'] != binding['base_id'] or policy['runtime'] != 'native'
            or task['trigger_type'] == 'cron'
            or (not direct and (task['template_path'] or json.loads(policy['contract'])))
            or conn.execute('SELECT count(*) FROM tasks WHERE app_id=? AND archived=0',
                            (task['app_id'],)).fetchone()[0] != 1):
        raise Manual('原版本、专用环境、验收声明、模板或共享项目需要独立核验')
    if conn.execute("""SELECT 1 FROM task_version_updates WHERE task_id=?
            AND status IN ('candidate','pending','testing','repairing','conflict','ready')""", (task['id'],)).fetchone():
        raise Manual('另有版本变更待处理，未自动切换')
    base = conn.execute('SELECT * FROM task_code_versions WHERE task_id=? AND id=? AND approved=1',
                        (task['id'], binding['base_id'])).fetchone()
    if (not base or base['requirements'] != task['requirements_text']
            or maintenance.read_source(task) != base['source'].replace('\r\n','\n').replace('\r','\n')):
        raise Manual('执行入口或依赖已变更')
    return task, dict(base)


def _audit(conn, case, run, item, action):
    conn.execute("""INSERT INTO audit_logs(username,action,target_type,target_id,summary,ip_address,created_at)
        VALUES('system',?,'task',?,?,'',?)""",
        (action, case['task_id'], f"{case['job']} → {case['kind']}:{run} · V{item['sequence']}", db.utc_now()))


def _queue(conn, case, task, item, package, digest):
    """Reuse the real queue, environment, lease and Ego profile, without switching the live version."""
    task_id = task['id']
    if case['kind'] == 'remote':
        original = conn.execute('SELECT * FROM remote_runs WHERE id=?', (case['run'],)).fetchone()
        if original['requirements'] != task['requirements_text']:
            raise Manual('原执行依赖不匹配')
        run = host_dispatch.create_run_in_transaction(conn, original['host_id'], task_id, 't3-' + case['id'],
                {'id': task['created_by'], 'username': 'system'}, controller_url=original['controller_url'],
                trigger_source='maintenance')['id']
        if package:
            project = dict(package, digest=digest)
            project_packages.freeze_remote_archive(conn, db.RPA_APPS_DIR, project)
            hash_value = project_archive.package_hash(digest, project['entry'], original['requirements'])
            conn.execute('UPDATE remote_runs SET project_digest=?,package_hash=? WHERE id=?',
                         (digest, hash_value, run))
        else:
            hash_value = sha256((item['source'] + '\0' + item['requirements']).encode()).hexdigest()
            conn.execute("""UPDATE remote_runs SET script=?,code_version_id=?,version_sequence=?,package_hash=?
                          WHERE id=?""", (item['source'], item['id'], item['sequence'], hash_value, run))
        if conn.execute('SELECT ego_profiles FROM remote_runs WHERE id=?', (run,)).fetchone()[0] != original['ego_profiles']:
            raise Manual('原任务 Ego 账号绑定已改变')
    else:
        run = execution_queue._enqueue_task_in_transaction(task_id, 'maintenance', task['created_by'], conn)
        if run <= case['run']:
            raise Manual('未能建立独立的原机验证记录')
        conn.execute('UPDATE executions SET script_path_snapshot=? WHERE id=?', (item['path'], run))
        if package:
            conn.execute('UPDATE project_executions SET digest=? WHERE execution_id=?', (digest, run))
        else:
            conn.execute("""UPDATE executions SET maintenance_snapshot=json_set(maintenance_snapshot,
                         '$.code_version_id',?) WHERE id=?""", (item['id'], run))
    # The candidate may never spawn another repair, even after a crash or late event.
    conn.execute("DELETE FROM local_t3_runs WHERE kind=? AND run=? AND case_id IS NULL", (case['kind'], run))
    return run


def start(case):
    binding = json.loads(case['binding'])
    doc, source, content = repair_sources.build(binding, case)
    with db.transaction() as conn:
        current = _case(conn, case['id'])
        if not current or current['state'] != 'review':
            return
        if (case['binding'], case['thread_id'], case['run_id']) != (
                current['binding'], current['thread_id'], current['run_id']):
            raise Manual('原排错对话已变化')
        task, base = _guard(conn, current)
        if cron_runs._busy_reason(conn, task['id']):
            raise Manual('任务仍有执行或收尾，未重复重跑')
        package = project_packages.for_task(conn, task['id'])
        if bool(package) != bool(content):
            raise Manual('任务类型已变化')
        project_checks.verify_day(binding, current['batch'], db.utc_now())
        changed = bool(doc['files'])
        if changed:
            seed = dict(task, _version_spec='t3:' + case['id'])
            item = maintenance.version(conn, seed, source, approved=False, kind='project_upload' if package else 'repair')
            if item['approved']:
                raise Manual('候选已有启用记录')
        else:
            item = base
        digest = item['digest'] if changed else current['baseline']
        if package and changed:
            digest = sha256(content).hexdigest()
            archive = project_packages.archive_path(db.RPA_APPS_DIR.resolve()/str(task['app_id']), digest)
            if archive.resolve() != archive:
                raise Manual('归档目录异常')
            if not archive.exists():
                ai_settings.atomic_write(archive, content)
            project_packages._verified_content(db.RPA_APPS_DIR, dict(package, digest=digest))
        run = _queue(conn, case, task, item, package, digest)
        now = db.utc_now()
        conn.execute("""INSERT INTO t3_trials(case_id,kind,run,version_id,digest,changes,created_at)
                     VALUES(?,?,?,?,?,?,?)""", (case['id'], case['kind'], run, item['id'], digest, json.dumps(doc), now))
        conn.execute("""UPDATE repair_cases SET state='verifying',note=?,digest=? WHERE id=?""",
                     (f"原执行电脑正在验证 V{item['sequence']}", digest, case['id']))
        _audit(conn, case, run, item, 't3_trial' if changed else 't3_retry')


def valid_before_start(conn, kind, run):
    """Re-check queued work at claim. A paused, expired or superseded repair stays inert."""
    if not local_cases.is_trial(conn, kind, run):
        return True
    row = conn.execute('SELECT * FROM t3_trials WHERE kind=? AND run=?', (kind, run)).fetchone()
    try:
        case = _case(conn, row['case_id'])
        _guard(conn, case, run)
        project_checks.verify_day(json.loads(case['binding']), case['batch'], db.utc_now())
        _match(conn, case, row)
        return True
    except (KeyError, TypeError, ValueError, OSError):
        return False


def _match(conn, case, trial):
    changes = json.loads(trial['changes'])
    retry = not changes['files']
    item = conn.execute("SELECT * FROM task_code_versions WHERE task_id=? AND id=? AND approved=?",
                        (case['task_id'], trial['version_id'], int(retry))).fetchone()
    result = local_cases._original(conn, trial['kind'], trial['run'])
    binding = json.loads(case['binding'])
    if 'entry_sha256' in changes and sha256(repair_sources._read(
            Path(binding['task']['path']) / 'AGENTS.md')).hexdigest() != changes['entry_sha256']:
        raise Manual('离线验证后的项目入口已变化，请核对')
    if retry and (changes.get('action') != 'retry' or trial['version_id'] != binding['base_id']
                  or trial['digest'] != case['baseline']):
        raise Manual('原版补跑的版本或回执不匹配')
    for name, expected in changes['workspace_sha256'].items():
        if name not in binding['workspace_files'] or sha256(repair_sources._read(
                Path(binding['task']['path']) / name)).hexdigest() != expected:
            raise Manual('A 项目修复文件已再次变更，保留当前版本')
    if (not item or not result or result['task_id'] != case['task_id'] or result['host_id'] != binding['task']['host']
            or case['kind'] != trial['kind'] or case['run'] >= trial['run']
            or local_cases.digest(conn, result) != trial['digest'] or trial['digest'] != case['digest']
            or maintenance.read_source({'app_script_path': item['path']}) != item['source']):
        raise Manual('验证记录与候选版本、执行电脑不匹配')
    if trial['kind'] == 'local':
        if result['script_path_snapshot'] != item['path']:
            raise Manual('本机验证入口不匹配')
    else:
        remote = conn.execute('SELECT * FROM remote_runs WHERE id=?', (trial['run'],)).fetchone()
        if (remote['requirements'] != item['requirements'] or
                (not result['package'] and remote['script'] != item['source'])):
            raise Manual('远程验证入口或依赖不匹配')
    return dict(item), result


def _requires_receipt(conn, case, trial):
    if trial['kind'] == 'local':
        return conn.execute("""SELECT 1 FROM executions WHERE id=? AND result_source='result_json'""",
                            (case['run'],)).fetchone() is not None
    return conn.execute("""SELECT 1 FROM remote_artifacts WHERE run_id IN (?,?) AND name='result.json'""",
                        (case['run'], trial['run'])).fetchone() is not None


def _successful(conn, case, trial, result, *, existing=False):
    if result['status'] in ('pending','queued','preparing','running','stopping','uncertain'):
        return False
    if (result['status'] not in ('success','succeeded') or result['exit_code'] != 0 or result['stopped']
            or not result['started_at'] or not result['ended']
            or not (datetime.fromisoformat(trial['created_at']) <= datetime.fromisoformat(result['started_at'])
                    <= datetime.fromisoformat(result['ended']))):
        raise Failed('原机验证未成功，原版本保持不变')
    if trial['kind'] == 'local':
        from ..native_process import cleanup_confirmed
        if conn.execute('SELECT 1 FROM execution_settlements WHERE execution_id=?', (trial['run'],)).fetchone():
            if not cleanup_confirmed(conn, trial['run']):
                return False
        receipt = local_guard._result({'kind': 'local'}, result)
    else:
        receipt = local_outcome.remote_result(trial['run'])
    direct = json.loads(case['binding']).get('t3_environment') == linked_t3.LOCAL
    valid = (receipt and receipt.outcome == 'success' and not receipt.manual_action_url
             and not receipt.manual_code and not receipt.retryable)
    same_batch = not case['batch'] or (receipt and re.match(re.escape(case['batch']) + r'(\s|$)', receipt.message))
    if direct:
        if not receipt and _requires_receipt(conn, case, trial):
            raise Manual('原机重跑缺少 result.json 成功回执，保留原版本')
        if receipt and not valid:
            raise Failed('原机重跑业务未通过，原版本保持不变')
        if existing and not same_batch:
            raise Manual('新运行缺少同一业务批次的成功回执，请核对')
        return '原机重跑成功'
    if not valid or not same_batch:
        raise Manual('验证运行已结束，缺少同一业务批次的成功回执，保留原版')
    return project_checks.verify(conn, case, trial, receipt)


def finish(key):
    with db.transaction() as conn:
        case = _case(conn, key)
        if not case or case['state'] != 'verifying':
            return
        trial = conn.execute('SELECT * FROM t3_trials WHERE case_id=?', (key,)).fetchone()
        task, base = _guard(conn, case, trial['run'])
        item, result = _match(conn, case, trial)
        outcome = _successful(conn, case, trial, result)
        if not outcome:
            return
        now = db.utc_now()
        task_id = task['id']
        package = project_packages.for_task(conn, task_id)
        files = json.loads(trial['changes'])['files']
        if package and files:
            project_release._remember(conn, task, base, package)
            updated = dict(package, digest=trial['digest'])
            project_packages._verified_content(db.RPA_APPS_DIR, updated)
            project_release._remember(conn, task, item, updated)
            conn.execute('UPDATE project_packages SET digest=? WHERE app_id=?', (trial['digest'], task['app_id']))
            conn.execute('UPDATE rpa_apps SET script_path=?,updated_at=? WHERE id=?', (item['path'], now, task['app_id']))
            conn.execute('UPDATE tasks SET script_path=?,version=version+1,updated_at=? WHERE id=?',
                         (item['path'], now, task_id))
            conn.execute("""UPDATE maintenance_policies SET active_version_id=?,version=version+1,updated_at=?
                          WHERE task_id=?""", (item['id'], now, task_id))
        if files:
            conn.execute("UPDATE task_code_versions SET approved=1 WHERE id=?", (item['id'],))
        if files and not package:
            task_versions.ensure_details(conn, task, item, profile='native')
            task_versions.publish(conn, task_id, item['id'])
        if files and db.table_exists(conn, 'dependency_analyses'):
            conn.execute("""INSERT OR IGNORE INTO dependency_analyses(version_id,analysis,created_at)
                SELECT ?,analysis,? FROM dependency_analyses WHERE version_id=?""", (item['id'], now, base['id']))
        _audit(conn, case, trial['run'], item, 't3_activate' if files else 't3_recovered')
        version = f"V{item['sequence']}"
        release = f'已启用 {version}' if files else f'沿用 {version}'
        conn.execute("UPDATE repair_cases SET tested=?,published=? WHERE id=?",
                     (trial['digest'], version if files else None, key))
        evidence = json.dumps(dict(kind=trial['kind'], run=trial['run'], digest=trial['digest'],
                                   version=version, outcome=outcome, changed=bool(files)), ensure_ascii=False)
        conn.execute('UPDATE local_t3_runs SET finished=?,evidence=? WHERE case_id=?', (now, evidence, key))
        local_notice.cancel_attention(conn, key)

    # Publish before recording the version in A's docs. Do not send a success card on a partial handoff.
    with db.transaction() as conn:
        current = _case(conn, key)
        if not current or current['state'] != 'verifying':
            return
        if not conn.execute('SELECT 1 FROM local_t3_grants WHERE generation=?', (case['generation'],)).fetchone():
            conn.execute("UPDATE repair_cases SET state='stale',note=? WHERE id=?", (release + '，已停止维护收尾', key))
            return
        try:
            project_finish.complete(case, trial, outcome, release)
        except Exception as exc:
            log.warning('维护收尾需核对 #%s (%s)', task_id, type(exc).__name__)
            reason = f'业务已恢复，{release}，请核对项目 docs/CHANGELOG.md，临时文件已保留'
            conn.execute("UPDATE repair_cases SET state='human',note=? WHERE id=?", (reason, key))
            local_notice.alert(conn, key, reason, '原机运行已完成', '请核对收尾，无需重复补数')
            return
        change = f'已修复 {len(files)} 个源码文件' if files else '临时故障已解除，原版补跑'
        queue.record_success(conn, case, '原程序执行失败', change,
                             f"原机运行 #{trial['run']}，{outcome}，{release}。")


class Failed(ValueError):
    pass


def advance():
    with db.connection() as conn:
        cases = [_case(conn, key) for key, in conn.execute("""SELECT id FROM repair_cases
                 WHERE machine LIKE 't3:%' AND state IN ('review','verifying') ORDER BY rowid""")]
    for case in cases:
        try:
            if case['state'] == 'review':
                start(case)
            else:
                finish(case['id'])
        except Exception as exc:
            log.warning('T3 原机验证需核对 #%s (%s)', case['task_id'], type(exc).__name__)
            note = str(exc) if isinstance(exc, (Manual, Failed)) else '无法安全验证修改或发布版本，请核对候选和执行记录'
            failed = isinstance(exc, Failed)
            with db.transaction() as conn:
                if conn.execute("""UPDATE repair_cases SET state=?,note=? WHERE id=? AND state=?""",
                                ('failed' if failed else 'human', note, case['id'], case['state'])).rowcount:
                    conn.execute('UPDATE local_t3_runs SET finished=? WHERE case_id=?', (db.utc_now(), case['id']))
                    local_notice.alert(conn, case['id'], note, '未切换版本', '请核对原机验证和维护记录', failed=failed)
                    if json.loads(case['binding']).get('t3_environment') == linked_t3.LOCAL:
                        project_finish.cleanup_backup(case['id'])
