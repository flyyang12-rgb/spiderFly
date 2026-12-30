"""One preliminary assessment for Python and ShadowBot. No model calls or task changes here."""
from datetime import timedelta
import re
from typing import NamedTuple

# Text only routes a case to a person. It cannot change a task's enabled flag.
_MANUAL = re.compile(
    r'封禁|封号|(?:账号|帐号|账户).{0,8}(?:冻结|被封|停用|禁用|受限)|验证码|扫码登录|重新登录|未登录|需要登录|'
    r'登录.{0,5}(?:失效|过期|失败)|等待审批|需.{0,3}审批|限流|请求过于频繁|'
    r'captcha|(?:login|auth|approval|verification)[ _-]required|(?:login|auth|session)[ _-]expired|'
    r'account[ _-](?:permanently[ _-])?(?:banned|suspended|locked|disabled)|rate[ _-]limit|too many requests|'
    r'\b(?:401|403|429)\b', re.I)


_SECRET = re.compile(r'(?i)cookie|authorization|bearer |token|password|secret|api[_-]?key|密钥|密码|手机号|'
                     r'账号[:：=]|验证码[:：=]|https?://|[\w.+-]+@|[a-z0-9_-]{28,}|[0-9]{11,}|SPIDERFLY_\w+|[a-z]:[\\/]')
_CODE_VALUE = re.compile(r'(?i)(?:验证码|短信|otp|动态码|校验码).{0,20}\d{4,8}(?!\d|毫秒|ms)|'
                         r'\d{4,8}.{0,16}(?:验证码|动态码|校验码|otp)|^\s*\d{4,8}\s*$')


def clean(value):
    return '\n'.join(line.strip()[:300] for line in value.splitlines()[-12:]
                     if line.strip() and not _SECRET.search(line) and not _CODE_VALUE.search(line))[-1500:]


ANALYSIS_WAIT = timedelta(seconds=90)
_RESOLVED = re.compile(
    r'(?:无需|不需要|不用)(?:人工|手动)?(?:处理|介入|验证|审批|输入验证码|验证码|重新登录)|'
    r'(?:登录|验证|验证码|审批)(?:已)?(?:成功|通过|完成)|已完成(?:登录|验证|审批)|'
    r'登录(?:按钮|控件|元素|页面)(?=.{0,5}(?:定位|选择器|解析))|'
    r'第\s*【?\d+】?\s*(?:行|条指令)')
_HUMAN = re.compile(
    r'(?:人工|手动)(?:介入|处理|操作|确认|核对|补录|补充|登录|验证|授权|审批)|需(?:要)?人工(?:$|[，。 ）])|'
    r'(?:需要?|等待|待|请)(?:用户|本人|管理员|负责人)(?:操作|处理|确认|授权|审批|批准|核对)|'
    r'(?:等待|待|需要?|请先)(?:授权|审核|批准|放行)|审批(?:中|未通过|未完成|被拒绝)|待审批|'
    r'权限不足|未授权|无权访问|访问被拒绝|账号或密码错误|账号异常|会话(?:已)?(?:过期|失效)|'
    r'请先登录|登录态失效|登录受限|店铺身份未核实|安全验证|需要扫码|扫码验证|人脸(?:识别|核验)|滑块验证|'
    r'身份验证未通过|manual[ _-](?:required|action)|approval[ _-]pending', re.I)


def manual_action(*values, required=False):
    """Only fixed instructions may enter a notice. Never copy a log or model reply."""
    for value in values:
        text = _RESOLVED.sub('', (value or '')[-2000:])
        if not (_HUMAN.search(text) or _MANUAL.search(text)):
            continue
        if re.search(r'封禁|被封|冻结|停用|禁用|封号', text):
            return '请核对账号状态'
        if re.search(r'验证码|扫码|滑块|人脸|安全验证', text):
            return '请完成验证'
        if re.search(r'登录|会话', text):
            return '请重新登录'
        if re.search(r'审批|审核|批准', text):
            return '请核对审批进度'
        if re.search(r'授权|权限', text):
            return '请核对权限'
        return '请人工处理'
    return '请人工处理' if required else ''


