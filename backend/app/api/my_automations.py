"""Private follows do not require the visiting computer to have an Agent."""
import json
from pathlib import PureWindowsPath
from uuid import UUID
from typing import Literal

from ..services import failure_reason
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .. import database as db
from ..security import ready_user
from ..services import local_triggers, watch_sync, yingdao_notices
from ..services.yingdao_read import Unavailable
from .local_automations import viewer
from . import yingdao_desktop


def owner(request: Request, response: Response, user=Depends(ready_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Vary'] = 'Cookie'
    origin = request.headers.get('origin')
    if origin and origin != f'{request.url.scheme}://{request.url.netloc}':
        raise HTTPException(403, '请在 SpiderFly 页面中操作')
    if request.method == 'POST' and (not origin or request.headers.get('content-type', '').split(';')[0] != 'application/json'):
        raise HTTPException(403, '请在 SpiderFly 页面中操作')
    return user


router = APIRouter(prefix='/api/my-automations', dependencies=[Depends(owner)])


def read(fn):
    try:
        return fn()
    except Unavailable as err:
        raise HTTPException(503, str(err)) from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, '读取失败，请检查个人连接或项目目录') from None


class Fields(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Credentials(Fields):
    key: SecretStr
    secret: SecretStr


class Project(Fields):
    project: str = Field(max_length=500)


class Watch(Project):
    origin: Literal['cloud', 'personal'] = 'cloud'
    selection: str = Field(default='', max_length=64)
    app_uuid: UUID
    name: str = Field(min_length=1, max_length=200)
    tables: list[str] = Field(default_factory=list, max_length=100)
    revision: int = Field(default=0, ge=0)


@router.get('')
def overview(request: Request, user=Depends(owner)):
    linked = db.fetch_one('SELECT 1 FROM personal_yingdao WHERE owner=?', (user['id'],))
    local = viewer(request)['can_open_local_apps']
    remote = not local and yingdao_desktop.source(request) is not None
    watches = watch_sync.watch_rows(user['id'])
    yingdao_notices.attach(user['id'], watches)
    return {'connected': bool(linked), 'watches': watches,
            'personal_available': local or remote, 'personal_desktop': remote}


@router.post('/connect')
def connect(body: Credentials, user=Depends(owner)):
    key, secret = (s.get_secret_value().strip() for s in (body.key, body.secret))
    if not key or not secret or max(len(key), len(secret)) > 512:
        raise HTTPException(422, '请填写完整的影刀密钥')
    read(lambda: watch_sync.connect(user['id'], key, secret))
    return {'connected': True}


@router.post('/disconnect')
def disconnect(user=Depends(owner)):
    watch_sync.disconnect(user['id'])
    return {'connected': False}


@router.get('/apps')
def apps(user=Depends(owner)):
    items = read(lambda: watch_sync.connection(user['id'])[1].apps())
    return [{'id': key, 'name': name} for key, name in items.items()]


@router.post('/refresh-plans')
def refresh_plans(body: Fields, user=Depends(owner)):
    return {'refreshed': read(lambda: watch_sync.refresh_plans(user['id']))}


def _desktop(request):
    if viewer(request)['can_open_local_apps']:
        return None
    desktop = yingdao_desktop.source(request)
    if desktop is None:
        raise HTTPException(403, '请先在当前电脑运行影刀一键配置')
    return desktop


@router.get('/personal-apps')
def desktop_apps(request: Request, user=Depends(owner)):
    desktop = _desktop(request)
    scope, directory = read(lambda: local_triggers.current(desktop))
    links = {row['app_uuid']:row for row in db.fetch_all(
        'SELECT * FROM personal_trigger_links WHERE owner=? AND local_scope=?', (user['id'], scope))}
    watches = []
    for key, app in directory.items():
        failure_reason.personal(app)
        link = links.get(key, {})
        watches.append({
            'origin': 'personal', 'id': f'personal-{scope}-{key}', 'selection':scope,
            'app_uuid': key, 'name':app['name'], 'plans':app['plans'], 'latest':app['latest'],
            'synced_at':db.utc_now(), 'failures':0, 'revision':link.get('revision', 0),
            'project':link.get('project',''), 'tables':json.loads(link.get('tables_json','[]'))
        })
    yingdao_notices.attach(user['id'], watches)
    return {'watches':watches}


@router.post('/notices/{origin}/{notice_id}/read')
def read_notice(origin: Literal['cloud', 'personal'], notice_id: str, request: Request, user=Depends(owner)):
    # A user may only mark an item from their own current account and visiting machine.
    watches = (desktop_apps(request, user)['watches'] if origin == 'personal'
               else overview(request, user)['watches'])
    if not any(part.get('latest') and part['latest'].get('notice_id') == notice_id
               for watch in watches for part in (watch, *watch['plans'])):
        raise HTTPException(404, '本次提醒已变化，请刷新')
    return {'read_at': yingdao_notices.mark_read(user['id'], notice_id)}


@router.get('/personal-{scope}-{app:uuid}/jobs/{job}/logs')
def desktop_logs(request: Request, scope: str, app: UUID, job: UUID, cursor: int = Query(0, ge=0, le=2**31-1)):
    desktop = _desktop(request)
    return read(lambda: local_triggers.current_logs(scope, str(app), str(job), cursor, desktop))


def own(watch_id, user):
    row = db.fetch_one('SELECT * FROM automation_watches WHERE owner=? AND id=?', (user['id'], watch_id))
    if not row:
        raise HTTPException(404, '未找到这条关注')
    return row


@router.post('/watches')
def save(request: Request, body: Watch, user=Depends(owner)):
    path = PureWindowsPath(body.project)
    if body.project and (not path.is_absolute() or len(path.drive) != 2 or not path.name or '..' in path.parts
                         or any(v in body.project[2:] for v in ':*?"<>|\n\r\x00')):
        raise HTTPException(422, '请输入本机项目文件夹的完整路径')
    names = list(dict.fromkeys(x.strip() for x in body.tables if x.strip() and x.strip() != '-'))
    if any(len(n) > 180 or '\n' in n for n in names):
        raise HTTPException(422, '请检查数据表名称')
    uid, app = user['id'], str(body.app_uuid)
    project, tables = str(path) if body.project else '', json.dumps(names, ensure_ascii=False)
    if body.origin == 'personal':
        desktop = _desktop(request)
        if not body.selection:
            raise HTTPException(409, '请从当前影刀账号的个人触发器中选择应用')
        scope, directory = read(lambda: local_triggers.directory(body.selection, desktop))
        if app not in directory:
            raise HTTPException(409, '个人触发器已变更，请刷新')
        with db.transaction() as conn:
            if body.revision:
                saved = conn.execute("""UPDATE personal_trigger_links SET project=?,tables_json=?,revision=revision+1
                    WHERE owner=? AND local_scope=? AND app_uuid=? AND revision=?""",
                    (project,tables,uid,scope,app,body.revision))
            else:
                saved = conn.execute("""INSERT OR IGNORE INTO personal_trigger_links
                    (owner,local_scope,app_uuid,project,tables_json) VALUES (?,?,?,?,?)""", (uid,scope,app,project,tables))
            if not saved.rowcount:
                raise HTTPException(409, '项目关联已变更，请刷新后重试')
        return {'id':f'personal-{scope}-{app}'}
    with db.transaction() as conn:
        if body.revision:
            saved = conn.execute("""UPDATE automation_watches SET project=?,tables_json=?,revision=revision+1
                                    WHERE owner=? AND app_uuid=? AND revision=?""",
                                 (project, tables, uid, app, body.revision))
        else:
            saved = conn.execute("""INSERT OR IGNORE INTO automation_watches
                                    (owner,app_uuid,name,project,tables_json) VALUES (?,?,?,?,?)""",
                                 (uid, app, body.name, project, tables))
        if not saved.rowcount:
            raise HTTPException(409, '关注已变更，请刷新后重试' if body.revision else '你已关注这个来源的应用')
        watch_id = conn.execute("SELECT id FROM automation_watches WHERE owner=? AND app_uuid=?", (uid,app)).fetchone()[0]
    watch_sync.refresh(uid)
    return {'id': watch_id}


@router.post('/{watch_id}/remove')
def remove(watch_id: int, user=Depends(owner)):
    with db.transaction() as conn:
        if not conn.execute('DELETE FROM automation_watches WHERE id=? AND owner=?', (watch_id, user['id'])).rowcount:
            raise HTTPException(404, '未找到这条关注')
    return {'removed': True}


@router.get('/{watch_id}/history')
def history(watch_id: int, page: int = Query(1, ge=1, le=10000), user=Depends(owner)):
    own(watch_id, user)
    records = db.fetch_all("""SELECT * FROM automation_jobs WHERE watch_id=?
        ORDER BY coalesce(started,triggered) DESC,triggered DESC,ended DESC,job_uuid DESC LIMIT 31 OFFSET ?""", (watch_id, (page-1)*30))
    with db.connection() as conn:
        failure_reason.attach(conn, records, 'cloud')
    return {'runs': records[:30], 'more': len(records) > 30}


@router.get('/{watch_id}/jobs/{job}/logs')
def logs(watch_id: int, job: UUID, page: int = Query(1, ge=1, le=500), user=Depends(owner)):
    own(watch_id, user)
    sql = """SELECT j.started,j.triggered,j.ended FROM automation_jobs j JOIN automation_watches w ON w.id=j.watch_id
             WHERE w.owner=? AND j.watch_id=? AND j.job_uuid=?"""
    params = (user['id'], watch_id, str(job))
    attempt = db.fetch_one(sql, params)
    if not attempt:
        raise HTTPException(404, '未找到这条记录')
    items = read(lambda: watch_sync.connection(user['id'])[1].logs(str(job), page))
    if db.fetch_one(sql, params) != attempt:
        raise HTTPException(409, '运行已更新，请重新查看日志')
    lines, more = watch_sync.attempt_logs(items, attempt)
    return {'logs': lines, 'more': more, 'scoped': True, 'started': attempt['started'] or attempt['triggered']}
