"""Read an independent, controller-owned verification receipt. No action on the business group."""
from __future__ import annotations

from datetime import date, datetime
import json
import re

from pydantic import Field

from . import local_cases, local_notice, queue
from .policy import Digest, Strict, Identifier
from .. import database as db
from ..execution_results import load_structured_result


def remote_result(run):
    from ..services.host_dispatch import download_artifact
    row = db.fetch_one("SELECT size FROM remote_artifacts WHERE run_id=? AND name='result.json'", (run,))
    if not row:
        return None
    if row['size'] > 65536:
        raise ValueError('业务结果过大')
    return load_structured_result(download_artifact(run, 'result.json'))


class Report(Strict):
    """Produced by a trusted project verifier after the existing approval & notification flow."""
    case: str = Field(pattern='^[a-f0-9]{32}$')
    original: str = Field(pattern=r'^(local|remote):[1-9]\d*$')
    baseline: Digest
    batch: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    host: int | None
    successful_run: int = Field(gt=0)
    version: int = Field(gt=0)
    tested_digest: Digest
    published_digest: Digest
    verified: bool
    approval: Identifier
    business_receipt: Identifier
    group_receipt: str = Field(pattern=r'^om_[a-zA-Z0-9_-]{1,128}$')
    reason: str = Field(min_length=1, max_length=140)
    change: str = Field(min_length=1, max_length=140)


def accept(report):
    from .local_admin import current
    from . import local_guard
    day = date.fromisoformat(report.batch).isoformat()
    with db.transaction() as conn:
        row = conn.execute("""SELECT c.*,r.task_id,r.kind,r.run,r.binding FROM local_t3_runs r
            JOIN repair_cases c ON r.case_id=c.id JOIN local_t3_grants g ON r.generation=g.generation
            WHERE c.id=? AND c.state='review' AND c.thread_id IS NOT NULL AND c.run_id IS NOT NULL""",
            (report.case,)).fetchone()
        if not row:
            return False
        if local_guard.expired(row['created'], db.utc_now()):
            local_guard.expire(conn, row)
            return False
        binding = json.loads(row['binding'])
        task, published, version = current(conn, row['task_id'])
        result = local_cases._original(conn, row['kind'], report.successful_run)
        if (not report.verified or report.original != row['job'] or report.baseline != row['baseline']
                or (row['batch'] and row['batch'] != day) or task != binding['task']
                or not result or report.successful_run <= row['run'] or result['task_id'] != row['task_id']
                or result['host_id'] != task['host'] or report.host != task['host'] or result['stopped']
                or not result['started_at'] or not result['ended'] or result['status'] not in ('success','succeeded')
                or result['exit_code'] != 0
                or datetime.fromisoformat(result['started_at']) < datetime.fromisoformat(row['created'])
                or not (local_cases.digest(conn, result) == report.tested_digest == published == report.published_digest)
                or version != report.version or published == row['baseline']):
            return False
        if row['kind'] == 'local':
            from ..native_process import cleanup_confirmed
            if conn.execute('SELECT 1 FROM execution_settlements WHERE execution_id=?',
                            (report.successful_run,)).fetchone() and not cleanup_confirmed(conn, report.successful_run):
                return False
        return _success(conn, row, task, report, day, published, version)


class CloudReport(Report):
    original: str = Field(pattern=r'^cloud:[^:]+:[^:]+:.+$', max_length=200)
    successful_run: Identifier
    started: str = Field(min_length=10, max_length=48)
    host: str = Field(min_length=1, max_length=100)
    verification: str | None = Field(default=None, min_length=1, max_length=140)