# Only cloud runs have a separate, read-only T3 step for verification diagnostics.
_TIMEOUT = re.compile(r'超时|超过\s*\d+\s*(?:毫秒|秒|分钟|ms|s\b)|timed?\s*out|TimeoutError', re.I)
_VERIFIED = re.compile(
    r'(?:手机短信|手机|短信|扫码|人脸|滑块|安全)?(?:验证码(?:登录|校验|验证)?|登录|验证)已?(?:成功|通过|完成)|'
    r'已(?:完成|通过)(?:手机|短信|扫码|人脸|安全)?(?:验证码|验证|登录)')
_WAITING_FOR_AUTH = re.compile(
    r'等待[^，。；,\n]{0,12}(?:验证码|短信验证|手机验证|扫码|人脸|滑块)[^，。；,\n]{0,12}超时|'
    r'(?:未能?|没有|没能)(?:完成|通过)?(?:手机|短信|安全|扫码|人脸|滑块)?验证|'
    r'(?:手机|短信|验证码)验证(?:未|没有)(?:成功|通过|完成)')
_LOGIN_NOT_COMPLETED = re.compile(r'(?:等待|未能?|没有|没能)(?:扫码|验证码)?登录(?:成功|完成)')
_LOGIN_CHECK_FAILED = re.compile(r'登录(?:状?态|结果)\s*(?:检测|识别|检查|读取|获取|确认|判断)失败')
_LOGIN_UNCONFIRMED = re.compile(
    r'(?:未能?|没能|没有|无法|不能)(?:确认|核实|判断|确定|识别|检测到|获取到?|读取到?)'
    r'[^，,。；;\n]{0,80}(?:登录(?:状?态|结果|是否成功)|是否(?:已经?|成功)?登录)|'
    r'登录(?:状?态|结果)\s*(?:尚?未能?(?:确认|核实|确定|识别)|无法(?:确认|判断|识别)|未知|不明)')
_LOGIN_INSTRUCTION = re.compile(r'(?:请|需要?)先?(?:执行|进行)?\s*(?:Chrome|浏览器)?\s*(?:重新)?登录', re.I)
_PERSON = re.compile(
    r'(?:本人|用户|人工|手动|管理员)(?:来|去|进行)?(?:输入|填写|提供|接收|确认|登录(?!状?态|结果)|验证|扫码)|'
    r'(?:请|需要?|必须|等待)(?:由|先)?(?:本人|用户|人工|手动|管理员)[^，,。；;\n]{0,20}(?:登录|验证)|'
    r'(?:请|需要?|必须)先?(?:完成|进行)?身份验证|'
    r'(?:请|需要?|必须|等待)(?:先|重新)?(?:输入|填写|提供).{0,6}(?:验证码|动态码)|'
    r'扫码|扫描二维码|扫二维码|人脸|刷脸|拖动滑块|滑块验证|完成拼图|安全验证|'
    r'验证码(?:已)?(?:错误|过期|失效|不正确)|(?:需要?|请完成)(?:手机|短信)?验证(?!码)|请登录')
_CODE_STEP = re.compile(r'验证码|短信|手机验证|动态码|校验码|\botp\b', re.I)
_CODE_ERROR = re.compile(r'(?:未|没有?)(?:收到|接收|等到|找到|出现)|收不到|找不到|不存在|定位失败|加载失败|接收失败|获取失败')


class CloudRoute(NamedTuple):
    action: str = ''
    diagnose: bool = False
    timeout: bool = False
    verified: bool = False
    login_unconfirmed: bool = False

    @property
    def investigate(self):
        return self.timeout or self.diagnose or self.login_unconfirmed


