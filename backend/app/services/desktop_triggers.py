"""Read a verified desktop via its Windows TCP forwarding rule. No arbitrary destinations."""
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address, ip_address, ip_network
import json
from time import monotonic
from urllib.parse import urlencode

from .yingdao_read import Unavailable, identifier

PORT = 42581
LAN = tuple(ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
MAX_BYTES = 4 * 1024 * 1024
OFFLINE = '无法读取本机影刀。请确认影刀已打开并登录，电脑地址变更后请重新运行配置工具。'


def address(value):
    try:
        addr = ip_address(value)
    except ValueError:
        return None
    addr = getattr(addr, 'ipv4_mapped', None) or addr
    if isinstance(addr, IPv4Address) and any(addr in net for net in LAN):
        return str(addr)
    return None


def _route(args):
    # Only these reads can cross the network. Never take paths or hosts from a browser.
    if args == ('auth', 'current'):
        return 'account/current'
    if args == ('console', 'trigger', 'list'):
        return 'triggers?kind=all'
    if (len(args) == 7 and args[:4] == ('console','task','history','--page')
            and args[4].isdecimal() and args[5:] == ('--page-size','100')):
        return 'tasks?' + urlencode({'page':args[4], 'pagesize':100})
    if (len(args) == 8 and args[:3] == ('console','app','--app-type')
            and args[3] in ('developed','subscribed') and args[4] == '--page'
            and args[5].isdecimal() and args[6:] == ('--page-size','100')):
        return 'apps?' + urlencode({'apptype':args[3], 'page':args[5], 'pagesize':100})
    if (len(args) == 9 and args[:4] == ('console','task','logs','--task-id')
            and identifier(args[4]) and args[5] == '--cursor' and args[6].isdecimal()
            and args[7:] == ('--limit','100')):
        return 'tasks/' + identifier(args[4]) + '/logs?' + urlencode({'cursor':args[6], 'limit':100})
    raise Unavailable('不支持此影刀读取操作')


def _fields(obj):
    return {k[:1].lower()+k[1:]:v for k,v in obj.items()}


class Desktop:
    def __init__(self, peer, device):
        self.peer = address(peer)
        if not self.peer:
            raise Unavailable(OFFLINE)
        self.device = device
        self.deadline = monotonic() + 12

    def query(self, *args):
        route = _route(args)
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise Unavailable('读取影刀超时，请稍后刷新')
        # Numeric peer, fixed port, no system proxy, redirects, cookies or user headers.
        conn = HTTPConnection(self.peer, PORT, timeout=min(3.0, remaining))
        try:
            conn.request('GET', '/api/v1/' + route, headers={
                'Accept':'application/json', 'Connection':'close', 'Host':'127.0.0.1:42500'})
            reply = conn.getresponse()
            if reply.status in (401,403):
                raise Unavailable('请先在这台电脑登录影刀客户端')
            if reply.status != 200 or reply.headers.get_content_type() != 'application/json':
                raise Unavailable(OFFLINE)
            body = bytearray()
            while True:
                if monotonic() >= self.deadline:
                    raise Unavailable(OFFLINE)
                part = reply.read1(65536)
                if not part:
                    break
                if len(body) + len(part) > MAX_BYTES:
                    raise Unavailable('影刀单页数据过大，请在本机影刀检查')
                body.extend(part)
            result = json.loads(body, object_hook=_fields)
        except (OSError, HTTPException, ValueError, RecursionError):
            raise Unavailable(OFFLINE) from None
        finally:
            conn.close()
        if not isinstance(result, dict) or result.get('code') != 0 or not isinstance(result.get('data'),dict):
            raise Unavailable(OFFLINE)
        data = result['data']
        if route == 'account/current':
            return {'loggedIn':data.get('loggedIn') is True,'userId':data.get('userId')}
        if route.startswith('tasks?'):
            for row in data.get('items') or []:
                if isinstance(row,dict) and type(row.get('status')) is int:
                    row.setdefault('statusCode',row['status'])
        return data
