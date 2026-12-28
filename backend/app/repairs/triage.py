"""One preliminary assessment for Python and ShadowBot. No model calls or task changes here."""
from datetime import timedelta
import re
from typing import NamedTuple

from ..services import failure_reason

# Text only routes a case to a person. It cannot change a task's enabled flag.
_MANUAL = re.compile(
    r'封禁|封号|(?:账号|帐号|账户).{0,8}(?:冻结|被封|停用|禁用|受限)|验证码|扫码登录|重新登录|未登录|需要登录|'
    r'登录.{0,5}(?:失效|过期|失败)|等待审批|需.{0,3}审批|限流|请求过于频繁|'
    r'captcha|(?:login|auth|approval|verification)[ _-]required|(?:login|auth|session)[ _-]expired|'
    r'account[ _-](?:permanently[ _-])?(?:banned|suspended|locked|disabled)|rate[ _-]limit|too many requests|'
    r'\b(?:401|403|429)\b', re.I)


_SECRET = re.compile(r'(?i)cookie|authorization|bearer |token|password|secret|api[_-]?key|密钥|密码|手机号|'
                     r'账号[:：=]|验证码[:：=]|https?://|[\w.+-]+@|[\w-]{28,}|[0-9]{11,}|SPIDERFLY_\w+|[a-z]:[\\/]')


def clean(value):
    return '\n'.join(line.strip()[:300] for line in value.splitlines()[-12:]
                     if line.strip() and not _SECRET.search(line))[-1500:]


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


class Analysis(NamedTuple):
    action: str
    pending: bool
    summary: str


def action_for(item):
    return manual_action(item.get('failure_reason'), item.get('reason'), required=item.get('failure_manual'))


def assess(conn, job, kind="cloud"):
    """Read the same source and execution key as the corresponding details page."""
    item = dict(job)
    failure_reason.attach(conn, [item], kind)
    reason = item.get('failure_reason', '')
    summary = clean(reason) if reason != failure_reason.UNKNOWN else ''
    return Analysis(action_for(item), item.get('failure_pending', False), summary)


class ManualRequired(Exception):
    """The current run evidence requires a person, even if the cached analysis did not."""


def python_run(conn, kind, run):
    sql = ("SELECT status,error AS reason FROM remote_runs WHERE id=?" if kind == "remote" else
           "SELECT status,error_message AS reason FROM executions WHERE id=?")
    row = conn.execute(sql, (run,)).fetchone()
    return assess(conn, dict(row, id=run), kind)
