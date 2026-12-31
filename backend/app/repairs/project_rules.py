"""Read the source computer's current project rules. Keep only fingerprints in the case."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

from .linked_t3 import Manual


GUIDES = {
    'root': 'AGENTS.md',
    '03': '知识库/正文/03_项目AGENTS入口规范.md',
    '06': '知识库/正文/06_SpiderFly的Python任务自动维护.md',
}
_ROOT = re.compile(r'默认知识库根目录为\s*`([^`\r\n]+)`')


def _read(path):
    if (not path.is_file() or path.resolve() != path or path.stat().st_size > 1024 * 1024):
        raise Manual('知识库或项目指引缺失、路径异常或文件过大，请核对')
    raw = path.read_bytes()
    if not raw.decode('utf-8-sig').strip():
        raise Manual('知识库或项目指引为空，请核对')
    return raw


def _global_guide():
    home = Path.home() / '.codex'
    override = home / 'AGENTS.override.md'
    return override if override.exists() and override.stat().st_size else home / 'AGENTS.md'


def snapshot(project):
    """Resolve only the documented global pointer, never infer a vault from the task."""
    try:
        roots = set(_ROOT.findall(_read(_global_guide()).decode('utf-8-sig')))
        if len(roots) != 1 or not (root := Path(roots.pop())).is_absolute():
            raise Manual('请核对全局指引中的默认知识库根目录')
        rules = {key: sha256(_read(root / name)).hexdigest() for key, name in GUIDES.items()}
        rules['project'] = sha256(_read(project / 'AGENTS.md')).hexdigest()
        return rules
    except (OSError, UnicodeError, RuntimeError):
        raise Manual('无法读取知识库 03、06 或项目指引，未自动修复') from None


def instructions():
    paths = '、'.join(GUIDES.values())
    return (
        '修改前从用户主目录 .codex/AGENTS.md（非空 AGENTS.override.md 优先）定位默认知识库。'
        f'只读该库的 {paths}，再读项目 AGENTS.md、相关 SOP 和验收文档，按需补读对应专题。'
        '不要读凭据、复制知识库正文或将本机知识库绝对路径写入项目。'
        '修改前对上述三份知识文件和项目 AGENTS.md 分别计算原文件字节的 SHA-256 小写十六进制值，'
        '按顺序填到回执 read 的 root、03、06、project。无法核对时停止。\n'
        '先核实实际执行入口和源码，只修原项目。保留已有结构、历史 SOP 和未发布改动。'
        '日更与补数共用入口。遵循知识库的简约日志、入库去重和通知约定。'
        '只同步受影响的现行规则和引用。若运行、目录、验收或交付说明受影响，'
        '改完源码后同步项目 AGENTS.md（不超过 15 KB）及对应说明，entry 填 updated。'
        '无需更新时保留原文，entry 填 unchanged。不要把进度、发版历史或敏感信息写入入口。'
        '原始资料只读。禁止改动发布记录、调度和目标表，禁止清理 work/。'
        '由主控在原机核验通过后追加 docs/CHANGELOG.md。\n'
    )


def verify(binding, receipt):
    before = binding['rules']
    if receipt.get('read') != before:
        raise Manual('知识库 03、06 或项目指引的查阅回执不匹配，未重跑')
    project = Path(binding['task']['path'])
    current = snapshot(project)
    if any(current[key] != before[key] for key in GUIDES):
        raise Manual('知识库指引在排错期间已变化，请按当前规范核对')
    changed = current['project'] != before['project']
    if receipt.get('entry') != ('updated' if changed else 'unchanged'):
        raise Manual('项目 AGENTS.md 与入口同步回执不符，未重跑')
    if changed and (not receipt.get('files') or (project / 'AGENTS.md').stat().st_size > 15 * 1024):
        raise Manual('项目入口改动需核对，原版补跑不得改入口，更新后入口须在 15 KB 以内')
    return current['project']
