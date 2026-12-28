"""Render a private result for a pre-bound recipient. An injected transport owns delivery."""
from dataclasses import dataclass
import re

from .. import database as db


@dataclass(frozen=True)
class Recipient:
    owner: int
    department: str
    label: str
    personal_id: str


_TITLES = {'succeeded': '自动修复成功', 'failed': '自动修复失败', 'human': '需要人工处理'}
_PRIVATE = re.compile(r'[\r\n]|[A-Za-z]:[\\/]|https?://|(?:token|secret|password|密钥|密码)\s*[：:=]', re.I)


def private_sender(recipients, send_private):
    """No fallback to a business group or the application's original notification channel."""
    def send(owner, case_id, event, fields):
        row = db.fetch_one("SELECT asset,department,state FROM repair_cases WHERE id=? AND owner=?",
                           (case_id, owner))
        if not row or row['state'] != event or event not in _TITLES:
            raise ValueError('无可投递的个人结果')
        target = recipients.get(row['asset'])
        if not target or target.owner != owner or target.department != row['department'] or not target.personal_id:
            raise ValueError('个人收件人未绑定或已变更')
        labels = (('错误原因', '处理进度', '需要操作') if event == 'human'
                  else ('错误原因', '修改内容', '处理结果'))
        title = f'{target.department} · {target.label} · {_TITLES[event]}'
        if set(fields) != set(labels) or any(
                not isinstance(text, str) or not text.strip() or len(text) > 220 or _PRIVATE.search(text)
                for text in (title, *fields.values())):
            raise ValueError('摘要不适合个人通知')
        return send_private(target.personal_id, case_id, title,
                            '\n'.join(f'{label}　{fields[label]}' for label in labels))
    return send
