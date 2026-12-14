"""Static inspection and upload lifecycle. Only synthetic archives and mocked models."""
from contextlib import closing
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

from app import ai_settings, database as db, security
from app.ai_settings import model_request as dispatch_request
from app.main import app
from app.services import task_descriptions as d, write_targets as w
from tests import test_app_api as fixtures
from tests.test_project_import import archive


def bundle(table="events", external=False):
    return archive({
        "daily.py": "from jobs import run\nif __name__ == '__main__': run()\n",
        "jobs.py": "from store import save\ndef run(): save()\ndef dead(): cursor.execute('DELETE FROM public.unused')",
        "store.py": """
from config import pg_connect
from psycopg2 import sql
from psycopg2.extras import execute_values
SCHEMA = 'public'
TABLE = 'TARGET'
class Store:
    def __init__(self, connection, schema=SCHEMA, table=TABLE):
        self.relation=sql.Identifier(schema, table)
    def upsert(self):
        cursor.execute("SELECT * FROM public.source FOR UPDATE")
        statement=sql.SQL("INSERT INTO {} AS target ({}) VALUES %s ON CONFLICT ({}) DO UPDATE SET {}").format(self.relation, columns, keys, values).as_string(conn)
        execute_values(cursor, statement, batch)
def save():
    store=Store(pg_connect())
    store.upsert()
""".replace("TARGET", table),
        "config.py": """import psycopg2
def pg_connect():
    config = read_setting('PG_CONFIG')
    return psycopg2.connect(**config)
""" if external else """import psycopg2
PG_CONFIG={'dbname':'demo','password':'DUMMY_SECRET_DO_NOT_SEND'}
def pg_connect(): return psycopg2.connect(**PG_CONFIG)
""",
        "ignored.py": "c.execute('INSERT INTO public.wrong VALUES(1)')",
        "test_unused.py": "c.execute('INSERT INTO public.test_target VALUES(1)')",
        "template.xlsx": b"NOT_A_REAL_SPREADSHEET",
    })


def answer(text='采集昨日京东自营评价', ids=(1,)):
    return dict(choices=[dict(message=dict(content=json.dumps(dict(business=text, table_ids=ids))))])


class DescriptionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ai_settings,'settings',return_value={'key_configured':True}))
        self.model = self.enterContext(patch.object(ai_settings,'model_request',return_value=answer()))

    def test_cross_file_upsert_only_and_no_raw_input_to_model(self):
        result = d.analyze(bundle(), 'daily.py', True, '昨日京东自营评价采集 DUMMY_NAME')
        self.assertEqual(result['notice'], '', result)
        self.assertEqual(d.render(result,'daily',{'time':'07:00'}),
                         '每天 7 点采集昨日京东自营评价\n入库表　demo.public.events')
        self.model.assert_called_once()
        args, kwargs = self.model.call_args
        self.assertTrue(kwargs['json_only'])
        self.assertEqual(args[1], [])
        msg = json.dumps(args[0],ensure_ascii=False)
        self.assertEqual(json.loads(args[0][1]['content'])['operations'],
                         [{'id':1,'actions':['INSERT']},{'id':2,'actions':['SELECT']}])
        for word in ('DUMMY', 'demo','events','postgres','execute','config.py','daily.py','template','SELECT *','public.source'):
            self.assertNotIn(word, msg)

    def test_external_database_preserves_evidence_and_uses_only_matching_documented_writes(self):
        from app.services import watch_projects
        archive = bundle(external=True)
        result = d.table_preview(archive, 'daily.py', True)
        self.assertEqual(result, dict(tables=[], candidates=['public.events'], uncertain=True))
        self.model.assert_not_called()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'Project_12_订单sop'
        folder.mkdir()
        doc = folder / 'AGENTS.md'
        doc.write_text('- 涉及表为 demo.public.events、demo.public.source。其他备注。\n'
                       '- 运行时检查调度状态。\n- 独立的开发说明。', encoding='utf8')
        with patch.object(watch_projects, 'projects', return_value=[str(folder)]) as known:
            result = d.analyze(archive, 'daily.py', True, '昨日京东自营评价采集', project_hint='Project_12_订单')
            self.assertEqual(result['tables'], ['demo.public.events'])
            self.assertEqual(result['candidates'], [])
            self.assertIn('AGENTS.md', result['notice'])
            self.assertNotIn('public.events', str(self.model.call_args))
            self.assertNotIn('Project_12', str(self.model.call_args))
            self.assertEqual(watch_projects.task_tables('../' + folder.name), [])
            doc.write_text('入库表：a.public.events、b.public.events', encoding='utf8')
            result = d.analyze(archive, 'daily.py', True, '', use_ai=False, project_hint=str(folder))
            self.assertEqual(result['tables'], [])
            self.assertEqual(result['candidates'], ['public.events'])
            known.return_value.append(str(folder.parent / 'other' / folder.name))
            self.assertEqual(watch_projects.task_tables(folder.name), [])

    def test_copy_targets_and_partial_names_are_not_fabricated(self):
        source = b"import psycopg2\nc.copy_from(buf, 'public.reviews')\nc.execute('UPDATE items SET x=1')"
        result = d.table_preview(source, 'main.py', False)
        self.assertEqual(result['candidates'], ['items', 'public.reviews'])
        self.assertEqual(result['tables'], [])
        self.assertEqual(d.table_preview(b"conn=connect(dbname='demo')\nconn.copy_records_to_table('orders', schema_name='sales', records=data)", 'main.py', False)['tables'], ['demo.sales.orders'])
        self.model.assert_not_called()

    def test_read_only_dynamic_and_multiple_targets(self):
        def scan(s):
            return w.inspect(s.encode(),'main.py',False,'订单同步')
        result=scan("c.execute('SELECT * FROM public.data FOR UPDATE')\nprint('INSERT INTO public.foo')")
        self.assertEqual(result['tables'], [])
        self.assertFalse(result['uncertain'])
        result=scan("c.execute(f'insert into public.{suffix} values (1)')")
        self.assertEqual(result['tables'], [])
        self.assertTrue(result['uncertain'])
        result=scan("db=connect(dbname='demo')\nc.execute('CREATE TEMP TABLE scratch(x integer)')\n"
                    "c.execute('INSERT INTO scratch VALUES (1)')\nc.execute('UPDATE public.a SET x=1')\n"
                    "c.execute('INSERT INTO public.b SELECT * FROM public.c')\nc.execute('DELETE FROM public.a')")
        self.assertEqual(result['tables'], ['demo.public.a','demo.public.b'])
        self.assertFalse(result['uncertain'])
        self.assertEqual(scan("x=connect(database='sales')\ndf.to_sql('orders', x)")['tables'], ['sales.orders'])
        self.assertEqual(scan("import pymysql\nx=pymysql.connect(database='sales')\nx.execute('INSERT INTO sales.orders VALUES(1)')")['tables'],['sales.orders'])
        self.assertTrue(scan("import psycopg2\nx=psycopg2.connect(dbname='demo')\nx.execute('INSERT INTO unknown VALUES(1)')")['uncertain'])
        result=scan("x=connect(dbname='a')\ny=connect(dbname='b')\nc.execute('INSERT INTO public.x VALUES (1)')")
        self.assertTrue(result['uncertain'])
        self.assertEqual(result['tables'], [])

    def test_json_transport_is_tool_free_and_bounded(self):
        with patch.object(ai_settings, 'api_key', return_value='SYNTHETIC'), patch.object(ai_settings.requests,'Session') as session:
            client = session.return_value.__enter__.return_value
            client.post.return_value.status_code = 200
            client.post.return_value.json.return_value = answer()
            dispatch_request([], [], {'model':'demo'}, remaining=450, json_only=True)
            params = client.post.call_args.kwargs
            self.assertFalse(client.trust_env)
            self.assertFalse(params['allow_redirects'])
            self.assertEqual(params['json']['response_format'],{'type':'json_object'})
            self.assertNotIn('tools',params['json'])
            self.assertEqual(params['timeout'],(3,15))

    def test_invalid_ai_falls_back_without_inventing_tables(self):
        for bad in (answer('采集昨日京东自营评价\n入库表 fake.public.t'),answer('下载无关信息'),
                    answer('采集'+'评价'*17),answer(ids=[7]),{},None):
            self.model.return_value = bad
            result = d.analyze(bundle(),'daily.py',True,'采集昨日京东自营评价')
            self.assertIn('本地',result['notice'])
            self.assertEqual(result['tables'], ['demo.public.events'])
            self.assertEqual(result['business'],'采集昨日京东自营评价')
        self.model.side_effect=TimeoutError('sensitive-error')
        fallback = d.analyze(b'print("no writes")','download.py',False,'下载报表')
        self.assertNotIn('sensitive-error',str(fallback))
        self.assertEqual(d.render(fallback,'manual',{}),'手动下载报表\n入库表')

    def test_schedule_is_local_and_stable(self):
        for kind,config,expected in [('daily',dict(time='09:15'),'每天 9 点 15 分'),
                ('weekly',dict(weekdays=[1,5],time='07:00'),'每周一、五 7 点'),
                ('monthly',dict(day='last',time='08:00'),'每月最后一天 8 点'),
                ('interval',dict(value=20,unit='minutes'),'每 20 分钟'),
                ('cron',dict(expression='0 9 * * *'),'按计划 0 9 * * * ')]:
            self.assertEqual(d.schedule(kind,config), expected)
        self.model.assert_not_called()