def cloud_route(value):
    """Distinguish a waiting step from an instruction to perform verification."""
    raw = (value or '')[-2000:]
    waiting = _WAITING_FOR_AUTH.search(raw)
    unconfirmed = bool(_LOGIN_UNCONFIRMED.search(raw) or _LOGIN_CHECK_FAILED.search(raw))
    verified = not (waiting or unconfirmed or _LOGIN_NOT_COMPLETED.search(raw)) and bool(_VERIFIED.search(raw))
    text = raw if waiting else _RESOLVED.sub('', _VERIFIED.sub('', raw) if verified else raw)
    timeout = bool(_TIMEOUT.search(text))
    if unconfirmed:
        # A program can name the login step without asking the operator to perform it.
        text = _LOGIN_INSTRUCTION.sub('', _LOGIN_CHECK_FAILED.sub('', text))
    if _PERSON.search(text):
        return CloudRoute(manual_action(text) or '请完成验证')
    diagnose = bool(waiting or (_CODE_STEP.search(text) and (timeout or _CODE_ERROR.search(text))))
    if diagnose:
        # Remove only the code reference. Account, permission and rate limits still win.
        text = _CODE_STEP.sub('', text)
        text = re.sub(r'登录失败[，,：: ]*|登录(?=输入框|控件)', '', text)
    if timeout:
        text = re.sub(r'登录失败(?=[，,：: ]*(?:等待|页面|请求|跳转|超时))', '', text)
    action = manual_action(text)
    if action:
        return CloudRoute(action)
    return CloudRoute(diagnose=diagnose, timeout=timeout, verified=verified, login_unconfirmed=unconfirmed)


def cloud_advice(raw, reason, manual):
    """A model label cannot turn an inconclusive check into a requirement to log in."""
    route = cloud_route(raw)
    if re.fullmatch(r'\s*(?:等待)?超时[。！! ]*', raw or ''):
        return None, False
    if route.verified and not route.diagnose and re.search(r'登录|验证码|短信|扫码|验证失败', reason or ''):
        return None, False
    if route.login_unconfirmed and re.search(r'需.*登录|确认身份|验证身份|身份验证|登录已失效', reason or ''):
        return None, False
    if route.investigate:
        hint = cloud_route(reason)
        if hint.action or (hint.diagnose and not route.diagnose):
            return None, False
        return reason, False
    return reason, manual


def cloud_action(item):
    raw = cloud_route(item.get('reason'))
    if raw.action or raw.investigate:
        return raw.action
    return cloud_route(item.get('failure_reason')).action or ('请人工处理' if item.get('failure_manual') else '')


def cloud_phase(reasons, lines):
    """Use the latest attempt, including verification messages outside the error excerpt."""
    diagnose = False
    for value in reasons:
        route = cloud_route(value)
        if route.action:
            raise ManualRequired(route.action)
        diagnose |= route.diagnose
    verified = False
    for line in lines:  # ShadowBot returns newest first.
        text = line['text']
        route = cloud_route(text)
        if verified and (route.diagnose or route.action in ('请完成验证', '请重新登录')):
            continue
        if route.action:
            raise ManualRequired(route.action)
        diagnose |= route.diagnose
        verified |= route.verified
    return 'diagnose' if diagnose else 'repair'


class Analysis(NamedTuple):
    action: str
    pending: bool
    summary: str


def action_for(item):
    return manual_action(item.get('failure_reason'), item.get('reason'), required=item.get('failure_manual'))


def assess(conn, job, kind="cloud"):
    """Read the same source and execution key as the corresponding details page."""
    from ..services import failure_reason
    item = dict(job)
    failure_reason.attach(conn, [item], kind)
    reason = item.get('failure_reason', '')
    summary = clean(reason) if reason != failure_reason.UNKNOWN else ''
    action = cloud_action(item) if kind == 'cloud' else action_for(item)
    return Analysis(action, item.get('failure_pending', False), summary)


class ManualRequired(Exception):
    """The current run evidence requires a person, even if the cached analysis did not."""


def python_run(conn, kind, run):
    sql = ("SELECT status,error AS reason FROM remote_runs WHERE id=?" if kind == "remote" else
           "SELECT status,error_message AS reason FROM executions WHERE id=?")
    row = conn.execute(sql, (run,)).fetchone()
    return assess(conn, dict(row, id=run), kind)
