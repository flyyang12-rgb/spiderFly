"""Map A's sources to the frozen package and rebuild only the reviewed changes."""
from __future__ import annotations

import ast
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
import io
from pathlib import Path
import os
import re
import shutil
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

from .. import database as db, maintenance, maintenance_runtime, project_archive, project_packages
from . import linked_t3
from .linked_t3 import Manual

MAX_FILE = 2 * 1024 * 1024
SOURCES = ('.py', '.js', '.mjs', '.cjs')


@dataclass
class Snapshot:
    entry: str
    files: dict[str, bytes]
    package: dict | None
    content: bytes | None


def original(binding, case):
    with db.connection() as conn:
        version = conn.execute("""SELECT * FROM task_code_versions
            WHERE task_id=? AND id=? AND approved=1""", (case['task_id'], binding['base_id'])).fetchone()
        package = project_packages.for_task(conn, case['task_id'])
        task = maintenance.task_record(conn, case['task_id'])
        filename = conn.execute('SELECT script_filename FROM rpa_apps WHERE id=?', (task['app_id'],)).fetchone()[0]
        policy = conn.execute('SELECT * FROM maintenance_policies WHERE task_id=?', (case['task_id'],)).fetchone()
    if (not version or not policy or policy['active_version_id'] != version['id']
            or task['requirements_text'] != version['requirements']
            or (package['digest'] if package else version['digest']) != case['baseline']
            or case['baseline'] != binding['baseline']):
        raise Manual('原执行版本、依赖或入口已变化，未重新运行')
    if not package:
        entry = Path(filename or task['app_script_path']).name
        if not entry.lower().endswith('.py') or project_archive._parts(entry) != (entry,):
            raise Manual('单脚本入口文件名无效')
        return Snapshot(entry, {entry: version['source'].encode()}, None, None)
    content = project_packages._verified_content(db.RPA_APPS_DIR, package)
    with ZipFile(io.BytesIO(content)) as archive:
        members, _ = project_archive._members(archive)
        files = {}
        size = 0
        for parts, item in members.items():
            if not parts[-1].lower().endswith(SOURCES) or '__pycache__' in parts:
                continue
            size += item.file_size
            if item.file_size > MAX_FILE or size > 8 * 1024 * 1024:
                raise Manual('项目源码超过维护限制，请核对')
            files['/'.join(parts)] = archive.read(item)
    if (package['entry'] not in files or
            files[package['entry']].decode('utf-8-sig').splitlines() != version['source'].splitlines()):
        raise Manual('项目包入口与已启用版本不一致')
    return Snapshot(package['entry'], files, package, content)


def _read(path):
    if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
            or path.stat().st_size > MAX_FILE):
        raise Manual('源码路径、链接或大小异常')
    return path.read_bytes()


def _workspace_files(project):
    found = {}
    for base, dirs, files in os.walk(project, onerror=_walk_error):
        parent = Path(base)
        dirs[:] = [name for name in dirs if not name.startswith('.') and name.casefold() not in
                   ('data', 'logs', 'docs', 'work', 'venv', 'node_modules', '__pycache__')
                   and (parent/name).resolve() == parent/name]
        for name in files:
            if name.lower().endswith(SOURCES):
                found.setdefault(name.casefold(), []).append(parent / name)
    return found


def _walk_error(exc):
    raise exc


def _matching(project, found, name, published):
    exact = [path for path in (project/name, project/'code'/name) if path.is_file()]
    # Some builders rename their deployment configuration at packaging time.
    # Never patch a same-named development module in its place.
    alias = project/'code'/('spiderfly_' + name)
    if '/' not in name and alias.is_file() and _read(alias) == published:
        exact = [p for p in exact if _read(p) == published] + [alias]
    if exact:
        return exact
    # A basename alone is not evidence for an embedded third-party module.
    return [p for p in found.get(Path(name).name.casefold(), []) if _read(p) == published]


def _backup(case, name):
    root = db.DATA_DIR / 't3-sources' / case['id']
    file = root / (sha256(name.encode()).hexdigest() + '.py')
    if file.resolve() != file:
        raise Manual('维护备份路径异常')
    return file


