"""Conservative, local-only inspection of the selected Python entry and its imports."""
from __future__ import annotations

import ast
from collections import deque
import io
from pathlib import PurePosixPath
import re
from zipfile import ZipFile

from ..project_archive import _members, _root_parts

# Only these public business terms can be transmitted. Never forward raw paths,
# identifiers, SQL, comments, string literals, user text or connection settings.
TERMS = {
    '京东自营': ('京东自营', 'jdzy'), '京东': ('京东', 'jd_', 'jd.'), '天猫': ('天猫', 'tmall'),
    '淘宝': ('淘宝', 'taobao'), '抖音': ('抖音', 'douyin'), '拼多多': ('拼多多', 'pdd_'),
    '唯品会': ('唯品会', 'vipshop'), '小红书': ('小红书', 'xiaohongshu'), '飞书': ('飞书',),
    '商品': ('商品', 'product'), '评价': ('评价', '评论', 'appraise', 'review'),
    '订单': ('订单', 'order'), '明细': ('明细', 'detail'), '库存': ('库存', 'stock', 'inventory'),
    '销售': ('销售', 'sales'), '退款': ('退款', 'refund'), '售后': ('售后', 'after_sale'),
    '发货': ('发货', 'shipment'), '物流': ('物流', 'logistics'), '流量': ('流量', 'traffic'),
    '推广': ('推广', 'promotion'), '广告': ('广告', 'advert'), '费用': ('费用', 'cost'),
    '账单': ('账单', 'bill'), '对账': ('对账', 'reconcile'), '结算': ('结算', 'settlement'),
    '店铺': ('店铺', 'shop'), '客服': ('客服',), '价格': ('价格', 'price'), '财务': ('财务',),
    '日报': ('日报',), '周报': ('周报',), '月报': ('月报',), '报表': ('报表', 'report'),
    '昨日': ('昨日', '昨天', 'yesterday'), '今日': ('今日', '当天', 'today'),
    '采集': ('采集', '抓取', 'crawl', 'scrape', 'collect', 'fetch'), '下载': ('下载', 'download'),
    '导出': ('导出', 'export'), '同步': ('同步', 'sync_'), '更新': ('更新', 'update_'),
    '汇总': ('汇总', 'aggregate'), '核对': ('核对', 'verify'), '生成': ('生成', 'generate'),
    '发送': ('发送', 'send_'), '通知': ('通知', 'notify'), '备份': ('备份', 'backup'),
    '考勤': ('考勤','attendance'), '审批': ('审批','approval'), '采购': ('采购','purchase'),
    '供应商': ('供应商','supplier'), '出库': ('出库','outbound'), '入库单': ('入库单','inbound'),
    '仓库': ('仓库',), '退货': ('退货','return_order'), '利润': ('利润','profit'),
    '成本': ('成本',), '余额': ('余额','balance'), '对公': ('对公',), '活动': ('活动','campaign'),
    '达人': ('达人',), '直播': ('直播','livestream'), '视频': ('视频','video'),
    '会员': ('会员','member'), '客户': ('客户','customer'), '访客': ('访客','visitor'),
    '交易': ('交易','trade'), '支付': ('支付','payment'), '发票': ('发票','invoice'),
    '退单': ('退单',), '异常': ('异常订单',), '数据': ('数据',), '文件': ('文件',),
    '日历': ('日历','calendar'), '监控': ('监控','monitor'), '清理': ('清理','cleanup'),
}
IDENT = r'[A-Za-z_\u4e00-\u9fff][A-Za-z_0-9\u4e00-\u9fff]{0,62}'
WRITE = re.compile(r'\b(?:INSERT\s+(?:IGNORE\s+|OVERWRITE\s+)?INTO|REPLACE\s+INTO|MERGE\s+INTO|'
                   r'UPDATE(?!\s+SET\b)|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?|COPY)\s+', re.I)
SKIP = {'tests', 'test', 'examples', 'samples', 'venv', '.venv', '__pycache__'}
UNKNOWN = '?'


