"""All cable, browser and ShadowBot peers are simulated in temporary storage."""
from contextlib import ExitStack
from email.message import Message
import io
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from app import main, database as db
from app.api import yingdao_desktop as setup
from app.services import desktop_triggers as transport, local_triggers
from app.security import ready_user


class Response(io.BytesIO):
    def __init__(self, value, status=200):
        super().__init__(json.dumps({'Code':0,'Data':value}).encode())
        self.status = status
        self.headers = Message()
        self.headers['Content-Type'] = 'application/json'


class Desktops(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(db,'DB_PATH',self.root/'demo.db'))
        stack.enter_context(patch.object(db,'DATA_DIR',self.root))
        db.init_db()
        db.init_db()
        for name in ('one','two'):
            db.execute("INSERT INTO users(username,display_name,password_hash,created_at,updated_at) VALUES(?,?,'-','-','-')",(name,name))
        self.user = {'id':1,'role':'operator'}
        stack.enter_context(patch.dict(main.app.dependency_overrides,{ready_user:lambda:self.user}))
        self.a, self.b, self.c = ('192.168.71.' + str(n) for n in (31,32,33))
        self.current = {self.a:'account-one',self.b:'account-two',self.c:'account-one'}
        self.app, self.job = str(uuid4()), str(uuid4())
        apps = [self.app] + [str(uuid4()) for i in range(5)]
        self.plans = {peer:[dict(Id=str(k),Name='日报'+str(k),AppId=apps[k%6],AppName='应用'+str(k%6),
                                 Details={'cron':'0 8 * * *'},Enabled=True) for k in range(n)]
                      for peer,n in ((self.a,9),(self.b,1),(self.c,9))}
        self.sent = []
        self.route = '/api/yingdao-lan/'
        self.base = '/api/my-automations'
        self.url = self.base+'/personal-apps'
        self.client = self.new(self.a)
        self.other = self.new(self.b)
        self.connections = stack.enter_context(patch.object(transport,'HTTPConnection',side_effect=self.fake))
        stack.enter_context(patch.object(local_triggers,'_query',side_effect=AssertionError('never call real desktop')))

    def new(self, ip):
        client = TestClient(main.app,client=(ip,1234))
        self.addCleanup(client.close)
        return client

    def fake(self, ip, port, timeout):
        self.assertEqual(port,42581)
        self.assertIn(ip,self.current)
        self.assertLessEqual(timeout,3)
        outer=self
        class Conn:
            def request(self, method, path, headers):
                outer.assertEqual(method,'GET')
                outer.assertNotIn('Cookie', headers)
                outer.sent.append((ip,path))
                self.path = path
            def getresponse(self):
                if self.path == '/api/v1/account/current':
                    return Response(dict(LoggedIn=bool(outer.current[ip]),UserId=outer.current[ip]))
                if self.path == '/api/v1/triggers?kind=all':
                    return Response(dict(Items=outer.plans[ip]))
                if self.path == '/api/v1/tasks?page=1&pagesize=100':
                    return Response(dict(Page=1,PageSize=100,Items=[dict(TaskId=outer.job,AppId=outer.app,SourceName='日报0',
                                    Status=2,CreateTime='2026-12-12 12:00:00')]))
                if self.path == '/api/v1/tasks/'+outer.job+'/logs?cursor=0&limit=100':
                    return Response(dict(TaskId=outer.job,Lines=[dict(Level='INFO',Message='token=private')]))
                outer.fail(self.path)
            def close(self): pass
        return Conn()

    def configure(self,client,key='a',action='verify',**headers):
        user = 'account-two' if client is self.other else 'account-one'
        proof=hmac.new((key*64).encode(),user.encode(),'sha256').hexdigest()
        headers.setdefault('X-SpiderFly-Account',proof)
        return client.post(self.route+action, headers={'X-SpiderFly-Desktop':key*64,**headers})

    def test_configure_only_current_computer_and_verify_real_list(self):
        self.assertFalse(self.client.get(self.base).json()['personal_available'])
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.configure(self.client,**{'X-SpiderFly-Account':'0'*64}).status_code,412)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.get(self.route+'info').json()['peer'],self.a)
        self.assertEqual(self.configure(self.client).json(),{'verified':True,'count':9})
        self.assertEqual(self.configure(self.client).status_code,200)
        self.assertEqual(self.configure(self.client,'d').status_code,409)
        self.assertTrue(self.client.get(self.base).json()['personal_desktop'])
        self.assertEqual(self.other.get(self.url).status_code,403)
        self.assertEqual(self.configure(self.other,'b').status_code,200)
        rows=self.client.get(self.url).json()['watches']
        self.assertEqual(len(rows),6)
        self.assertEqual(sum(len(r['plans']) for r in rows),9)
        self.assertEqual(rows[0]['latest']['state'],'success')
        self.assertNotIn('account-one',str(rows))
        self.assertEqual(len(self.other.get(self.url).json()['watches']),1)
        self.plans[self.a].pop()
        self.plans[self.a][0]['Enabled']=False
        updated=self.client.get(self.url).json()['watches']
        self.assertEqual(sum(len(r['plans']) for r in updated),8)
        self.assertFalse(updated[0]['plans'][0]['enabled'])
        self.plans[self.a].clear()
        self.assertEqual(self.client.get(self.url).json()['watches'],[])

    def test_signed_out_switched_and_restored(self):
        self.configure(self.client)
        item=self.client.get(self.url).json()['watches'][0]
        form=dict(origin='personal',selection=item['selection'],app_uuid=self.app,name='日报',tables=['测试表'],project='')
        save=lambda:self.client.post(self.base+'/watches',json=form,headers={'Origin':'http://testserver'})
        self.assertEqual(save().status_code,200)
        url=self.base+'/'+item['id']+'/jobs/'+self.job+'/logs'
        logs=self.client.get(url)
        self.assertEqual(logs.status_code,200)
        self.assertNotIn('private',logs.text)
        self.current[self.a]=''
        self.assertEqual(self.client.get(self.url).status_code,503)
        self.assertEqual(self.client.get(url).status_code,503)
        self.assertEqual(save().status_code,503)
        self.current[self.a]='new'
        self.assertEqual(self.client.get(self.url).json()['watches'][0]['tables'],[])
        self.assertNotEqual(self.client.get(url).status_code,200)
        self.current[self.a]='account-one'
        self.assertEqual(self.client.get(self.url).json()['watches'][0]['tables'],['测试表'])
        self.user['id']=2
        self.assertEqual(self.client.get(self.url).json()['watches'][0]['tables'],[])

    def test_no_forwarded_browser_or_public_input(self):
        for header in ('Via','Origin','Forwarded','X-Forwarded-For','X-Real-IP','Sec-Fetch-Site'):
            self.assertEqual(self.configure(self.client,**{header:'bogus'}).status_code,403)
        for ip in ('127.0.0.1','203.0.113.5','::1','169.254.1.1'):
            self.assertEqual(self.configure(self.new(ip)).status_code,403)
        self.assertEqual(self.client.post(self.route+'verify').status_code,403)
        for query in [('launch',),('console','task','logs','--task-id','../','--cursor','1','--limit','100')]:
            with self.assertRaises(transport.Unavailable):
                transport.Desktop(self.a,'id').query(*query)
        self.assertFalse(self.sent)
        self.configure(self.client)
        self.assertEqual(self.client.get(self.url,headers={'X-Forwarded-For':self.b}).status_code,403)

    def test_address_repair_remove_and_failed_verification(self):
        self.configure(self.client)
        third=self.new(self.c)
        old=self.client.get(self.url).json()['watches'][0]['selection']
        self.current[self.c]=''
        self.assertEqual(self.configure(third).status_code,503)
        self.assertEqual(third.get(self.url).status_code,403)
        self.current[self.c]='account-one'
        self.assertEqual(self.configure(third).status_code,200)
        self.assertEqual(third.get(self.url).json()['watches'][0]['selection'],old)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.configure(third,'b','remove')
        self.assertEqual(third.get(self.url).status_code,200)
        self.configure(third,'a','remove')
        self.assertEqual(third.get(self.url).status_code,403)

    def test_disconnected_and_redirect_fail_closed(self):
        self.configure(self.client)
        self.connections.side_effect=OSError('offline')
        self.assertEqual(self.client.get(self.url).status_code,503)
        self.connections.side_effect=None
        self.connections.return_value.getresponse.return_value=Response({},302)
        self.assertEqual(self.client.get(self.url).status_code,503)

    def test_download_only_direct_lan(self):
        file=self.root/'test.exe'
        with patch.object(setup,'SETUP',file):
            self.assertEqual(self.client.get(self.route+'download').status_code,404)
            file.write_bytes(b'test')
            self.assertEqual(self.client.get(self.route+'download').content,b'test')
            self.assertEqual(self.new('203.0.113.4').get(self.route+'download').status_code,403)
