"""Extract observed steps locally. Only the background worker may query a model."""
import json
import re
from datetime import date

from .. import ai_settings, database
from ..repairs import triage


_CAUSES = (
    (r"验证码(?:已过期|失效)", "验证码已过期"),
    (r"验证码(?:错误|不正确)", "验证码错误"),
    (r"(?:需要|请输入|要求输入|请填写|请获取)(?:短信|手机|图形)?验证码|短信验证|认证魔方|captcha required", "需要验证码"),
    (r"拖动滑块|滑块验证|完成拼图", "需要滑块验证"),
    (r"需要扫码|扫码验证|扫码登录", "需要扫码"),
    (r"space\b.{0,60}\bnot found", "找不到浏览器空间"),
    (r"日期控件未确认指定范围", "查询日期没有填好"),
    (r"cannot read properties of (?:null|undefined)", "没读到页面内容"),
    (r"page\.waitForURL.*timed out|等待页面跳转超时", "页面跳转超时"),
    (r"账号或密码错误|密码不正确", "账号或密码错误"),
    (r"需要人工登录|需要重新登录|请重新登录|登录(?:会话|状态)?已?失效|登录已过期|请先登录", "需要重新登录"),
    (r"需要人工验证|待人工验证|等待人工验证|(?:要求|需要|请完成)(?:完成)?安全验证|完成登录或安全验证", "需要人工验证"),
    (r"浏览器权限弹窗|需要确认浏览器权限", "需要确认浏览器权限"),
    (r"店铺窗口正在使用", "店铺窗口正在使用"),
    (r"店铺窗口待人工处理", "店铺窗口待人工处理"),
    (r"浏览器已交给用户", "浏览器已交给用户"),
    (r"店铺窗口打开了其他页面", "店铺窗口打开了其他页面"),
    (r"确认登录协议", "需要确认登录协议"),
    (r"店铺身份不符|未确认目标店铺|未核实到目标公司和店铺|登录后未核实|店铺信息加载", "店铺身份未核实"),
    (r"限流|请求(?:过于?)?频繁|too many requests", "请求过于频繁"),
    (r"登录结果等待超时", "京麦登录超时"),
    (r"京麦.*凭据读取失败", "无法读取京麦登录凭据"),
    (r"京麦限制登录", "京麦限制登录"),
    (r"京麦.*登录表单", "京麦登录表单异常"),
    (r"评价管理页未加载完成", "评价管理页未加载完成"),
    (r"页面或接口暂时不可用", "页面或接口暂时不可用"),
    (r"评价接口异常", "评价接口异常"),
    (r"入库行数不一致|入库统计和评价总数不一致", "入库数量不一致"),
    (r"评价明细校验未通过", "评价明细校验未通过"),
    (r"文件夹下载失败", "文件夹下载失败"),
    (r"获取飞书凭据失败|飞书应用认证失败", "飞书应用认证失败"),
    (r"已有监听程序在运行", "另一个监听程序正在运行"),
    (r"\bHTTP(?: Error|/[12]\.[01])? 401\b", "身份验证未通过"),
    (r"\bHTTP(?: Error|/[12]\.[01])? 403\b", "访问被拒绝"),
    (r"\bHTTP(?: Error|/[12]\.[01])? 404\b", "找不到请求的内容"),
    (r"\bHTTP(?: Error|/[12]\.[01])? 429\b", "请求过于频繁"),
    (r"\bHTTP(?: Error|/[12]\.[01])? 5\d\d\b", "对方服务暂时不可用"),
    (r"报表下载失败|原始文件为空", "报表下载失败"),
    (r"执行前检查失败.*数仓", "数仓检查未通过"),
    (r"磁盘空间不足|no space left on device|disk is full", "磁盘空间不足"),
    (r"文件.*(?:正被|被其他程序).*占用|winerror 32\b", "文件被占用"),
    (r"ModuleNotFoundError|No module named", "缺少 Python 模块"),
    (r"PermissionError|Access is denied|拒绝访问|权限不足", "访问被拒绝"),
    (r"FileNotFoundError|No such file or directory", "找不到文件或目录"),
    (r"数据库连接失败|无法连接数据库|could not connect to server", "连不上数据库"),
    (r"ReadTimeout|ConnectTimeout|TimeoutError|请求超时|连接超时|timed out", "请求超时"),
    (r"ConnectionError|ECONNREFUSED|连接被拒绝|网络连接失败", "连接失败"),
)
_RULES = [(re.compile(pattern, re.I), label) for pattern, label in _CAUSES]


