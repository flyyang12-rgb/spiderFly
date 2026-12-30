import unittest
from unittest.mock import patch
from app.services import failure_reason as reasons

from app.services.failure_reason import explain


class FailureReasonTests(unittest.TestCase):
    def test_only_recognised_reasons_are_returned(self):
        for text, expected in [
            ("2026-12-20 待人工处理，Ego 空间 43 需要人工验证；在原空间完成后用 --resume 继续。", "需要人工验证"),
            ("请输入短信验证码，secret", "需要验证码"),
            ("需要滑块验证", "需要滑块验证"),
            ("登录已失效", "需要重新登录"),
            ("space 567 not found", "找不到浏览器空间"),
            ("日期控件未确认指定范围，未提交查询。", "查询日期没有填好"),
            ("TypeError: Cannot read properties of null (reading 'text')", "没读到页面内容"),
            ("无需验证码，账号或密码错误", "账号或密码错误"),
            ("已完成验证，入库行数不一致", "入库数量不一致"),
            ("ModuleNotFoundError: No module named 'private'", "缺少 Python 模块"),
            ("HTTP Error 429: Too Many Requests", "请求过于频繁"),
            ("HTTP/1.1 503 Service Unavailable", "对方服务暂时不可用"),
            ("HTTP 403", "访问被拒绝"),
            ("上次需要验证码，本次验证已通过。", None),
            ("无关内部数据或路径", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(explain("failed", text), expected)
        self.assertIsNone(explain("success", "需要验证码"))
        self.assertIsNone(explain("cancelled", "需要验证码"))
        self.assertEqual(explain("timed_out", "需要验证码"), "运行超时")
        self.assertEqual(explain("failed", None, code="PDD_LOGIN_REQUIRED"), "登录需要人工确认")

    def test_facts(self):
        for raw, expected in [
            ("【】任务失败，在【主流程】中第11行：出错：推广下载中心未刷出报表", "推广下载中心未刷出报表"),
            ("[2026-12-22 09:04:02,121] [ERROR] 点击日期框后 8 秒内未展开日历", "点击日期框后 8 秒内未展开日历"),
            ("新增0天；待核对 20261221；20261221 推广 重试后失败 京麦弹出短信验证码；飞书群告警已发送…", "京麦弹出短信验证码"),
            ("Traceback (most recent call last):\nRuntimeError: 日期框未显示\n飞书群告警已发送", "日期框未显示"),
            ("Python 退出码 1\n飞书群告警已发送", ""),
            ("【】任务失败，在【主流程】中第11行：出错：", ""),
        ]:
            self.assertEqual(reasons.extract(raw), expected)
        self.assertEqual(reasons.combine("", "页面未加载"), reasons.UNKNOWN)
        self.assertEqual(reasons.combine("点击后网页等待超时", "页面等待超时"), "点击后网页等待超时")
        self.assertEqual(reasons.combine("需要登录", "需登录"), "需要登录")

    def test_prompt_privacy_and_validation(self):
        raw = (r'点击日期框后 8 秒内未展开日历；https://example.org/客户?q=不可发送 '
               r'"D:\客户 数据\秘密.xlsx" /home/用户/文件 账号：张三，手机号 13800000000；'
               '验证码=839203 cookie:密文；token=secret；密钥 abc；用户@private.org')
        self.assertEqual(reasons._signal(raw), "点击日期框后 秒内未展开日历")
        with patch.object(reasons.ai_settings, "model_request") as request:
            for text in ("太短", "网页等待超时。", "未配置API", "原因不明", "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸一二三四五",
                         "可能是网络慢", "疑似页面改版", "建议重新登录", "请重新提交请求",
                         "检查一次，检查两次，检查三次", "没有读到数据，"):
                request.return_value = {"choices":[{"finish_reason":"stop","message":{"content":
                    '{"reason":"'+text+'"}'}}]}
                self.assertIsNone(reasons._ask("报表没有刷新", {}))

    def test_short_explanation_describes_the_observed_step(self):
        signal = reasons._signal("等待手机验证码超过120秒")
        self.assertEqual(signal, "等待手机验证码超时")
        with patch.object(reasons.ai_settings, "model_request") as request:
            request.return_value = {"choices":[{"finish_reason":"stop","message":{"content":
                '{"reason":"程序没等到验证码","manual":false}'}}]}
            self.assertEqual(reasons._ask(signal, {}), ("程序没等到验证码", False))
            prompt = request.call_args.args[0][0]["content"]
            for phrase in ("4至24个汉字", "同事", "不能把没拿到结果说成结果为空", "没能确认目标店铺", "没找到验证码输入框",
                           "没能确认店铺登录状态", "manual 仍为 false", "空字符串"):
                self.assertIn(phrase, prompt)
        fact = "商智登录已提交，等待目标自营店超时"
        self.assertEqual(reasons.combine(fact, "没能确认目标店铺"), fact + "（没能确认目标店铺）")
        self.assertEqual(reasons.combine("等待超时", ""), "等待超时")

    def test_explanation_can_translate_a_code_in_one_sentence(self):
        reason = "请求太频繁，对方暂时不再接收"
        with patch.object(reasons.ai_settings, "model_request") as request:
            request.return_value = {"choices": [{"finish_reason": "stop", "message": {
                "content": '{"reason":"' + reason + '","manual":false}'}}]}
            self.assertEqual(reasons._ask("HTTP 429", {}), (reason, False))

    def test_cloud_explanation_only_adds_information(self):
        with patch.object(reasons.ai_settings, "model_request") as request:
            request.return_value = {"choices": [{"finish_reason": "stop", "message": {
                "content": '{"reason":"请求太频繁","manual":false}'}}]}
            self.assertEqual(reasons._ask("HTTP 429", {}, cloud=True), ("请求太频繁", False))
            prompt = request.call_args.args[0][0]["content"]
            self.assertIn("4至12个汉字", prompt)
            self.assertNotIn("没能确认店铺登录状态", prompt)
            request.return_value["choices"][0]["message"]["content"] = '{"reason":"","manual":true}'
            self.assertEqual(reasons._ask("请本人扫码", {}, cloud=True), (None, True))

    def test_report_wait_uses_observed_step_even_with_old_ai_cache(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE failure_settings(enabled)")
        conn.execute("INSERT INTO failure_settings VALUES(1)")
        conn.execute("CREATE TABLE failure_reasons(source,run_id,state,reason)")
        conn.execute("INSERT INTO failure_reasons VALUES('cloud','8:j','ai','没等到商品效果报表生成')")
        prefix = "【日报】任务失败，在【Kuaiche_Report】中第42行：出错："
        fact = "2026-01-02 商品效果报表等待生成超时，已检查 3 次"
        raw = prefix + fact
        item = dict(watch_id=8, job_uuid="j", state="failed", reason=raw)
        reasons.attach(conn, [item], "cloud")
        self.assertEqual(item["reason"], raw)
        self.assertEqual(item["failure_detail"]["day"], "2026-01-02")
        self.assertEqual(item["failure_detail"]["message"], "商品效果报表超时")
        self.assertEqual(item["failure_reason"], fact + "（没找到可下载的新报表）")
        self.assertFalse(reasons.triage.cloud_action(item))
        for text in (fact, raw.replace("01-02", "02-31"), raw + "，HTTP 503", raw + "，需要本人扫码"):
            self.assertIsNone(reasons._cloud_detail(text, reasons.extract(text)))

    def test_daily_report_preserves_flow_numbers_for_debug_and_separates_causes(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE failure_settings(enabled)")
        conn.execute("INSERT INTO failure_settings VALUES(1)")
        conn.execute("CREATE TABLE failure_reasons(source,run_id,state,reason)")
        conn.execute("INSERT INTO failure_reasons VALUES('cloud','7:j','ai','没能确认店铺登录状态')")
        prefix = "【日报】任务失败，在【JD_Daily_Runner】中第45行：出错："
        fact = "2026-01-02 10 关键词详情:部分数据未入库；16 店铺词下商品：请检查登录和权限"
        item = dict(watch_id=7, job_uuid="j", state="failed", reason=prefix + fact)
        reasons.attach(conn, [item], "cloud")
        self.assertEqual(item["failure_reason"], fact)
        self.assertEqual(item["failure_detail"], dict(day="2026-01-02", steps=[
            dict(label="关键词详情", message="部分数据未入库"),
            dict(label="店铺词下商品", message="需核对登录和权限"),
        ]))
        self.assertFalse(reasons.triage.cloud_action(item))
        for text in (fact + "；网页关闭失败", fact + "；17 新步骤：", "2026-01-02 10:30 查询超时"):
            self.assertIsNone(reasons._cloud_detail(prefix + text, text))
        self.assertIsNone(reasons._cloud_detail(fact, fact))

    def test_no_key_and_batch(self):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE executions(id INTEGER PRIMARY KEY,status,result_message,error_message,stderr)")
        conn.execute("CREATE TABLE failure_reasons(source TEXT,run_id INTEGER,reason TEXT,PRIMARY KEY(source,run_id))")
        conn.execute("INSERT INTO failure_reasons VALUES('local',1,'旧标签')")
        with patch.object(reasons.ai_settings, "settings", return_value={"key_configured":False}), \
                patch.object(reasons.ai_settings, "model_request") as model:
            reasons.init_tables(conn)
            conn.executemany("INSERT INTO executions VALUES(?,'failed',NULL,'未知业务错误',NULL)", [(i,) for i in range(1,51)])
            items = [dict(id=i,status="failed") for i in range(1,51)]
            reasons.attach(conn,items,"local")
            self.assertTrue(all(i["failure_reason"] == "未知业务错误" and not i["failure_pending"] for i in items))
            self.assertEqual(conn.execute("SELECT count(*) FROM failure_reasons WHERE state='pending'").fetchone()[0], 0)
            model.assert_not_called()
        with patch.object(reasons.ai_settings, "settings", return_value={"key_configured":True}):
            reasons.configure(conn)
            queries = []
            conn.set_trace_callback(queries.append)
            reasons.attach(conn,items,"local")
            self.assertEqual(sum("FROM failure_reasons" in q for q in queries),1)
            self.assertEqual(sum("FROM executions" in q for q in queries),1)
