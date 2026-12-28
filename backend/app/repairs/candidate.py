"""Build a reviewable diff from bounded edits on a frozen, sanitized project snapshot."""
from __future__ import annotations

import ast
import difflib
from hashlib import sha256
import json
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field

from .codex import Proposal


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    path: str = Field(min_length=1, max_length=240)
    before: str = Field(min_length=1, max_length=12000)
    after: str = Field(max_length=12000)


class Draft(Proposal):
    edits: list[Edit] = Field(max_length=12)


def snapshot(root: Path, context: list[str], editable: list[str]):
    """Only explicit, regular UTF-8 files are hashed. Model-supplied paths are never opened."""
    if not editable or 'AGENTS.md' not in context or not root.is_absolute() or not root.is_dir():
        raise ValueError('缺少隔离项目或约束')
    if len(set(s.casefold() for s in context + editable)) != len(context + editable):
        raise ValueError('文件登记冲突')
    files = {}
    for name in sorted(context + editable):
        if (not re.fullmatch(r'[\w.()/ -]{1,240}', name)
                or any(not x or x.startswith('.') or x.endswith((' ','.')) for x in name.split('/'))):
            raise ValueError('文件路径不适用')
        path = root / name
        if (not path.resolve().is_relative_to(root.resolve()) or not path.is_file()
                or path.stat().st_size > 512_000 or path.is_symlink()):
            raise ValueError('隔离文件不适用')
        if name in editable and (path.suffix != '.py' or any(
                part.lower().startswith('test') for part in path.parts[len(root.parts):])):
            raise ValueError('候选仅允许指定的 Python 业务文件')
        files[name] = path.read_bytes().decode('utf-8')
    body = json.dumps([sorted(editable), files], ensure_ascii=False, separators=(',', ':')).encode()
    return sha256(body).hexdigest(), files


def build_diff(files, editable, draft):
    if not draft.edits or draft.action != 'verify':
        raise ValueError('未提交候选')
    changed = {}
    for edit in draft.edits:
        if edit.path not in editable or edit.before == edit.after:
            raise ValueError('候选范围错误')
        source = changed.get(edit.path, files[edit.path])
        if source.count(edit.before) != 1:
            raise ValueError('无法唯一定位待替换的内容')
        changed[edit.path] = source.replace(edit.before, edit.after, 1)
    lines = []
    for path, after in sorted(changed.items()):
        if not after.strip():
            raise ValueError('禁止清空业务文件')
        ast.parse(after, filename=path)
        for line in difflib.unified_diff(files[path].splitlines(True), after.splitlines(True),
                                         fromfile='a/' + path, tofile='b/' + path):
            lines.append(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n')
    patch = ''.join(lines).encode()
    if not patch or len(patch) > 256_000:
        raise ValueError('补丁为空或过大')
    return patch
