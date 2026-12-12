import io
import json
import unittest
import zipfile

from app import database, maintenance
from app.services import host_dispatch
from tests import test_inline_plans


class DuplicateTasksTests(unittest.TestCase):
    setUp = test_inline_plans.InlinePlanTests.setUp
    upload = test_inline_plans.InlinePlanTests.upload

    def save(self, title, **values):
        return self.upload(name=title, request_id='duplicate-check-' + title,
                           warn_duplicates='true', **values)

    def test_warning_is_read_only_confirm_and_replay_create_only_once(self):
        self.assertEqual(self.save('daily')[0], 201)
        def snapshot():
            return [database.fetch_all('SELECT * FROM ' + table) for table in
                    ('tasks', 'rpa_apps', 'task_code_versions', 'creation_requests', 'executions', 'audit_logs')]
        before = snapshot()
        status, result = self.save('second', filename='renamed.py', source=b"print('synthetic')\r\n")
        self.assertEqual(status, 200, result)
        self.assertEqual(result['duplicate_tasks'], [
            dict(id=before[0][-1]['id'], name='daily', enabled=True)])
        self.assertEqual(snapshot(), before)
        status, saved = self.upload(name='second', request_id='duplicate-check-second')
        self.assertEqual(status, 201, saved)
        self.assertEqual(self.save('second')[1]['task']['id'], saved['task']['id'])
        self.assertEqual(len(self.save('third')[1]['duplicate_tasks']), 2)
        self.assertEqual(self.upload(name='second', request_id='another-request-key', warn_duplicates='true')[0], 409)
        self.assertEqual(len(snapshot()[0]), len(before[0]) + 1)

    def test_two_times_new_code_different_machine_and_archived_tasks(self):
        self.assertEqual(self.save('morning')[0], 201)
        self.assertEqual(self.save('evening', trigger_config='{"time":"18:00"}')[0], 201)
        self.assertEqual(self.save('different', source=b'print(42)')[0], 201)
        self.assertEqual(self.save('manual', trigger_type='manual', trigger_config='{}')[0], 201)
        host_dispatch.init_tables()
        now = database.utc_now()
        host = database.execute("""INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,
            created_at,updated_at) VALUES ('qa','QA-PC','test','approved',?,?)""", (now, now))
        self.assertEqual(self.save('remote', target_host_id=host)[0], 201)
        self.assertEqual([r['name'] for r in self.save('remote2', target_host_id=host)[1]['duplicate_tasks']], ['remote'])
        database.execute("UPDATE tasks SET archived=1 WHERE name='morning'")
        self.assertEqual(self.save('replacement')[0], 201)

    def test_comparison_uses_active_version_instead_of_unpublished_candidate(self):
        task = self.save('active')[1]['task']
        with database.transaction() as conn:
            candidate = maintenance.version(conn, {**task, 'requirements_text': ''}, 'print(99)',
                                            approved=True, kind='upload')
        self.assertEqual(self.save('same')[0], 200)
        database.execute('UPDATE maintenance_policies SET active_version_id=? WHERE task_id=?',
                         (candidate['id'], task['id']))
        self.assertEqual(self.save('same')[0], 201)
        self.assertEqual(self.save('new', source=b'print(99)')[0], 200)

    def test_weekday_order_and_interval_units(self):
        for index, (kind, first, same, different) in enumerate([
            ('weekly', dict(weekdays=[5, 1], time='09:00'), dict(weekdays=[1, 5], time='09:00'),
             dict(weekdays=[1, 5], time='18:00')),
            ('interval', dict(value=60, unit='minutes'), dict(value=1, unit='hours'),
             dict(value=2, unit='hours')),
            ('monthly', dict(day=1, time='08:00'), dict(day=1, time='08:00'), dict(day='last', time='08:00')),
        ]):
            for suffix, config, status in [('first', first, 201), ('same', same, 200), ('different', different, 201)]:
                code, result = self.save(f'{index}-{suffix}', trigger_type=kind,
                                         trigger_config=json.dumps(config), enabled='false')
                self.assertEqual(code, status, result)
                if status == 200:
                    self.assertFalse(result['duplicate_tasks'][0]['enabled'])

    def test_zip_entry_and_contents_ignore_archive_metadata(self):
        def package(value, reverse=False):
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w') as archive:
                files = [('main.py', 'print(1)'), ('other.py', 'print(1)'), ('settings.txt', value)]
                for name, body in (reversed(files) if reverse else files):
                    archive.writestr(name, body)
            return data.getvalue()
        for name, entry, data, status in [
            ('first', 'main.py', package('abc'), 201),
            ('same', 'main.py', package('abc'), 200),
            ('repacked', 'main.py', package('abc', True), 200),
            ('changed', 'main.py', package('xyz'), 201),
            ('entry', 'other.py', package('abc'), 201),
        ]:
            code, result = self.save(name, project_entry=entry, archive=data)
            self.assertEqual(code, status, result)
        self.assertEqual(self.save('standalone', source=b'print(1)')[0], 201)
