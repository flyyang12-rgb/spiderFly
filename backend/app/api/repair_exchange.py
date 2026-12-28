"""Machine-only exchange. Verifier and isolated worker have disjoint credentials."""
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import database as db
from ..repairs import dispatch, policy

router = APIRouter(prefix='/api/repair-exchange/{asset}')


def _access(role, *, allow_paused=False):
    def authorize(asset: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        try:
            local = ip_address(request.client.host).is_loopback
        except (ValueError, AttributeError):
            local = False
        if ('origin' in request.headers or 'cookie' in request.headers or
            (request.url.scheme != 'https' and (not local or any(
                h.startswith('x-forwarded-') or h in ('forwarded','via','x-real-ip') for h in request.headers)))):
            raise HTTPException(403, '仅支持受信服务连接')
        token = request.headers.get('authorization', '')
        settings = policy.registry()
        route = next((item for item in settings.routes if item.asset == asset), None)
        if (not route or not token.startswith('Bearer ') or len(token) < 39 or
                not compare_digest(sha256(token[7:].encode()).hexdigest(), getattr(route, role + '_hash'))):
            raise HTTPException(403, '未登记的服务身份')
        # A stopped project may still reconcile a launch already accepted by T3.
        if not settings.enabled and not allow_paused:
            raise HTTPException(409, '自动排查已暂停')
        return route
    return authorize


verifier = _access('verifier')
worker = _access('worker')
settle = _access('worker', allow_paused=True)


@router.post('/pending')
def pending(route=Depends(verifier)):
    with db.connection() as conn:
        conn.execute('BEGIN')
        return dispatch.pending(conn, route)


@router.post('/check')
def check(body: dispatch.Evidence, route=Depends(verifier)):
    with db.transaction() as conn:
        return dispatch.report(conn, route, body)


@router.post('/available')
def available(route=Depends(worker)):
    # Cheap idle poll. A positive answer is never a grant.
    with db.connection() as conn:
        ready = conn.execute("""SELECT 1 FROM repair_cases k JOIN repair_approvals a ON a.asset=k.asset
            WHERE k.asset=? AND a.policy=? AND k.state='queued'
            AND NOT EXISTS (SELECT 1 FROM repair_cases x WHERE x.department=k.department
                AND x.state IN ('analyzing','ready','verifying','uncertain')) LIMIT 1""",
            (route.asset, route.fingerprint)).fetchone()
    return {'available': bool(ready)}


@router.post('/claim')
def claim(body: dispatch.Request, route=Depends(worker)):
    with db.transaction() as conn:
        return {'ticket': dispatch.claim(conn, route, body)}


@router.post('/finish')
def finish(body: dispatch.Receipt, route=Depends(settle)):
    with db.transaction() as conn:
        return dispatch.finish(conn, route, body)


@router.post('/decline')
def decline(body: dispatch.Attempt, route=Depends(settle)):
    with db.transaction() as conn:
        return dispatch.decline(conn, route, body)