def _work_snapshot(project: Path) -> list[str] | None:
    work = project / 'work'
    if not work.exists() and not work.is_symlink():
        return []
    if work.is_symlink():
        return None
    try:
        info = work.lstat()
        import stat
        if (work.resolve() != work or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not stat.S_ISDIR(info.st_mode)):
            return None
        return sorted(item.name for item in work.iterdir())
    except OSError:
        return None


def stage(binding, case):
    """Index the actual A project, retaining its pre-edit source separately for conflict checks."""
    snapshot = original(binding, case)
    direct = linked_t3.controller_source(binding['t3_environment'])
    project = Path(binding['task']['path'])
    found = _workspace_files(project)
    mapping = {}
    for name, data in snapshot.files.items():
        matches = _matching(project, found, name, data)
        if len(matches) != 1:
            continue
        path = matches[0]
        before = _read(path)
        local = path.relative_to(project).as_posix()
        if local in mapping:
            raise Manual('多个包内源码指向同一项目文件，请核对')
        mapping[local] = dict(member=name, before=sha256(before).hexdigest(), differs=before != data)
        backup = _backup(case, local)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if backup.exists():
            if _read(backup) != before:
                raise Manual('维护准备期间源码发生变化')
        else:
            with backup.open('xb') as stream:
                stream.write(before)
    if not mapping:
        raise Manual('执行版本在 A 项目内没有可对应的源码')
    if direct:
        from . import remote_t3
        with db.connection() as conn:
            title = remote_t3.format_title(conn, binding['task']['name'], case.get('created'))
        binding.update(entry=snapshot.entry, workspace_files=mapping, title=title,
                       verification={}, work_before=_work_snapshot(project))
        return
    directory = linked_t3.folder(binding, case['id'])
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / 'decision.json').exists():
        raise Manual('已有维护记录，未重复启动')
    binding.update(entry=snapshot.entry, workspace_files=mapping,
                   title=f"修复 {binding['task']['name'][:80]} · {case['id'][:10]}")
    from . import project_checks
    binding['verification'] = project_checks.profile(snapshot)


def _merge(published, before, after):
    """Replay only edits whose exact lines are unchanged in the published source."""
    def lines(data):
        return data.decode('utf-8-sig').replace('\r\n', '\n').splitlines(keepends=True)
    base, local, edited = lines(published), lines(before), lines(after)
    if local == base:
        return after
    stable = SequenceMatcher(None, local, base, autojunk=False).get_matching_blocks()
    edits = SequenceMatcher(None, local, edited, autojunk=False).get_opcodes()
    for tag, start, end, left, right in reversed(edits):
        if tag == 'equal':
            continue
        # A changed region plus the adjacent context must have one exact, stable location.
        lo, hi = max(0, start - 1), min(len(local), end + 1)
        matches = [b - a for a, b, n in stable if n and a <= lo and hi <= a + n]
        if len(matches) != 1:
            raise Manual('本地未发布改动与修复位置重叠，请核对 A 项目和原版')
        shift = matches[0]
        base[start+shift:end+shift] = edited[left:right]
    output = ''.join(base)
    if b'\r\n' in published:
        output = output.replace('\n', '\r\n')
    return output.encode('utf-8-sig' if published.startswith(b'\xef\xbb\xbf') else 'utf-8')