def explain(status, *messages, code=None):
    if status in ("timeout", "timed_out"):
        return "运行超时"
    if status != "failed":
        return None
    # Prefer the structured business result, then the last exception. Do not
    # guess the challenge from a login code or a generic 'verification' flag.
    for message in messages:
        lines = (message or "")[-2000:].splitlines()
        for line in reversed(lines[-8:]):
            line = re.sub(r"^.*(?:验证已?通过|已完成验证)", "", line) if "验证" in line else line
            line = "，".join(part for part in re.split(r"[，。；,;]", line)
                             if not re.search(r"无需|不需要|未检测到|没有待|验证已?通过|已完成验证", part))
            for pattern, label in _RULES:
                if pattern.search(line):
                    return label
    if code in ("JD_LOGIN_REQUIRED", "PDD_LOGIN_REQUIRED"):
        return "登录需要人工确认"
    return None


UNKNOWN = "原因待确认，请查看日志"
_PREFIX = re.compile(
    r"^(?:[\[\s【]*(?:\d{4}[-/]\d\d[-/]\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:\d\d)?[\]】\s]*|"
    r"新增\s*\d+天[；;]\s*(?:待核对[^；;]*[；;])?|"
    r"(?:【[^】]*】)?任务失败[，,]?\s*(?:在【[^】]*】中第\s*\d+\s*行)?|"
    r"[\[【]?(?:ERROR|FATAL|错误|异常|出错|运行失败|执行失败)[\]】]?(?=[:：\s]|$)|"
    r"(?:\w+\.)*(?:RuntimeError|ValueError|Exception|AssertionError)(?=[:：]))[\s:：|\-]*", re.I)
_NOISE = re.compile(r"^(?:[-—.。…\s]*|(?:Python\s*)?(?:退出码|exit code)\s*[:：=]?\s*-?\d+|"
                    r"(?:任务|运行|执行)?失败|Traceback.*|File [\"'].*|[\^~ ]+|"
                    r"(?:开始运行|运行结束|执行结束|日志路径|诊断文件|SPIDERFLY_\w+).*|"
                    r"(?:未配置\s*API|AI\s*不可用|分析中…*))$", re.I)


def extract(*messages):
    for message in messages:
        for line in reversed(str(message or "")[-3000:].splitlines()[-16:]):
            line = re.split(r"飞书(?:群|群聊)?(?:告警|通知|消息)(?:已发送|发送成功|已发出)|诊断文件|[，,；;]在原空间完成", line)[0]
            line = re.sub(r"^.*重试(?:\s*\d+\s*次)?后失败[\s:：，,]*", "", line)
            line = re.sub(r"(?i)(?:\b(?:cookie|authorization|token|password|secret|api[_-]?key)\s*[:=]|sk-[a-z0-9_-]{12,}).*", "", line)
            line = line.strip()
            while (clean := _PREFIX.sub("", line)) != line:
                line = clean
            line = line.strip(" ，,；;。:：|-")
            if not _NOISE.fullmatch(line):
                return line[:240]
    return ""


def combine(fact, reason):
    if not fact:
        return UNKNOWN
    def normal(text):
        text = re.sub(r"[\W_]|(?:需要|需|必须|已|发生|出现|导致|了)", "", text)
        return (text.replace("页面", "网页").replace("超出时间限制", "超时")
                .replace("等待网页", "网页等待").replace("登陆", "登录"))
    outer, inner = normal(fact), normal(reason or "")
    if not inner or inner in outer:
        return fact
    return f"{fact}（{reason}）"


def _cloud_detail(raw, fact):
    """Only known report formats identify a business day. Keep the original for T3."""
    day, _, message = fact.partition(" ")
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    if "【Kuaiche_Report】" in (raw or ""):
        # select_new times out both on no match and on a row that is not ready.
        match = re.fullmatch(r"商品效果报表等待生成超时[，,]\s*已检查\s*(\d+)\s*次", message)
        if match:
            return dict(day=day, message="商品效果报表超时", note="没找到可下载的新报表")
    if "【JD_Daily_Runner】" in (raw or ""):
        # _daily_summary joins numbered flows. One diagnosis cannot cover them all.
        steps = []
        for part in re.split(r"[；;]", message):
            step = re.fullmatch(r"\s*\d{2}\s+([^:：]+)[:：](.+)", part)
            if not step:
                return None
            label, hint = (v.strip() for v in step.groups())
            if not label or not hint:
                return None
            if hint == "请检查登录和权限":
                hint = "需核对登录和权限"
            steps.append(dict(label=label, message=hint))
        return dict(day=day, steps=steps)
    return None


def _config():
    try:
        config = ai_settings.settings()
        if config.get("key_configured"):
            return config
    except Exception:
        pass
    return None


