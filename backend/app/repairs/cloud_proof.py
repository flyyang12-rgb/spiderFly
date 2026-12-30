"""Read controller-only package mappings and per-turn independent verifier output."""
from datetime import date, datetime
from hashlib import sha256
import os
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import UUID
import logging

from fastapi import HTTPException
from pydantic import Field

from .. import database as db
from ..services import local_triggers, yingdao_read
from . import local_cases
from .policy import Digest, Identifier, Strict


class Mapping(Strict):
    app: str
    project: str
    package: str
    desktop_identity: Digest


class Proof(Strict):
    case: Identifier
    original: str
    app: str
    request: Identifier
    phase: Literal['repair', 'notify', 'publish']
    thread: str
    run: str
    latest: str
    batch: str
    host: Literal['controller']
    successful_run: Identifier
    cloud_machine: str = ''
    started: str
    ended: str
    verified: bool
    business_receipt: Identifier
    source: Digest
    tested_digest: Digest
    online_digest: Digest
    notification: Literal['missing', 'confirmed']
    group_receipt: str = Field(default='', pattern=r'^(?:om_[a-zA-Z0-9_-]{1,128})?$')
    versionId: UUID | None = None


def _read(folder, name, schema):
    path = db.DATA_DIR / folder / (name + '.json')
    if (path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_size > 16384):
        raise ValueError()
    return schema.model_validate_json(path.read_bytes())


def _raise(error):
    raise error


def package(task):
    app = str(UUID(task['app']))
    mapping = _read('maintenance-packages', app, Mapping)
    root = Path(mapping.package)
    if (mapping.app != task['app'] or mapping.project != task['path'] or not root.is_absolute()
            or root.resolve(strict=True) != root or not root.is_dir()
            or 'xbot_robot' not in [p.name.casefold() for p in root.parents]):
        raise ValueError()
    with local_triggers._reader_lock:
        local_triggers._identity(mapping.desktop_identity)
    digest, total = sha256(), 0
    for folder, dirs, files in os.walk(root, onerror=_raise):
        dirs.sort()
        for name in dirs + sorted(files):
            path = Path(folder) / name
            if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
                raise ValueError()
            if name in dirs:
                continue
            total += path.stat().st_size
            if not path.is_file() or path.stat().st_nlink != 1 or total > 32 * 1024 * 1024:
                raise ValueError()
            digest.update(path.relative_to(root).as_posix().encode() + b'\0' + sha256(path.read_bytes()).digest())
    if not total:
        raise ValueError()
    return dict(path=str(root), identity=mapping.desktop_identity, digest=digest.hexdigest())


class Unverified(Exception):
    pass


def require(case, binding, result, thread, run, latest):
    try:
        _verify(case, binding, result, thread, run, latest)
    except (ValueError, OSError, TypeError, KeyError, HTTPException, yingdao_read.Unavailable):
        raise Unverified() from None


def _verify(case, binding, result, thread, run, latest):
    from .local_admin import source_digest
    task, step = binding['task'], binding['workflow']
    proof = _read('maintenance-receipts', step['request'], Proof)
    path, _ = local_cases.project(task['path'])
    source, current = source_digest(path), package(task)
    if (not proof.verified or proof.case != case['id'] or proof.original != case['job']
            or proof.app != task['app'] or proof.request != step['request'] or proof.phase != step['phase']
            or (proof.thread, proof.run, proof.latest) != (thread, run, latest)
            or current['identity'] != step['before']['identity'] or current['path'] != step['before']['path']
            or proof.tested_digest != current['digest']
            or proof.source != source or date.fromisoformat(proof.batch).isoformat() != proof.batch
            or not datetime.fromisoformat(step.get('tested_after', step['dispatched'])) < datetime.fromisoformat(proof.started)
            <= datetime.fromisoformat(proof.ended) <= datetime.fromisoformat(db.utc_now())):
        raise ValueError()
    facts = {k: getattr(proof, k) for k in ('successful_run', 'cloud_machine', 'started', 'ended', 'batch', 'business_receipt',
                                           'tested_digest', 'source')}
    if result.phase == 'repair':
        changed = current != step['before'] or source != binding['source']
        if (changed and not result.fix) or (result.code_changed is not None and result.code_changed != changed):
            raise ValueError()
        if proof.notification != 'missing' or proof.group_receipt:
            raise ValueError()
        step.update(facts=facts, changed=changed, online=proof.online_digest, tested_after=step['dispatched'])
    elif (facts != step['facts'] or proof.notification != 'confirmed'
          or not proof.group_receipt or proof.group_receipt != (step.get('receipt') or result.receipt)):
        raise ValueError()
    if result.phase == 'publish':
        if proof.versionId != result.versionId or proof.online_digest != current['digest']:
            raise ValueError()
    elif proof.online_digest != step['online'] or proof.online_digest != step['before']['digest']:
        raise ValueError()


def reserve_notification(conn, key, step):
    # Persist intent before sending. Unknown delivery permanently blocks an automatic repeat.
    facts = step['facts']
    if conn.execute("""SELECT 1 FROM local_t3_runs WHERE kind='cloud' AND case_id<>?
            AND (json_extract(binding,'$.workflow.facts.business_receipt')=?
            OR json_extract(binding,'$.workflow.facts.successful_run')=?)""",
            (key, facts['business_receipt'], facts['successful_run'])).fetchone():
        return False
    return conn.execute("""INSERT OR IGNORE INTO repair_effects(asset,batch,action,target,case_id)
        SELECT asset,?,'notify','business',id FROM repair_cases WHERE id=?""", (facts['batch'], key)).rowcount


def confirm_notification(conn, key, receipt):
    return conn.execute("""UPDATE repair_effects SET receipt=? WHERE case_id=? AND action='notify'
        AND target='business' AND receipt IS NULL AND NOT EXISTS
        (SELECT 1 FROM repair_effects WHERE action='notify' AND receipt=?)""", (receipt, key, receipt)).rowcount


_log_lock = Lock()


def changelog(binding, key, version):
    try:
        with _log_lock:
            root, _ = local_cases.project(binding['task']['path'])
            docs = root / 'docs'
            docs.mkdir(exist_ok=True)
            path = docs / 'CHANGELOG.md'
            if (docs.resolve(strict=True) != docs or docs.is_symlink() or docs.is_junction()
                    or path.is_symlink() or path.resolve() != path
                    or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1))):
                raise ValueError()
            stamp = datetime.fromisoformat(db.utc_now()).astimezone(yingdao_read.CN).date()
            step = binding['workflow']
            fields = [' '.join(step[k].split()).replace('|', '｜') for k in ('cause', 'fix', 'verification')]
            with path.open('a+', encoding='utf8') as stream:
                stream.seek(0)
                last = ''
                for last in stream:
                    if last.rstrip().endswith(f'| case_id={key}'):
                        return
                if last and not last.endswith('\n'):
                    stream.write('\n')
                stream.write(' | '.join([str(stamp), *fields, version, f'case_id={key}']) + '\n')
    except Exception as exc:
        logging.getLogger(__name__).warning('维护记录追加失败 %s (%s)', key, type(exc).__name__)
