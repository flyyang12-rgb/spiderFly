"""Cadence labels describe the source rule, not the task name or next occurrence."""
import unittest

from app.services.local_automation_schedule import frequency_label


class ScheduleLabelTests(unittest.TestCase):
    def test_three_harness_schedule_formats(self):
        cases = [
            ({"kind": "cron", "expression": "0 9 * * *"}, "每日"),
            ({"cron": "0 15 * * 6"}, "每周"),
            ("FREQ=DAILY;BYHOUR=9;BYMINUTE=30", "每日"),
            ({"rrule": "BEGIN:VEVENT\nDTSTART:20261203T080000\nRRULE:FREQ=WEEKLY;BYDAY=SA;BYHOUR=8\nEND:VEVENT", "frequency": "weekly"}, "每周"),
            ({"frequency": "once"}, "单次"),
            ({"frequency": "weekly"}, "每周"),
            ({"kind": "daily", "time": "09:00"}, "每日"),
            ({"kind": "weekly", "weekdays": [6], "time": "09:00"}, "每周"),
            ({"kind": "at", "at": "2026-12-05T09:00:00+08:00"}, "单次"),
            ({"kind": "every", "everySeconds": 7200}, "每 2 小时"),
            ("RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=SA", "每 2 周"),
            ("0 9 * * MON-FRI", "工作日"),
            ("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "工作日"),
            ("0 9 1 * *", "每月"),
            ({"kind": "condition_watch"}, "条件触发"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(frequency_label(value), expected)

    def test_restricted_or_unknown_rules_do_not_claim_daily_execution(self):
        for value in ("0 9 1 12 *", "0 9 1 * MON", "FREQ=DAILY;BYMONTH=12", "FREQ=DAILY;BYDAY=MO", "RRULE:FREQ=DAILY\nEXDATE:20261205", {"kind": "custom"}):
            with self.subTest(value=value):
                self.assertEqual(frequency_label(value), "自定义")
        for value in (None, {}, [], "", {"title": "每日早报", "next_run_at": "2026-12-05"}, {"rrule": None, "frequency": None}, "bad rule", "FREQ=WEEKLY;INTERVAL=0"):
            with self.subTest(value=value):
                self.assertEqual(frequency_label(value), "频率未知")


if __name__ == "__main__":
    unittest.main()