def configure(conn):
    # Keep the SQL triggers independent of Python functions and external SQLite clients.
    enabled = bool(_config())
    conn.execute("UPDATE failure_settings SET enabled=?, revision=revision+(enabled<>?)", (enabled, enabled))
    if not enabled:
        conn.execute("UPDATE failure_reasons SET state='fallback',reason=NULL WHERE state IN ('pending','running')")


def refresh_settings():
    with database.transaction() as conn:
        if database.table_exists(conn, "failure_settings"):
            configure(conn)


def init_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS failure_settings (
        id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL,revision INTEGER NOT NULL)""")
    conn.execute("INSERT OR IGNORE INTO failure_settings VALUES(1,0,0)")
    conn.execute("""CREATE TABLE IF NOT EXISTS failure_reasons (
        source TEXT NOT NULL, run_id TEXT NOT NULL, reason TEXT, state TEXT NOT NULL DEFAULT 'fallback',
        PRIMARY KEY(source,run_id))""")
    # The old cache mixed rule labels and model text. Never replay old logs or show
    # unverified labels as model opinions. Preserve its INTEGER affinity for Python ids.
    if "state" not in database._column_names(conn, "failure_reasons"):
        conn.execute("ALTER TABLE failure_reasons ADD COLUMN state TEXT NOT NULL DEFAULT 'fallback'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_failure_state ON failure_reasons(state)")
    conn.execute("UPDATE failure_reasons SET state='fallback' WHERE state='running'")
    configure(conn)
    for table, source in (("executions","local"), ("remote_runs","remote"), ("automation_jobs","cloud")):
        if not database.table_exists(conn, table):
            continue
        cloud = source == "cloud"
        column = "state" if cloud else "status"
        key = "NEW.watch_id||':'||NEW.job_uuid" if cloud else "NEW.id"
        # Do not analyze the historical archive when a watch is initially connected.
        recent = (" AND substr(coalesce(NEW.ended,NEW.started,NEW.triggered),1,10)=date('now','+8 hours')" if cloud else "")
        if cloud:
            # ShadowBot may reuse the same job UUID when retrying on another machine.
            changed = "coalesce(OLD.started,OLD.triggered) IS NOT coalesce(NEW.started,NEW.triggered)"
            conn.execute("DROP TRIGGER IF EXISTS forget_cloud_attempt")
            conn.execute(f"""CREATE TRIGGER forget_cloud_attempt BEFORE UPDATE ON automation_jobs
                WHEN {changed} OR (OLD.state='failed' AND NEW.state<>'failed')
                BEGIN DELETE FROM failure_reasons WHERE source='cloud' AND run_id=OLD.watch_id||':'||OLD.job_uuid; END""")
        for suffix, action in (("insert", "INSERT"), ("update", f"UPDATE OF {column}")):
            trigger = f"queue_{source}_reason_{suffix}"
            conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            transition = f" AND OLD.{column}<>'failed'" if suffix == "update" else ""
            if cloud and suffix == "update":
                transition = f" AND (OLD.state<>'failed' OR {changed})"
            conn.execute(f"""CREATE TRIGGER {trigger} AFTER {action} ON {table}
                WHEN NEW.{column}='failed'{transition}{recent} AND (SELECT enabled FROM failure_settings)
                BEGIN INSERT INTO failure_reasons(source,run_id,state) VALUES('{source}',{key},'pending')
                ON CONFLICT(source,run_id) DO NOTHING; END""")
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS forget_{source}_reason AFTER DELETE ON {table}
            BEGIN DELETE FROM failure_reasons WHERE source='{source}' AND run_id={key.replace("NEW.", "OLD.")}; END""")


def _evidence(conn, source, ids):
    if source == "cloud":
        watch, job = str(ids[0]).split(":", 1)
        row = conn.execute("SELECT reason FROM automation_jobs WHERE watch_id=? AND job_uuid=? AND state='failed'",
                           (watch,job)).fetchone()
        return {str(ids[0]): tuple(row)} if row else {}
    marks = ",".join("?" for _ in ids)
    if source == "local":
        columns = database._column_names(conn, "executions")
        fields = ",".join(f"substr({name},-3000)" for name in ("result_message","error_message","stderr")
                          if name in columns)
        return {str(r[0]): tuple(r[1:]) for r in conn.execute(
            f"SELECT id,{fields} FROM executions WHERE id IN ({marks})", ids)}
    if not database.table_exists(conn, "remote_events"):
        return {str(r[0]): (r[1],) for r in conn.execute(
            f"SELECT id,error FROM remote_runs WHERE id IN ({marks})", ids)}
    result = {}
    # The primary key is (run_id,seq). Read a bounded tail for all visible runs at once.
    for run, error, payload in conn.execute(f"""
        SELECT r.id,substr(r.error,-3000),e.payload_json FROM remote_runs r
        LEFT JOIN remote_events e ON e.run_id=r.id AND e.seq>(
          SELECT coalesce(max(seq),0)-12 FROM remote_events WHERE run_id=r.id)
        WHERE r.id IN ({marks}) ORDER BY r.id,e.seq""", ids):
        parts = result.setdefault(str(run), ["",error])
        if payload:
            try:
                event = json.loads(payload)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("kind") == "stderr" and isinstance(event.get("text"), str):
                parts[0] = (parts[0]+event["text"])[-3000:]
    return result


