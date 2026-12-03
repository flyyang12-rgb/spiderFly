"""Display cadence from source schedules; never infer it from titles or run dates."""
from __future__ import annotations

import re

UNKNOWN = "频率未知"


def _interval(value, unit):
    try:
        count = int(str(value))
    except (ValueError, TypeError):
        return UNKNOWN
    if count < 1 or count > 10000:
        return UNKNOWN
    return f"每{unit}" if count == 1 else f"每 {count} {unit}"


def _rrule(value):
    lines = value.strip().upper().splitlines()
    rules = [line.removeprefix("RRULE:") for line in lines if line.startswith(("RRULE:", "FREQ="))]
    if len(rules) != 1 or any(line.startswith(("EXDATE", "EXRULE", "RDATE")) for line in lines):
        return "自定义"
    pairs = [part.partition("=") for part in rules[0].split(";")]
    if any(not sep or not val for _, sep, val in pairs):
        return UNKNOWN
    fields = {key: val for key, _, val in pairs}
    if len(fields) != len(pairs):
        return UNKNOWN
    frequency = fields.get("FREQ")
    units = {"DAILY": "日", "WEEKLY": "周", "MONTHLY": "月", "YEARLY": "年", "HOURLY": "小时", "MINUTELY": "分钟"}
    if frequency not in units:
        return "自定义"
    if fields.get("COUNT") == "1":
        return "单次"
    if any(key in fields for key in ("BYSETPOS", "BYYEARDAY", "BYWEEKNO")):
        return "自定义"
    if frequency != "YEARLY" and "BYMONTH" in fields:
        return "自定义"
    if frequency in ("DAILY", "WEEKLY", "HOURLY", "MINUTELY") and "BYMONTHDAY" in fields:
        return "自定义"
    interval = fields.get("INTERVAL", "1")
    if "BYDAY" in fields and frequency in ("DAILY", "WEEKLY", "HOURLY", "MINUTELY"):
        days = set(fields["BYDAY"].split(","))
        if frequency in ("DAILY", "WEEKLY") and interval == "1":
            if days == {"MO", "TU", "WE", "TH", "FR"}:
                return "工作日"
            if days == {"MO", "TU", "WE", "TH", "FR", "SA", "SU"}:
                return "每日"
        if frequency != "WEEKLY" or not days <= {"MO", "TU", "WE", "TH", "FR", "SA", "SU"}:
            return "自定义"
    return _interval(interval, units[frequency])


def _cron(value):
    if not isinstance(value, str) or len(value.split()) != 5:
        return UNKNOWN
    minute, hour, day, month, weekday = value.upper().split()
    if not (minute.isdecimal() and 0 <= int(minute) <= 59 and hour.isdecimal() and 0 <= int(hour) <= 23):
        return "自定义"
    if month != "*":
        return "自定义"
    if day == "*":
        if weekday == "*":
            return "每日"
        if weekday in ("1-5", "MON-FRI", "1,2,3,4,5", "MON,TUE,WED,THU,FRI"):
            return "工作日"
        if re.fullmatch(r"(?:[0-7]|MON|TUE|WED|THU|FRI|SAT|SUN)(?:[,-](?:[0-7]|MON|TUE|WED|THU|FRI|SAT|SUN))*", weekday):
            return "每周"
    if weekday == "*" and all(part.isdecimal() and 1 <= int(part) <= 31 for part in day.split(",")):
        return "每月"
    return "自定义"


def frequency_label(schedule):
    """Support local Codex RRULE, account components, Qoder cron and Harness v1/v2."""
    if isinstance(schedule, str):
        if not schedule.strip():
            return UNKNOWN
        return _rrule(schedule) if "FREQ=" in schedule.upper() else _cron(schedule)
    if not isinstance(schedule, dict) or not schedule:
        return UNKNOWN
    kind = schedule.get("kind", schedule.get("frequency"))
    if kind in ("once", "at", "after"):
        return "单次"
    if kind == "condition_watch":
        return "条件触发"
    if schedule.get("rrule"):
        return frequency_label(schedule["rrule"])
    if kind == "cron" or "cron" in schedule:
        return _cron(schedule.get("expression", schedule.get("cron")))
    if kind in ("daily", "weekly", "monthly", "yearly", "hourly"):
        return _interval(schedule.get("interval", 1), {"daily": "日", "weekly": "周", "monthly": "月", "yearly": "年", "hourly": "小时"}[kind])
    if kind == "every":
        seconds = schedule.get("everySeconds")
        if type(seconds) is int and seconds > 0:
            for size, unit in ((86400, "天"), (3600, "小时"), (60, "分钟"), (1, "秒")):
                if seconds % size == 0:
                    return _interval(seconds // size, unit)
    return "自定义" if kind else UNKNOWN
