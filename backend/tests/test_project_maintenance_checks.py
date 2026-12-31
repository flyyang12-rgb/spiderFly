"""Exercise public receipts and synthetic artifacts only, without a live business project."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from app import database as db, execution_artifacts, project_packages
from app.repairs import local_admin, project_checks as checks, trials, linked_t3, local_notice
from app.services import execution_queue, host_dispatch
from tests import test_linked_trials as linked

DAY = (datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)).isoformat()
APP = '12345678-1234-4234-8234-123456789abc'


class ReviewMaintenance(TestCase):
    def setUp(self):
        self.flow = linked.LinkedTrial()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.c = self.flow.c
        self.root = db.DATA_DIR/'local'
        self.artifacts = db.DATA_DIR/'executions'/'2'/'artifacts'
        self.enterContext(patch.object(execution_artifacts, 'EXECUTIONS_DIR', db.DATA_DIR/'executions'))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))

    def project(self, kind, *, per_run=False):
        data = BytesIO()
        entry = linked.SOURCE + f'# {kind}_REVIEWS_VERIFIED\n'
        with ZipFile(data, 'w') as package:
            package.writestr('demo.py', entry)
            if kind == 'JD':
                package.writestr('jd_reviews.py', '# fixture')
            else:
                package.writestr('run_daily.py', '# fixture')
                if per_run:
                    package.writestr('bundled_yingdao/review_notice.py', "source = os.getenv('SPIDERFLY_TRIGGER_SOURCE')")
                shops = [(str(i),f'shop-{i}','unused') for i in range(6)]
                package.writestr('bundled_yingdao/review_daily.py','SHOPS = ' + repr(shops))
                package.writestr('bundled_yingdao/package.json', json.dumps({'uuid':APP}))
        self.flow.digest = sha256(data.getvalue()).hexdigest()
        project_packages.archive_path(self.flow.app,self.flow.digest).write_bytes(data.getvalue())
        db.execute('UPDATE project_packages SET digest=?', (self.flow.digest,))
        db.execute('UPDATE task_code_versions SET source=? WHERE id=1', (entry,))
        self.flow.script.write_bytes(entry.encode())
        (self.c.path/'demo.py').write_bytes(entry.encode())
        if kind == 'JD':
            self.c.remote(digest=self.flow.digest)
            self.c.result(message=DAY + ' 未完成核验')
            linked.local_dispatch.start_one(self.flow.factory)
        else:
            with patch.object(linked.local_dispatch.local_guard, 'screen', return_value=(DAY,'未完成核验')):
                self.flow.local()
        self.flow.prepare(entry.replace('11','12'))
        self.flow.verify('remote' if kind=='JD' else 'local')

    def pdd(self, bad=None, *, per_run=False):
        self.project('PDD', per_run=per_run)
        self.assertEqual(execution_queue._claim_next_execution(),2)
        self.artifacts.mkdir(parents=True)
        stores = [dict(shop_id=str(i),shop_name=f'shop-{i}', count=n, total=n, status='complete')
                  for i,n in enumerate([0,26,2,12,330,0])]
        report = dict(date=DAY,execution_id='2',total=370,inserted=2,updated=0,skipped=368,
                      append_seen=5,append_updated=0,append_inserted=0)
        folder = self.root/'SpiderFlyApps'/'pdd_reviews'/'notice_receipts'/APP
        folder.mkdir(parents=True)
        event = ['verified',[[s['shop_name'],s['count'],''] for s in stores],'']
        digest = sha256(json.dumps(event,ensure_ascii=False).encode()).hexdigest()
        (folder/(DAY+'.json')).write_text(json.dumps(dict(event=digest,state='sending' if bad=='card' else 'sent')))
        if per_run:
            run_folder = folder / 'maintenance' / ('1' if bad == 'old_card' else '2')
            run_folder.mkdir(parents=True)
            (run_folder/(DAY+'.json')).write_text(json.dumps(dict(event=digest, state='sent')))
        if bad == 'missing':
            stores[0]['status'] = 'failed'
        if bad == 'duplicate':
            stores[5] = stores[0]
        if bad == 'count':
            report['inserted'] = 0
        if bad == 'day':
            report['date'] = '2001-01-01'
        batch = dict(date=DAY,run_id='collection',stores=stores[::-1])
        folder = self.artifacts/f'拼多多评价_{DAY}'
        folder.mkdir()
        (folder/f'summary_{DAY}.json').write_text(json.dumps(batch))
        (self.artifacts/f'拼多多六店评价_{DAY}_核验摘要.json').write_text(json.dumps(report))
        db.execute("""UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0,
                   business_outcome='success',result_source='result_json',result_code='PDD_REVIEWS_VERIFIED',
                   result_message=? WHERE id=2""", (db.utc_now(),db.utc_now(),DAY+' 采集完成'))
        trials.advance()
        self.assert_final(bad)

    def assert_final(self, bad):
        case = self.flow.case()
        self.assertEqual(case['state'],'human' if bad else 'succeeded', case['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'],
                         1 if bad else 2)
        self.assertEqual(len(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'")),0 if bad else 1)
        if bad:
            self.assertFalse((self.c.path/'docs').exists())
            self.assertFalse(self.c.sent)

    def test_pdd_two_inserted_368_skipped_with_confirmed_zero(self):
        self.pdd()
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')
        self.assertIn('六店核验 370 条',str(self.c.sent))
        self.assertIsNone(local_notice.deliver(self.c.lark))

    def test_pdd_accepts_maintenance_notice_for_this_run(self):
        self.pdd(per_run=True)

    def test_pdd_daily_or_earlier_notice_cannot_confirm_a_new_run(self):
        self.pdd('old_card', per_run=True)
        self.assertIn('原群', self.flow.case()['note'])

    def test_pdd_refuses_unconfirmed_zero(self):
        self.pdd('missing')

    def test_pdd_repeated_shop(self):
        self.pdd('duplicate')

    def test_pdd_wrong_counts(self):
        self.pdd('count')

    def test_pdd_wrong_day(self):
        self.pdd('day')

    def test_pdd_does_not_resend_uncertain_card(self):
        self.pdd('card')
        self.assertIn('原群',self.flow.case()['note'])

    def jd(self,bad=None):
        self.project('JD')
        name = f'京东自营评价_{DAY}_核验摘要.json'
        report = dict(dt=DAY,execution_id='2',source_rows=31,inserted=11,updated=8,skipped=12,
                      verified_rows=18 if bad else 31,excel_sha256='b'*64,database_audit='audit.json')
        content = json.dumps(report).encode()
        host_dispatch.artifact_path(2, name).parent.mkdir(parents=True,exist_ok=True)
        host_dispatch.artifact_path(2, name).write_bytes(content)
        db.execute('INSERT INTO remote_artifacts VALUES(?,?,?,?,?)',
                   (2,name,len(content),sha256(content).hexdigest(),db.utc_now()))
        db.execute("""UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2""",
                   (db.utc_now(),db.utc_now()))
        self.c.result(run=2, outcome_name='success',code='JD_REVIEWS_VERIFIED',message=DAY+' 核验通过')
        trials.advance()
        self.assert_final(bad)

    def test_jd_remote_reads_original_host_artifact(self):
        self.jd()
        self.assertIn('回查 31 条',self.flow.case()['note'])

    def test_jd_inconsistent_readback(self):
        self.jd('readback')

    def test_do_not_write_different_business_day(self):
        binding = {'verification': {'kind':'jd'}}
        checks.verify_day(binding,'2026-12-30','2026-12-31T15:59:00+00:00')
        with self.assertRaises(linked_t3.Manual):
            checks.verify_day(binding,'2026-12-30','2026-12-31T16:01:00+00:00')