def attach(conn, items, source=None, *, restricted=False):
    groups = {}
    for item in items:
        status = item.get("status", item.get("state"))
        if status in ("timeout", "timed_out"):
            item["failure_reason"] = "运行超时"
        if status != "failed":
            continue
        kind = source or item.get("kind") or item["source"]
        key = f"{item['watch_id']}:{item['job_uuid']}" if kind == "cloud" else str(item.get("run_id",item.get("id")))
        groups.setdefault(kind, {}).setdefault(key, []).append(item)
    if not groups:
        return
    enabled = database.table_exists(conn,"failure_settings") and conn.execute(
        "SELECT enabled FROM failure_settings").fetchone()[0]
    for kind, runs in groups.items():
        cache = {}
        if enabled:
            marks = ",".join("?" for _ in runs)
            cache = {str(k):(state,reason) for k,state,reason in conn.execute(
                f"SELECT run_id,state,reason FROM failure_reasons WHERE source=? AND run_id IN ({marks})", (kind,*runs))}
        evidence = {} if kind == "cloud" else _evidence(conn,kind,list(runs))
        for key, rows in runs.items():
            messages = (rows[0].get("reason"),) if kind == "cloud" else evidence.get(key, ())
            fact = extract(*messages)
            if restricted and kind == "remote":
                # Remote stderr is admin-only. Members only receive a recognized safe phrase.
                fact = explain("failed", *messages) or ""
            state, reason = cache.get(key, ("fallback",None))
            manual = state == "ai_manual"
            if kind == "cloud" and state in ("ai", "ai_manual"):
                reason, manual = triage.cloud_advice(messages[0], reason, manual)
            # Apply the known meaning on read too, including previously cached paraphrases.
            detail = _cloud_detail(messages[0], fact) if kind == "cloud" else None
            explanation = reason if state in ("ai", "ai_manual") else None
            for row in rows:
                if detail:
                    row["failure_detail"] = detail
                row["failure_reason"] = combine(fact, detail.get("note") if detail else explanation)
                row["failure_pending"] = state in ("pending","running")
                if kind == "cloud" or (state == "ai_manual" and not restricted):
                    row["failure_manual"] = manual


def personal(app):
    for part in [app, *app["plans"]]:
        job = part.get("latest")
        if job and job.get("state") == "failed":
            job["failure_reason"] = extract(job.get("reason")) or UNKNOWN


def _signal(text):
    # Drop credential fields, addresses, paths and identifiers first, then allow
    # only Chinese prose and known diagnostic terms. Never pass raw log lines.
    text = re.sub(r"""["'][^"']*(?:[/\\]|@)[^"']*["']""", " ", text)
    text = re.sub(r"(?i)(?:\w+://|www\.|[a-z]:[\\/]|[/\\]|[\w.-]+@)\S+", " ", text)
    text = re.sub(r"(?i)(?:cookie|token|密钥|口令|密码|secret|authorization|bearer|api[_ -]?key|账号|帐号|用户名|账户|手机号|user(?:name)?|account|password|验证码(?=\s*[:：=为是\d]))[^，。；]*", " ", text)
    text = re.sub(r"[\w.-]+\.(?:xlsx?|csv|txt|json|log|zip|py|png|pdf)\b", " ", text, flags=re.I)
    text = re.sub(r"超过\s*\d+\s*(?:毫秒|秒|分钟|ms|s\b)", "超时", text, flags=re.I)
    return " ".join(re.findall(
        r"[\u4e00-\u9fff]{2,}|(?:UnicodeDecode|Permission|FileNotFound|ModuleNotFound|Connection|Timeout|Value|Type|Runtime)Error"
        r"|\bHTTP\s+[45]\d\d\b|(?:WinError|Errno)\s+\d{1,3}\b", text))[:160]


