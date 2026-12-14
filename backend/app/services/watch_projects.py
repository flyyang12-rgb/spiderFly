"""Read known local Codex project metadata on request. Never execute project code."""
from pathlib import Path
import os
import re

from . import local_automation_sources as sources, write_targets

LABEL = r'(?:涉及(?:的数据|数据)?表|关联(?:数据)?表|入库表|数据表)'
NAME = r'[\w$-]+(?:\.[\w$-]+){0,2}'
NONE = {'无', '不涉及', '不适用', '无需入库', '无入库', '不入库', '无入库操作', '不涉及入库'}


def projects():
    db = sources.source_by_id('codex')['root'] / 'state_5.sqlite'
    result = []
    if not db.is_file():
        return result
    try:
        with sources.readonly(db) as conn:
            query = 'SELECT cwd FROM threads WHERE archived=0 GROUP BY cwd ORDER BY max(updated_at) DESC LIMIT 500'
            for row in conn.execute(query):
                value = str(row[0] or '').removeprefix('\\\\?\\')
                if not re.fullmatch(r'[A-Za-z]:[\\/][^:*?"<>|]+', value):
                    continue
                path = Path(value)
                if path.name and path.is_dir() and str(path) not in result:
                    result.append(str(path))
    except (OSError, sources.SourceError):
        pass
    return result


def documented(text):
    results, incomplete, section, none = [], False, False, False
    for raw in text.splitlines():
        line = raw.strip().replace(chr(96), '').replace('*', '').strip('| ').strip()
        line = re.sub(r'^(?:#+|[-+]|[0-9]+[.、])\s*', '', line)
        # Some project notes use a sentence followed by unrelated prose.
        inline = re.fullmatch(LABEL + r'\s*为\s*([^。]+)(?:。.*)?', line)
        match = inline or re.fullmatch(LABEL + r'(?:(?:\s*[:：|]\s*|\s+)(.*))?', line)
        if match:
            section = not inline
            line = (match.group(1) or '').strip().rstrip('。')
        elif raw.strip().startswith('#') or re.match(r'^[^：:|]+[：:]', line):
            section = False
            continue
        elif not section or not raw.strip().startswith(('-', '+', '*', '|', chr(96))):
            continue
        if not line or re.fullmatch(r'[-: |]+', line):
            continue
        if line.rstrip('。') in NONE:
            none = True
            continue
        if line in ('表名', '库名', '用途') or line.startswith('表名 '):
            continue
        for token in re.split(r'[,，、;；|\s]+', re.sub(r'[（(][^()（）]*[)）]', '', line.split('|')[0])):
            if not token:
                continue
            if re.search('待确认|待核实|未知|暂无|未确认|不确定|^待补', token) or not re.fullmatch(NAME, token):
                incomplete = True
            elif token not in results:
                results.append(token)
    return results, not incomplete and (bool(results) or none)


def task_tables(project):
    """Only a known project may supply database names. Never walk its sources."""
    try:
        value = os.path.normcase(project.rstrip('/\\'))
        if not value or value in ('.', '..'):
            return []
        local = [p for p in projects() if not p.startswith(('\\\\', '//'))]
        if '/' in value or '\\' in value:
            matches = [p for p in local if os.path.normcase(p) == value]
        else:
            matches = [p for p in local if Path(p).name.casefold() == value.casefold()]
            if not matches and re.match(r'(?i)^project_\d+_', value):
                matches = [p for p in local if Path(p).name.casefold() == value.casefold() + 'sop']
        if len(matches) != 1:
            return []
        root = Path(matches[0]).resolve()
        if str(root).startswith('\\\\'):
            return []
        doc = root / 'AGENTS.md'
        if not doc.is_symlink() and doc.is_file() and doc.stat().st_size <= 262144:
            names, complete = documented(doc.read_text('utf-8-sig', errors='ignore'))
            if complete and len(names) <= 100:
                return names
    except (OSError, ValueError, RuntimeError, sources.SourceError):
        pass
    return []


def code_tables(content, file):
    found = set()
    if file.suffix == '.py':
        try:
            facts = write_targets.inspect(content, file.name, False, '')
            found.update(facts['tables'])
        except (SyntaxError, ValueError, UnicodeError, RecursionError):
            pass
    text = content.decode('utf-8-sig', errors='ignore').replace('\\"', '"').replace(chr(96), '')
    text = re.sub(r'(?m)^\s*(?:#|--).*$', '', text)
    constants = dict(re.findall(r'''(?m)^\s*(\w+)\s*=\s*['"](''' + NAME + r''')['"]''', text))
    text = re.sub(r'\{(\w+)\}', lambda m: constants.get(m[1], m[0]), text)
    patterns = [r'''(?i)\b(?:insert\s+(?:ignore\s+)?into|replace\s+into|merge\s+into|delete\s+from|update|copy)\s+["\[]?(''' + NAME + r''')(?=["\]\s(;]|$)''',
                r'''(?i)(?:\.to_sql\(\s*(?:name\s*=\s*)?|["']?(?:table_name|tableName|target_table)["']?\s*[:=]\s*)["'](''' + NAME + r''')["']''']
    for pattern in patterns:
        for table in re.findall(pattern, text):
            if table.lower() != 'set' and not any(v.endswith('.' + table) for v in found):
                found.add(table)
    return sorted(found)


def recognize(project):
    approved = {os.path.normcase(path): path for path in projects()}
    original = approved.get(os.path.normcase(project))
    if not original:
        return None
    root = Path(original).resolve()
    doc = root / 'AGENTS.md'
    tables = []
    if doc.is_file() and not doc.is_symlink() and doc.stat().st_size <= 262144:
        tables, complete = documented(doc.read_text('utf-8-sig', errors='ignore'))
        if complete:
            return {'tables': tables, 'source': 'AGENTS.md', 'partial': False}
    code = root / 'code'
    # A project may map code/ to its ShadowBot application.
    base = code.resolve() if code.is_dir() else root
    if str(base).startswith('\\\\') or not base.name:
        return {'tables': tables, 'source': 'AGENTS.md', 'partial': True}
    remaining, count = 8 * 1024**2, 0
    for directory, directories, files in os.walk(base):
        directories[:] = [d for d in directories if d.lower() not in write_targets.SKIP | {
            'work', 'sop', 'docs', 'node_modules', 'data', 'logs', 'dist', 'build'
        } and not d.startswith('.') and not (Path(directory) / d).is_junction()]
        for filename in files:
            file = Path(directory) / filename
            if file.suffix.lower() not in ('.py', '.sql', '.flow', '.xaml', '.json') or file.is_symlink():
                continue
            if file.name.startswith(('.', 'test_')) or not file.resolve().is_relative_to(base):
                continue
            count += 1
            size = file.stat().st_size
            if size > 2 * 1024**2:
                continue
            remaining -= size
            if remaining < 0 or count > 300:
                return {'tables': tables, 'source': '项目源码', 'partial': True}
            for name in code_tables(file.read_bytes(), file):
                if name not in tables and len(tables) < 100:
                    tables.append(name)
    return {'tables': tables, 'source': '项目源码', 'partial': True}
