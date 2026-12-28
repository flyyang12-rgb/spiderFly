"""Accept evidence only from the trusted project verifier. The T3 result cannot settle a run."""
from dataclasses import dataclass
import json
import re

from . import desktop, queue


def _active(conn, key, token, run, digest):
    return conn.execute("""SELECT c.* FROM repair_cases c JOIN repair_desktops d
        ON d.token=c.lease AND d.operation=c.id AND d.machine=c.machine
        WHERE c.id=? AND c.lease=? AND d.external_id=? AND c.digest=?
        AND c.state='verifying' AND d.uncertain=0""", (key, token, run, digest)).fetchone()


def tested(conn, key, token, run, digest, *, muted, business_ok):
    case = _active(conn, key, token, run, digest)
    if not case or muted is not True or business_ok is not True:
        return False
    confirmed = conn.execute("""SELECT target FROM repair_effects
        WHERE case_id=? AND action='fill' AND receipt IS NOT NULL""", (key,))
    if set(json.loads(case['targets'])) != {r['target'] for r in confirmed}:
        return False
    conn.execute("UPDATE repair_cases SET tested=? WHERE id=?", (digest, key))
    return True


def published(conn, key, token, run, digest, version):
    case = _active(conn, key, token, run, digest)
    if not case or not case['tested'] or not re.fullmatch(r'V[0-9]+', version):
        return False
    return bool(conn.execute("""UPDATE repair_cases SET published=? WHERE id=? AND published IS NULL
        AND EXISTS (SELECT 1 FROM repair_effects WHERE case_id=? AND action='publish'
        AND target=? AND receipt IS NOT NULL)""", (version, key, key, digest)).rowcount)


@dataclass(frozen=True)
class Result:
    case_id: str
    token: str
    run: str
    batch: str
    baseline: str
    candidate_digest: str
    tested_digest: str
    published_digest: str
    version: str
    muted: bool
    terminal: bool
    cleaned: bool
    business_ok: bool
    notification_id: str
    reason: str
    change: str
    counts: str


def settle(conn, result: Result):
    case = conn.execute("""SELECT c.* FROM repair_cases c
        JOIN repair_desktops d ON d.token=c.lease AND d.operation=c.id AND d.machine=c.machine
        WHERE c.id=? AND c.lease=? AND d.external_id=? AND c.state IN ('verifying','uncertain')""",
                        (result.case_id, result.token, result.run)).fetchone()
    if not case or result.batch != case['batch'] or result.baseline != case['baseline']:
        return False
    if not desktop.finish(conn, result.token, result.run, terminal=result.terminal, cleaned=result.cleaned):
        return False
    pending = conn.execute("SELECT 1 FROM repair_effects WHERE case_id=? AND receipt IS NULL",
                           (case['id'],)).fetchone()
    notice = conn.execute("""SELECT receipt FROM repair_effects
        WHERE case_id=? AND action='notify' AND target='business'""", (case['id'],)).fetchone()
    verified = (not pending and result.muted is True and result.business_ok is True
                and notice and notice['receipt'] == result.notification_id and result.notification_id
                and re.fullmatch('[0-9a-f]{64}', result.candidate_digest)
                and case['digest'] == case['tested'] == result.candidate_digest
                and result.candidate_digest == result.tested_digest == result.published_digest
                and case['published'] == result.version
                and re.fullmatch(r'V[0-9]+', result.version))
    if not verified:
        queue._record(conn, case, 'human', '核验依据不完整', '已结束本次验证',
                      '请核对实际数据、版本与业务通知回执，勿重复提交')
        return False
    queue._record(conn, case, 'succeeded', result.reason, result.change,
                  f"{case['batch']} 批次，{result.counts}。{result.version} 已发布，业务通知已确认。")
    return True