def accept_cloud(report):
    from . import cloud_maintenance, local_guard
    from .local_admin import source_digest
    day = date.fromisoformat(report.batch).isoformat()
    if report.verification is not None:
        local_notice.check_text(report.verification)
    frozen = db.fetch_one("""SELECT r.binding FROM local_t3_runs r JOIN repair_cases c ON c.id=r.case_id
        WHERE r.kind='cloud' AND c.id=? AND c.state='review'""", (report.case,))
    if not frozen or not report.verified:
        return False
    task = json.loads(frozen['binding'])['task']
    try:
        path, _ = local_cases.project(task['path'])
        published = source_digest(path)
    except Exception:
        return False
    with db.transaction() as conn:
        row = conn.execute("""SELECT c.*,r.task_id,r.generation FROM repair_cases c JOIN local_t3_runs r ON c.id=r.case_id
            WHERE c.id=? AND c.state='review' AND c.thread_id IS NOT NULL AND c.run_id IS NOT NULL
            AND r.kind='cloud' AND r.binding=?""", (report.case, frozen['binding'])).fetchone()
        if not row:
            return False
        if local_guard.expired(row['created'], db.utc_now(), 'cloud'):
            local_guard.expire(conn, dict(row, kind='cloud'))
            return False
        grant = cloud_maintenance._grant(conn, row['task_id'])
        if (not grant or row['generation'] != grant['generation'] or task['app'] != grant['app_uuid']
                or grant['sync_error'] or task['path'] != grant['project'] or report.original != row['job']
                or report.baseline != row['baseline'] or published == row['baseline']
                or not (published == report.tested_digest == report.published_digest)):
            return False
        job = cloud_maintenance._latest(conn, row['task_id'])
        if (not job or job['state'] != 'success' or not job['ended'] or job['machine'] != report.host
                or job['job_uuid'] != report.successful_run or job['started'] != report.started
                or not datetime.fromisoformat(row['created']) < datetime.fromisoformat(job['started'])
                   <= datetime.fromisoformat(job['ended']) <= datetime.fromisoformat(db.utc_now())):
            return False
        if not _success(conn, row, task, report, day, published, report.version):
            return False
        # Only an independently verified release can advance the approved source baseline.
        binding = dict(json.loads(frozen['binding']), source=published, baseline=published)
        conn.execute('UPDATE cloud_t3_grants SET binding=? WHERE generation=?',
                     (json.dumps(binding, ensure_ascii=False), row['generation']))
        return True


def _success(conn, row, task, report, day, published, version):
    if conn.execute("""SELECT 1 FROM repair_effects WHERE action='notify'
            AND (receipt=? OR (asset=? AND batch=? AND target='business'))""",
            (report.group_receipt, row['asset'], day)).fetchone():
        return False
    at = db.utc_now()
    summary = f'{day} 核验通过，V{version} 已发布，群通知已确认。'
    # Validate the card before accepting any external evidence. Store no original logs.
    local_notice.card(task['name'], {'错误原因': report.reason, '修改内容': report.change, '处理结果': summary}, at)
    conn.execute("""INSERT INTO repair_effects VALUES(?,?,'notify','business',?,?)""",
                 (row['asset'], day, row['id'], report.group_receipt))
    conn.execute("UPDATE repair_cases SET batch=?,tested=?,published=?,digest=? WHERE id=?",
                 (day, published, f'V{version}', published, row['id']))
    conn.execute("UPDATE local_t3_runs SET finished=?,evidence=? WHERE case_id=?",
                 (at, report.model_dump_json(), row['id']))
    local_notice.cancel_attention(conn, row['id'])
    queue._record(conn, row, 'succeeded', report.reason, report.change, summary)
    return True


def inspect_reports():
    # Never accept a report from the web, a T3 reply, or a script's own result.json.
    folder = db.DATA_DIR / 'maintenance-receipts'
    if not folder.is_dir() or folder.resolve() != folder:
        return
    with db.connection() as conn:
        keys = [(r[0],r[1]) for r in conn.execute("""SELECT case_id,kind FROM local_t3_runs r
             JOIN repair_cases c ON c.id=r.case_id WHERE c.state='review'""")]
    for key, kind in keys:
        path = folder / (key + '.json')
        if not path.exists():
            continue
        try:
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 16384:
                raise ValueError()
            schema, validate = (CloudReport, accept_cloud) if kind == 'cloud' else (Report, accept)
            report = schema.model_validate_json(path.read_bytes())
            if report.case != key or not validate(report):
                raise ValueError()
        except (ValueError, OSError, KeyError):
            with db.transaction() as conn:
                conn.execute("""UPDATE repair_cases SET note='验收回执与原任务、版本或群通知不符，请核对'
                    WHERE id=? AND state='review'""", (key,))