def sources(content, entry, project):
    if not project:
        if len(content) > 2 * 1024**2:
            raise ValueError('文件过大')
        return {'__entry__': content.decode('utf-8-sig')}, '__entry__'
    with ZipFile(io.BytesIO(content)) as z:
        files, directories = _members(z)
        root = _root_parts(files, directories)
        mapping, start, total = {}, None, 0
        for parts, item in files.items():
            if not parts[-1].lower().endswith('.py'):
                continue
            path = parts[len(root):]
            module = '.'.join(PurePosixPath(*path).with_suffix('').parts)
            if '/'.join(parts) == entry:
                start = module
            elif SKIP.intersection(path[:-1]) or parts[-1].startswith('test_'):
                continue
            total += item.file_size
            if total > 8 * 1024**2 or len(mapping) >= 500:
                raise ValueError('项目超出分析范围')
            mapping[module] = z.read(item).decode('utf-8-sig')
        if start not in mapping:
            raise ValueError('找不到入口')
        return mapping, start


def label(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return label(node.value) + '.' + node.attr
    return ''


def literal(node, names, depth=0):
    """Resolve strings only. Never eval, import, interpolate user expressions or read paths."""
    if depth > 8:
        return UNKNOWN
    def get(child):
        return literal(child, names, depth+1)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value[:8192]
    if isinstance(node, (ast.Name, ast.Attribute)):
        return names.get(label(node), UNKNOWN)
    if isinstance(node, ast.JoinedStr):
        return ''.join(get(part.value if isinstance(part, ast.FormattedValue) else part)[:512]
                       for part in node.values[:32])[:8192]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (get(node.left) + get(node.right))[:8192]
    if isinstance(node, ast.Call):
        name = label(node.func).split('.')[-1]
        if name == 'as_string' and isinstance(node.func, ast.Attribute):
            return get(node.func.value)
        if name in ('SQL', 'text') and node.args:
            return get(node.args[0])
        if name == 'Identifier':
            return '.'.join(get(a)[:128] for a in node.args[:3])
        if name == 'format' and isinstance(node.func, ast.Attribute):
            text = get(node.func.value)
            for i, value in enumerate(node.args[:12]):
                text = text.replace('{}', get(value)[:256], 1).replace('{'+str(i)+'}', get(value)[:256], 1)[:8192]
            for kv in node.keywords[:12]:
                if kv.arg:
                    text = text.replace('{'+kv.arg+'}', get(kv.value)[:256], 1)[:8192]
            return text
    return UNKNOWN


def _body_nodes(body, main):
    stack = list(reversed(body))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(n, ast.If):
            test = n.test
            if (isinstance(test, ast.Compare) and label(test.left) == '__name__'
                and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)
                and literal(test.comparators[0], {}) == '__main__'):
                stack.extend(reversed(n.body if main else n.orelse))
                continue
            if isinstance(test, ast.Constant):
                stack.extend(reversed(n.body if test.value else n.orelse))
                continue
        yield n
        stack.extend(reversed(list(ast.iter_child_nodes(n))))


def reachable(files, start):
    """Follow direct Python imports and calls, excluding uncalled functions and foreign main guards."""
    queue, seen, modules = deque([(start, '')]), set(), {}
    nodes, hints, overrides = [], [], set()
    while queue:
        key, fn = queue.popleft()
        if (key, fn) in seen or key not in files:
            continue
        seen.add((key, fn))
        if key not in modules:
            tree = ast.parse(files[key])
            defs, imports = {'': tree.body}, {}
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defs.setdefault(n.name, []).extend(n.body)
                    if n.args.defaults:
                        nodes.append((key, n.name, n))
                elif isinstance(n, ast.ImportFrom):
                    for a in n.names:
                        imports[a.asname or a.name] = (n.module or '', a.name)
                elif isinstance(n, ast.Import):
                    for a in n.names:
                        imports[a.asname or a.name] = (a.name, '')
            modules[key] = defs, imports
            hints.extend([key, (ast.get_docstring(tree) or '')[:300]])
            if fn:
                queue.appendleft((key, ''))
        defs, imports = modules[key]
        def resolve(name):
            base = key.rpartition('.')[0]
            return next((x for x in (base+'.'+name, name, name+'.__init__') if x in files), '')
        for n in _body_nodes(defs.get(fn, ()), key == start):
            nodes.append((key, fn, n))
            if len(nodes) > 120000:
                raise ValueError('分析范围过大')
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    mod, member = imports.get(a.asname or a.name, ('', ''))
                    for path in (mod, (mod+'.'+member).strip('.')):
                        if resolve(path):
                            queue.append((resolve(path), ''))
            if isinstance(n, ast.Call):
                name = label(n.func)
                hints.append(name)
                head, tail = name.split('.')[0], name.split('.')[-1]
                for arg in n.keywords:
                    if arg.arg:
                        overrides.add(('__init__' if tail[:1].isupper() else tail, arg.arg))
                if head in imports:
                    mod, member = imports[head]
                    target = resolve(mod)
                    if head != tail and member:
                        target = resolve((mod+'.'+member).strip('.')) or target
                    if target:
                        queue.append((target, member if head == tail and member else tail))
                if tail in defs and tail:
                    queue.append((key, tail))
                elif tail and '.' in name:
                    for owner, (functions, _) in modules.items():
                        if tail in functions:
                            queue.append((owner, tail))
                if tail and tail[0].isupper():
                    for owner, (functions, _) in modules.items():
                        if '__init__' in functions:
                            queue.append((owner, '__init__'))
            elif (key == start and isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub)
                  and isinstance(n.right, ast.Call) and label(n.right.func).endswith('timedelta')
                  and any(k.arg == 'days' and isinstance(k.value, ast.Constant) and k.value.value == 1
                          for k in n.right.keywords)
                  and any(isinstance(x,ast.Call) and label(x.func).endswith(('now','today'))
                          for x in ast.walk(n.left))):
                hints.append('昨日')
            elif isinstance(n, ast.Name):
                hints.append(n.id)
    return nodes, hints, overrides