class DescriptionApiTests(unittest.TestCase):
    def setUp(self):
        fix = self.enterContext(fixtures.ManagedAppApiTests().fixture())
        cookie = security.create_session(fix['user']['id'])[0]
        self.client = self.enterContext(closing(TestClient(app, cookies={security.SESSION_COOKIE_NAME:cookie})))
        self.enterContext(patch.object(ai_settings,'settings',return_value={'key_configured':True}))
        self.model=self.enterContext(patch.object(ai_settings,'model_request',return_value=answer()))

    def test_structured_creation_fills_only_blanks_without_second_save(self):
        files={'script':('main.py',b"db=connect(dbname='demo')\nc.execute('INSERT INTO public.events VALUES (1)')")}
        result=self.client.post('/api/apps/analyze-dependencies',data={'preview_tables':'true'},files=files)
        self.assertEqual(result.json()['table_scan']['tables'], ['demo.public.events'])
        self.model.assert_not_called()
        data=dict(name='采集昨日京东自营评价',description='项目目录　Project_30',fill_description='true')
        one=self.client.post('/api/apps',data=data,files=files)
        self.assertEqual(one.status_code,201,one.text)
        self.assertEqual(one.json()['task']['description'],'手动采集昨日京东自营评价\n入库表　demo.public.events\n项目目录　Project_30')
        self.model.assert_called_once()
        two=self.client.post('/api/apps', data=dict(data,name='自定义',description='手写用途\n项目目录　abc'),files=files)
        self.assertEqual(two.json()['task']['description'],'手写用途\n入库表　demo.public.events\n项目目录　abc')
        three=self.client.post('/api/apps', data=dict(data,name='手写',description='自定义说明\n入库表　我填的表'),files=files)
        self.assertEqual(three.json()['task']['description'],'自定义说明\n入库表　我填的表')
        self.model.assert_called_once()
        self.assertEqual(db.fetch_all('SELECT id FROM executions'),[])

    def test_create_reschedule_retry_and_keep_explicit_text(self):
        data=dict(name='采集昨日京东自营评价',trigger_type='daily',trigger_config='{"time":"07:00"}')
        files={'script':('run.py',b"db = connect(dbname='demo')\nc.execute('INSERT INTO public.orders VALUES (1)')")}
        response=self.client.post('/api/apps',data=data,files=files)
        self.assertEqual(response.status_code,201,response.text)
        task=response.json()['task']
        expected='每天 7 点采集昨日京东自营评价\n入库表　demo.public.orders'
        self.assertEqual(task['description'], expected)
        url='/api/tasks/'+str(task['id'])
        changed=self.client.patch(url,json=dict(version=task['version'],trigger_type='daily',trigger_config=dict(time='08:00')))
        self.assertEqual(changed.status_code,200,changed.text)
        revision = changed.json()['version']
        self.assertEqual(changed.json()['description'],expected.replace('7 点','8 点'))
        self.model.assert_called_once()
        stale=self.client.post(url+'/description-preview?version='+str(task['version']))
        self.assertEqual(stale.status_code,409)
        result=self.client.post(url+'/description-preview?version='+str(revision))
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['description'],changed.json()['description'])
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(db.fetch_all('SELECT id FROM executions'),[])
        manual=self.client.post('/api/apps',data=dict(data,name='手写说明',description='原有说明'),files=files)
        self.assertEqual(manual.json()['task']['description'],'原有说明')
        self.assertEqual(self.model.call_count,2)
