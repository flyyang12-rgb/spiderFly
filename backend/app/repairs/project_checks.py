"""Cross-check business artifacts from the actual trial, never trust a chat's verdict."""
from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

from .. import execution_artifacts
from ..services import host_dispatch
from .linked_t3 import Manual


def _identity(sid, name):
    return sha256(f'{sid}\0{name}'.encode()).hexdigest()


def profile(snapshot):
    # Select by the approved entry and its contract before any edits, not by task number or name.
    entry = snapshot.files[snapshot.entry]
    if b'JD_REVIEWS_VERIFIED' in entry and 'jd_reviews.py' in snapshot.files:
        return {'kind': 'jd'}
    if b'PDD_REVIEWS_VERIFIED' not in entry or 'run_daily.py' not in snapshot.files:
        return {}
    tree = ast.parse(snapshot.files['bundled_yingdao/review_daily.py'].decode('utf-8-sig'))
    shops, = [node.value for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(target, ast.Name) and target.id == 'SHOPS' for target in node.targets)]
    # Read only the two public shop fields, never import a package or persist accounts.
    expected = [_identity(ast.literal_eval(shop.elts[0]), ast.literal_eval(shop.elts[1]))
                for shop in shops.elts]
    if len(set(expected)) != 6 or len(expected) != 6:
        raise Manual('原版六店清单不完整')
    with ZipFile(BytesIO(snapshot.content)) as archive:
        app = str(UUID(json.loads(archive.read('bundled_yingdao/package.json'))['uuid']))
    notice = snapshot.files.get('bundled_yingdao/review_notice.py', b'')
    return {'kind': 'pdd', 'shops': expected, 'app': app,
            'notice_per_run': b'SPIDERFLY_TRIGGER_SOURCE' in notice}


def verify_day(binding, day, now):
    # Both current daily programs calculate yesterday in Beijing, without an input override.
    # Do not start a write for a different date, even if the queue crossed midnight.
    if binding.get('verification'):
        yesterday = datetime.fromisoformat(now).astimezone(timezone(timedelta(hours=8))).date() - timedelta(days=1)
        if day != yesterday.isoformat():
            raise Manual('原批次与日更程序当前业务日不一致，未自动补跑')


def _report(trial, name):
    if trial['kind'] == 'remote':
        stream = host_dispatch.download_artifact(trial['run'], name).open('rb')
    else:
        stream = execution_artifacts.open_artifact(trial['run'], name)
    with stream:
        data = stream.read(262145)
    if len(data) > 262144:
        raise ValueError()
    return json.loads(data)


def _counts(row, *fields):
    values = [row[key] for key in fields]
    if not all(type(n) is int and n >= 0 for n in values):
        raise ValueError()
    return values


def _pdd_notice(rule, day, stores, run):
    root = Path(os.environ.get('LOCALAPPDATA') or Path.home())
    folder = root / 'ShadowBot' / 'notice_receipts' / rule['app']
    if not folder.is_dir():
        folder = root / 'SpiderFlyApps' / 'pdd_reviews' / 'notice_receipts' / rule['app']
    if rule.get('notice_per_run'):
        folder = folder / 'maintenance' / str(run)
    path = folder / (day + '.json')
    event = ['verified', [stores[key] for key in rule['shops']], '']
    expected = sha256(json.dumps(event, ensure_ascii=False).encode()).hexdigest()
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 16384:
        return False
    record = json.loads(path.read_bytes())
    return record.get('event') == expected and record.get('state') == 'sent'


def _pdd(rule, trial, day, report, total):
    if trial['kind'] == 'local':
        batch = _report(trial, f'拼多多评价_{day}/summary_{day}.json')
    else:
        # Agents deliver only top-level artifacts.
        batch = report if 'stores' in report else _report(trial, f'summary_{day}.json')
    if batch['date'] != day or not batch['run_id'] or len(batch['stores']) != 6:
        raise ValueError()
    stores = {}
    for store in batch['stores']:
        identity = _identity(store['shop_id'], store['shop_name'])
        expected, count = _counts(store, 'total', 'count')
        if (identity in stores or store['status'] != 'complete' or expected != count
                or identity not in rule['shops']):
            raise ValueError()
        stores[identity] = [store['shop_name'], count, '']
    if sum(row[1] for row in stores.values()) != total:
        raise ValueError()
    seen, updated, added = _counts(report, 'append_seen', 'append_updated', 'append_inserted')
    if updated + added > seen:
        raise ValueError()
    if trial['kind'] == 'local' and not _pdd_notice(rule, day, stores, trial['run']):
        raise Manual('六店已核验，未确认原群恢复卡，请核对回执，勿重复补数或发卡')
    return f'六店核验 {total} 条，追评 {seen} 条'


def verify(conn, case, trial, receipt):
    rule = json.loads(case['binding']).get('verification')
    if not rule:
        return '业务回执通过'
    day, run = case['batch'], trial['run']
    jd = rule['kind'] == 'jd'
    label = '京东自营评价' if jd else '拼多多六店评价'
    try:
        report = _report(trial, f'{label}_{day}_核验摘要.json')
        if (not day or report['dt' if jd else 'date'] != day or report['execution_id'] != str(run)
                or receipt.code != ('JD_REVIEWS_VERIFIED' if jd else 'PDD_REVIEWS_VERIFIED')):
            raise ValueError()
        total, inserted, updated, skipped = _counts(report, 'source_rows' if jd else 'total',
                                                    'inserted', 'updated', 'skipped')
        if total != inserted + updated + skipped:
            raise ValueError()
        if jd:
            verified, = _counts(report, 'verified_rows')
            if (not total - skipped <= verified <= total or (total and not verified)
                    or not report['database_audit'] or not report['excel_sha256']):
                raise ValueError()
            summary = f'京东导出 {total} 条，回查 {verified} 条'
        else:
            summary = _pdd(rule, trial, day, report, total)
        if trial['kind'] == 'remote':
            warnings = conn.execute("""SELECT payload_json FROM remote_events
                WHERE run_id=? AND payload_json LIKE '%飞书%'""", (run,))
            messages = [str(json.loads(row[0]).get('text', '')) for row in warnings]
        else:
            messages = conn.execute('SELECT stdout,stderr FROM executions WHERE id=?', (run,)).fetchone()
        if any('飞书群通知未确认' in (line or '') for line in messages):
            raise Manual('业务已核验，原群通知未确认，勿重复补数或发卡')
        return f'{day} {summary}，新增 {inserted} 条'
    except Manual:
        raise
    except Exception:
        raise Manual('原机核验摘要缺失或与业务日期、执行记录、店铺、入库数量不符，未启用新版') from None
