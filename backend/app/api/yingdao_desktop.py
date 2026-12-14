"""One-time connectivity check for the visiting Windows desktop. No dispatch or Agent."""
from hashlib import sha256
import hmac
from pathlib import Path
import re
from threading import Lock

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from .. import database as db
from ..services import local_triggers
from ..services.desktop_triggers import Desktop, PORT, address
from ..services.yingdao_read import Unavailable
from .local_automations import viewer

router = APIRouter(prefix='/api/yingdao-lan')
SETUP = Path(__file__).resolve().parents[3] / 'release' / 'yingdao-desktop' / 'SpiderFly-Yingdao.exe'
_lock = Lock()
_checking = set()


def _direct(request):
    return bool(request.client) and not any(h.startswith('x-forwarded-') or h in
        ('x-real-ip','via','forwarded','x-original-for') for h in request.headers)


def _peer(request):
    if not _direct(request) or viewer(request)['can_open_local_apps']:
        return None
    return address(request.client.host)


def source(request):
    peer = _peer(request)
    if peer:
        row = db.fetch_one('SELECT device FROM personal_trigger_desktops WHERE peer=?', (peer,))
        if row:
            return Desktop(peer, row['device'])
    return None


def _installer(request):
    if not _direct(request) or 'origin' in request.headers or 'sec-fetch-site' in request.headers:
        raise HTTPException(403, '仅支持配置工具直连')
    peer = _peer(request)
    token = request.headers.get('x-spiderfly-desktop','')
    if not peer or not re.fullmatch('[a-f0-9]{64}', token):
        raise HTTPException(403, '请在另一台局域网电脑上运行')
    return peer, sha256(token.encode('ascii')).hexdigest()


@router.get('/download')
def download(request: Request):
    if not _direct(request) or not (address(request.client.host) or viewer(request)['can_open_local_apps']):
        raise HTTPException(403,'请使用局域网地址下载')
    if not SETUP.is_file():
        raise HTTPException(404,'本机影刀配置工具尚未生成')
    return FileResponse(SETUP, filename='SpiderFly-Yingdao.exe', media_type='application/octet-stream',
                        headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


@router.get('/info')
def info(request: Request):
    if not _direct(request) or not (address(request.client.host) or viewer(request)['can_open_local_apps']):
        raise HTTPException(403,'请直接连接局域网主控')
    return {'service':'SpiderFly-Yingdao/1', 'peer':request.client.host, 'port':PORT,
            'controller':viewer(request)['can_open_local_apps']}


@router.post('/verify')
def verify(request: Request):
    peer, device = _installer(request)
    proof = request.headers.get('x-spiderfly-account','')
    if not re.fullmatch('[a-f0-9]{64}', proof):
        raise HTTPException(403,'请使用新版配置工具')
    with _lock:
        if peer in _checking or len(_checking) >= 8:
            raise HTTPException(429,'正在核对连接，稍后重试')
        _checking.add(peer)
    try:
        remote = Desktop(peer, device)
        try:
            info = remote.query('auth','current')
            if not info['loggedIn'] or not info['userId']:
                raise Unavailable('请登录影刀')
            token = request.headers['x-spiderfly-desktop'].encode('ascii')
            expected = hmac.new(token, str(info['userId']).encode(), sha256).hexdigest()
            if not hmac.compare_digest(proof, expected):
                raise HTTPException(412,'影刀登录账号与发起验证的电脑不符')
            plans = local_triggers._items(remote.query('console', 'trigger', 'list'))
            local_triggers._plans(plans)
            if remote.query('auth','current') != info:
                raise HTTPException(412,'影刀账号已经变更')
        except (Unavailable,ValueError,TypeError,AttributeError,KeyError):
            raise HTTPException(503,'主控未能核对这台电脑的影刀登录状态和计划') from None
        with db.transaction() as conn:
            existing = conn.execute('SELECT device FROM personal_trigger_desktops WHERE peer=?',(peer,)).fetchone()
            if existing and existing['device'] != device:
                raise HTTPException(409,'当前地址已经有其他电脑登记')
            conn.execute('''INSERT INTO personal_trigger_desktops(peer,device,verified_at) VALUES(?,?,?)
                            ON CONFLICT(device) DO UPDATE SET peer=excluded.peer,verified_at=excluded.verified_at''',
                         (peer,device,db.utc_now()))
        return {'verified':True,'count':len(plans)}
    finally:
        with _lock:
            _checking.discard(peer)


@router.post('/remove')
def remove(request: Request):
    _, device = _installer(request)
    db.execute('DELETE FROM personal_trigger_desktops WHERE device=?',(device,))
    return {'removed':True}