def inspect(content, entry, project, title, *, declared=None):
    nodes, hints, overrides = reachable(*sources(content, entry, project))
    # Resolve unambiguous constants across modules. Conflicting names stay unknown.
    constants, locals_by_func, databases, writes, temporary = {}, {}, set(), set(), set()
    unknown, pg, mysql = False, False, False
    operations, reads = {}, set()
    def record(table, action):
        writes.add(table)
        operations.setdefault(table, set()).add(action)
    def bind(scope, name, value):
        if name and value != UNKNOWN:
            scope[name] = value if scope.get(name, value) == value else UNKNOWN
    assignments = [(mod,fn,n) for mod,fn,n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign))]
    defaults = [(mod,fn,n) for mod,fn,n in nodes if isinstance(n, (ast.FunctionDef,ast.AsyncFunctionDef))]
    if len(assignments) > 3500:
        raise ValueError('分析范围过大')
    for _ in range(3):
        for mod,fn,n in defaults:
            scope = locals_by_func.setdefault((mod,fn), {})
            for arg, val in zip(reversed(n.args.args), reversed(n.args.defaults)):
                if (fn, arg.arg) in overrides:
                    scope[arg.arg] = UNKNOWN
                else:
                    bind(scope, arg.arg, literal(val, constants))
        for mod, fn, n in assignments:
            local = locals_by_func.setdefault((mod, fn), {})
            for target in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                name = label(target)
                scope = constants if not fn or name.startswith('self.') else local
                value = literal(n.value, constants | local)
                if UNKNOWN not in value or _ == 2:
                    bind(scope, name, value)
    for mod, fn, n in nodes:
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            pg |= any(a.name.startswith(('psycopg', 'asyncpg')) for a in n.names) or (getattr(n, 'module', '') or '').startswith('psycopg')
            mysql |= any(a.name.startswith(('mysql','pymysql')) for a in n.names) or (getattr(n,'module','') or '').startswith(('mysql','pymysql'))
        if not isinstance(n, (ast.Call, ast.Dict, ast.Assign, ast.AnnAssign)):
            continue
        values = constants | locals_by_func.get((mod, fn), {})
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            for var in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                name = label(var)
                value = literal(n.value, values)
                if name.lower() in {'db_name','dbname','database','database_name'}:
                    databases.add(value)
            continue
        if isinstance(n, ast.Dict):
            for k,v in zip(n.keys, n.values):
                if literal(k, values) in ('dbname','database'):
                    databases.add(literal(v, values))
            continue
        name = label(n.func).split('.')[-1]
        if name in ('connect','create_engine','dict'):
            for kv in n.keywords:
                if kv.arg in ('database','dbname'):
                    databases.add(literal(kv.value, values))
            if n.args:
                dsn = literal(n.args[0], values)
                match = re.match(r'^(postgres(?:ql)?|mysql)(?:\+\w+)?://[^/]+/(' + IDENT + r')(?:\?|$)', dsn)
                if match:
                    pg |= match[1].startswith('postgres')
                    mysql |= match[1] == 'mysql'
                    databases.add(match[2])
        if name == 'to_sql':
            opt = {kw.arg: literal(kw.value, values) for kw in n.keywords}
            table = literal(n.args[0], values) if n.args else opt.get('name', UNKNOWN)
            record((opt['schema']+'.' if 'schema' in opt else '') + table, 'TO_SQL')
            continue
        if name in ('copy_from', 'copy_records_to_table'):
            opt = {kw.arg: literal(kw.value, values) for kw in n.keywords}
            idx = 1 if name == 'copy_from' else 0
            key = 'table' if name == 'copy_from' else 'table_name'
            table = literal(n.args[idx], values) if len(n.args) > idx else opt.get(key, UNKNOWN)
            record((opt['schema_name']+'.' if 'schema_name' in opt else '') + table, 'COPY')
            continue
        if name in ('callproc', 'bulk_save_objects', 'bulk_insert_mappings'):
            unknown = True
        if name not in ('execute','executemany','execute_values','execute_batch','executescript','exec_driver_sql','copy_expert','read_sql'):
            continue
        idx = 1 if name in ('execute_values','execute_batch') else 0
        sql = literal(n.args[idx], values) if len(n.args) > idx else UNKNOWN
        sql = re.sub(r"(?s)/\*.*?\*/|--[^\n]*|'(?:''|[^'])*'", ' ', sql).replace('"','').replace('`','')
        if sql.strip().upper().startswith((UNKNOWN, 'CALL ', 'EXEC ', 'EXECUTE ', 'DO ')):
            unknown = True
        if re.match(r'(?i)^\s*(?:select|with)\b', sql):
            reads.update(re.findall(r'(?i)\b(?:FROM|JOIN)\s+([\w.]+)',sql))
        for t in re.findall(r'(?i)\bCREATE\s+(?:TEMPORARY|TEMP)\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.]+)', sql):
            temporary.add(t)
        for m in WRITE.finditer(sql):
            if m.group().strip().upper() == 'UPDATE' and re.search(r'\bFOR\s*$', sql[:m.start()], re.I):
                continue
            if m.group().strip().upper() == 'COPY' and not re.search(r'\bFROM\b', sql[m.end():], re.I):
                continue
            found = re.match(r'('+IDENT+r'(?:\.'+IDENT+r'){0,2})(?=[\s(;]|$)', sql[m.end():])
            if found:
                record(found[1],m.group().split()[0].upper())
            else:
                unknown = True
    db = next(iter(databases)) if len(databases) == 1 else ''
    targets, candidates = {}, []
    for table in sorted(writes - temporary):
        if not re.fullmatch(IDENT+r'(?:\.'+IDENT+r'){0,2}', table):
            unknown = True
            continue
        if (pg and mysql) or (mysql and table.count('.') == 2):
            unknown = True
            continue
        if table.count('.') == 2 or (mysql and table.count('.') == 1):
            target = table
        elif re.fullmatch(IDENT, db) and (not pg or '.' in table):
            target = db+'.'+table
        else:
            # A real write can be visible even when the connection is provided
            # at runtime. Keep the SQL identifier separate from confirmed names.
            candidates.append(table)
            continue
        targets.setdefault(target, set()).update(operations[table])
    documented = []
    if candidates and declared and pg and not mysql and not (databases - {UNKNOWN}):
        # A project can mention read-only tables too. Require a matching
        # schema.table in a write and a unique database in the declaration.
        names = {t for t in declared() if re.fullmatch(IDENT + r'(?:\.' + IDENT + r'){2}', t)}
        for table in candidates.copy():
            matches = [name for name in names if name.endswith('.' + table)]
            if table.count('.') == 1 and len(matches) == 1:
                targets.setdefault(matches[0], set()).update(operations[table])
                documented.append(matches[0])
                candidates.remove(table)
    def words(text):
        text = text.lower()
        return [word for word, variants in TERMS.items() if any(x in text for x in variants)]
    primary = words(title + ' ' + entry)
    secondary = words(' '.join(hints)[:250000] + ' ' + ' '.join(sorted(writes))[:4096])
    evidence = [sorted(targets[t]) for t in sorted(targets)]
    evidence += [['SELECT']] * min(8,len(reads - writes))
    evidence += [['TEMP']] * min(4,len(temporary))
    return dict(primary=primary, secondary=secondary, tables=sorted(targets),
                candidates=candidates, documented=documented,
                operations=evidence, uncertain=bool(unknown or candidates))