def _javascript(old, new, name, *, direct=False):
    """Parse on stdin. No project code, loaders or startup hooks run on the controller."""
    node = shutil.which('node.exe' if os.name == 'nt' else 'node')
    if not node:
        if direct:
            return
        raise Manual('主控未找到 Node.js，无法检查本次脚本修改')
    if not direct:
        modules = r"""(?:\bfrom\s*|\b(?:import|require)\s*\(?\s*)['"]([^'"]+)['"]"""
        if set(re.findall(modules, new)) != set(re.findall(modules, old)):
            raise Manual('脚本模块依赖已变化，需核对')
        for check in (r'\bthrow\b', r'\bassert\b', r'\bfunction\s+\w+', r'\bawait\b'):
            from collections import Counter
            if Counter(re.findall(check, old)) - Counter(re.findall(check, new)):
                raise Manual('脚本删除了函数、异步调用或校验，请核对')
        if new.count('catch') > old.count('catch') or new.count('process.exit(') > old.count('process.exit('):
            raise Manual('脚本增加了捕获异常或提前退出，请核对')
    module = name.lower().endswith('.mjs') or (name.lower().endswith('.js') and
                                                re.search(r'(?m)^\s*(?:import|export)\b', old))
    check = subprocess.run([node, '--check', '--input-type=' + ('module' if module else 'commonjs')],
                           input=new.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR')},
                           cwd=Path(node).parent, timeout=12, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if check.returncode:
        raise Manual('JavaScript 语法检查未通过')


def _validate(before, after, name, *, direct=False):
    old = before.decode('utf-8-sig')
    new = after.decode('utf-8-sig')
    if old.splitlines() == new.splitlines():
        raise Manual('候选没有实际源码修改')
    if not name.lower().endswith('.py'):
        return _javascript(old, new, name, direct=direct)
    compile(new, name, 'exec')
    if direct:
        return
    if maintenance.declared_contract(old) != maintenance.declared_contract(new):
        raise Manual('修复不能改动原验收声明')
    maintenance_runtime.validate_repair_structure(old, new)
    # Dependencies and the managed environment stay frozen for the trial.
    def imports(source):
        return {ast.dump(node) for node in ast.walk(ast.parse(source)) if isinstance(node, (ast.Import, ast.ImportFrom))}
    if imports(new) != imports(old):
        raise Manual('修复涉及依赖变化，需通过版本更新流程核对')


def build(binding, case):
    direct = linked_t3.controller_source(binding.get('t3_environment'))
    doc = linked_t3.decision(binding, case)
    snapshot = original(binding, case)
    if direct and binding.get('already_published'):
        doc['files'] = []
        doc['action'] = 'retry'
        doc['workspace_sha256'] = {}
        return doc, snapshot.files[snapshot.entry].decode('utf-8-sig'), snapshot.content
    project = Path(binding['task']['path'])
    changed = {}
    modified = set()
    checked = {}
    for local, metadata in binding['workspace_files'].items():
        current = _read(project / local)
        if sha256(current).hexdigest() == metadata['before']:
            continue
        modified.add(local)
        checked[local] = sha256(current).hexdigest()
        name = metadata['member']
        old = _read(_backup(case, local))
        if sha256(old).hexdigest() != metadata['before']:
            raise Manual('维护开始前的备份校验失败')
        try:
            changed[name] = _merge(snapshot.files[name], old, current)
        except Manual:
            if not direct:
                raise
            changed[name] = current
    if direct:
        doc['files'] = sorted(modified)
        doc['action'] = 'repair' if modified else 'retry'
        if linked_t3.agent_id(binding['t3_environment']) and binding.get('agent_action') != doc['action']:
            raise Manual('维护结论与主控项目实际改动不一致，未重跑')
    elif set(doc['files']) != modified:
        raise Manual('A 项目实际修改范围与 T3 回执不同，未重跑')
    doc['workspace_sha256'] = checked
    if not changed:
        if doc.get('action') != 'retry':
            raise Manual('没有核实原版重跑条件')
        return doc, snapshot.files[snapshot.entry].decode('utf-8-sig'), snapshot.content
    for name, data in changed.items():
        _validate(snapshot.files[name], data, name, direct=direct)
    source = changed.get(snapshot.entry, snapshot.files[snapshot.entry]).decode('utf-8-sig')
    archive_bytes = None
    if snapshot.package:
        buffer = io.BytesIO()
        with ZipFile(io.BytesIO(snapshot.content)) as archive, ZipFile(buffer, 'w', ZIP_DEFLATED) as out:
            files, directories = project_archive._members(archive)
            for directory_parts in sorted(directories):
                out.writestr('/'.join(directory_parts) + '/', b'')
            for parts, item in files.items():
                name = '/'.join(parts)
                out.writestr(name, changed[name] if name in changed else archive.read(item))
        archive_bytes = buffer.getvalue()
        info = project_packages.inspect(archive_bytes, snapshot.entry)
        if info['source'].decode('utf-8-sig') != source or info['digest'] == case['baseline']:
            raise Manual('候选项目包校验未通过')
    return doc, source.replace('\r\n', '\n').replace('\r', '\n'), archive_bytes