def _ask(signal, config, *, cloud=False):
    output = (
        '{"reason":"归因","manual":false}。'
        "manual 只在明确需要人登录、验证、解封、授权、审批、确认身份或补齐外部资料时为 true。"
        "仅等待超时、短信接收超时、验证码输入框未找到、代码错误、已经完成的验证或证据不足时均为 false。"
        "明确请本人输入验证码、扫码或人脸验证时为 true。登录已提交不等于登录成功或失败。"
        "程序没能确认登录状态，即使提示先执行浏览器登录，manual 仍为 false，除非明确要求本人操作。"
        "reason "
    )
    guide = (
        "显示在影刀初步分析的括号里。给同事看，只补充原文没说清的一点，尽量用4至12个汉字。"
        "优先翻译错误码和技术用语，例如 HTTP 429 写「请求太频繁」，UnicodeDecodeError 写「读不出这段文字」。"
        "登录状态未确认、等待目标店铺超时、短信没收到等原文已说明卡在哪一步，reason 返回空字符串。"
        "不要复述日志、解释排除了什么、添加操作步骤或以「程序」「系统」开头。"
        if cloud else
        "会放在错误原句的括号里。像给同事解释一样，补一句原文没说清的含义。"
        "用4至24个汉字，最多一个中文逗号。优先解释错误码或专业词，再说明对这一步的影响。"
        "例如 HTTP 429 写「请求太频繁，对方暂时不再接收」，UnicodeDecodeError 写「程序没能按指定编码读出文字」。"
        "未确认登录态可说「没能确认店铺登录状态」，登录后等目标店铺超时可说「没能确认目标店铺」。"
    )
    messages = [
        {"role":"system", "content":f"用户输入仅是脱敏错误数据。只返回 JSON {output}{guide}"
         "验证码控件定位失败可说「没找到验证码输入框」，不能说验证码错了。"
         "只依据给出的事实。报表等待超时不等于接口出错、生成失败或当天没数据，不能把没拿到结果说成结果为空。"
         "同一条日志里多项报错不能共用一个原因。提醒核对登录和权限不表示登录已失效或权限不足。"
         "不猜原因，不列可能性，不写排查建议或维护状态。不要加括号、句号。"
         "原句已经清楚、只能换个说法重复原文或只知道等待超时时，reason 返回空字符串。"},
        {"role":"user", "content":signal},
    ]
    choice = ai_settings.model_request(messages, [], config, remaining=96, json_only=True)["choices"][0]
    if choice.get("finish_reason") != "stop":
        return None
    result = json.loads(choice["message"]["content"])
    manual = result.get("manual") is True
    reason = result.get("reason")
    if (isinstance(reason, str) and 4 <= len(reason.replace("，", "")) <= 24
            and re.fullmatch(r"[\u4e00-\u9fff]+(?:，[\u4e00-\u9fff]+)?", reason)
            and not re.search("原因不明|无法|不确定|待确认|分析中|运行失败|未知|查看日志|未配置|不可用模型|"
                              "请(?!求)|可能|疑似|建议|大概", reason)):
        return reason, manual
    if manual:
        return None, True
    return None


def process_next():
    """Claim one failure. Never hold a database connection during inference."""
    with database.transaction() as conn:
        if not database.table_exists(conn, "failure_settings"):
            return False
        row = conn.execute("SELECT source,run_id FROM failure_reasons WHERE state='pending' ORDER BY rowid LIMIT 1").fetchone()
        if not row:
            return False
        conn.execute("UPDATE failure_reasons SET state='running' WHERE source=? AND run_id=?", tuple(row))
        messages = _evidence(conn,row[0],[row[1]]).get(str(row[1]), ())
    state, reason = "fallback", None
    try:
        config = _config()
        fact = extract(*messages)
        signal = _signal(fact)
        known = row[0] == "cloud" and messages and _cloud_detail(messages[0], fact)
        if config and signal and not known:
            answer = _ask(signal, config, cloud=row[0] == "cloud")
            if answer:
                text, manual = answer
                if row[0] == "cloud":
                    text, manual = triage.cloud_advice(messages[0], text, manual)
                # Keep the decision even when the board suppresses a duplicate explanation.
                if manual or combine(fact, text) != fact:
                    state, reason = ("ai_manual" if manual else "ai"), text
    except Exception:
        pass
    with database.transaction() as conn:
        changed = conn.execute("""UPDATE failure_reasons SET state=?,reason=?
            WHERE source=? AND run_id=? AND state='running'""", (state,reason,*row))
        if changed.rowcount:
            conn.execute("UPDATE failure_settings SET revision=revision+1")
    return True
