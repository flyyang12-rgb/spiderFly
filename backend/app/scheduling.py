from __future__ import annotations

import asyncio
from calendar import monthrange
import json
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any, Awaitable, Callable

from .database import execute, execute_result, fetch_all, fetch_one, utc_now
from .cron_schedule import cron_times, normalize_cron, previous_cron_time


CHINA_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
logger = logging.getLogger(__name__)
TRIGGER_TYPES = {"manual", "once", "interval", "daily", "weekly", "monthly", "cron"}
INTERVAL_SECONDS = {
    "seconds": 1,
    "minutes": 60,
    "hours": 3600,
    "days": 86400,
}


def _aware(value: datetime | str | None = None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CHINA_TZ)
    return parsed.astimezone(timezone.utc)


def shanghai_day_utc_bounds(value: datetime | str | None = None) -> tuple[str, str]:
    """Return the UTC bounds of the Beijing calendar day containing value."""
    local_value = _aware(value).astimezone(CHINA_TZ)
    local_start = datetime.combine(local_value.date(), time.min, CHINA_TZ)
    local_end = local_start + timedelta(days=1)
    return (
        local_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        local_end.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _clock(value: Any, field_name: str = "执行时间") -> time:
    try:
        return time.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name}格式应为 HH:MM") from exc


def normalize_trigger(trigger_type: str, config: dict[str, Any] | None) -> dict[str, Any]:
    trigger_type = (trigger_type or "manual").strip().lower()
    if trigger_type not in TRIGGER_TYPES:
        raise ValueError("不支持的触发方式")
    source = dict(config or {})

    if trigger_type == "manual":
        return {}
    if trigger_type == "cron":
        return {"expression": normalize_cron(source.get("expression", ""))}
    if trigger_type == "once":
        run_at = str(source.get("run_at") or "").strip()
        if not run_at:
            raise ValueError("请选择单次执行时间")
        _aware(run_at)
        return {"run_at": run_at}
    if trigger_type == "interval":
        value = source.get("value")
        if type(value) is not int:
            raise ValueError("间隔数值必须是整数")
        unit = str(source.get("unit") or "minutes")
        if value < 1 or value > 100000:
            raise ValueError("间隔数值必须在 1 到 100000 之间")
        if unit not in INTERVAL_SECONDS:
            raise ValueError("不支持的间隔单位")
        return {"value": value, "unit": unit}
    if trigger_type == "daily":
        clock = _clock(source.get("time"))
        return {"time": clock.strftime("%H:%M")}
    if trigger_type == "monthly":
        day = source.get("day")
        if day != 'last' and (type(day) is not int or not 1 <= day <= 31):
            raise ValueError("每月执行日期须为最后一天或 1 到 31 号")
        clock = _clock(source.get("time"))
        return {"day": day, "time": clock.strftime("%H:%M")}

    clock = _clock(source.get("time"))
    try:
        weekdays = sorted({int(item) for item in source.get("weekdays", [])})
    except (TypeError, ValueError) as exc:
        raise ValueError("每周执行日期格式错误") from exc
    if not weekdays or any(day < 1 or day > 7 for day in weekdays):
        raise ValueError("请至少选择一个星期")
    return {"weekdays": weekdays, "time": clock.strftime("%H:%M")}


def monthly_occurrence(config: dict[str, Any], point: datetime, *, previous: bool = False) -> datetime:
    """Next (exclusive) or previous (inclusive) slot on the Beijing calendar.

    Numeric dates are retained for existing plans; absent numeric dates skip a month.
    """
    config = normalize_trigger('monthly', config)
    local = _aware(point).astimezone(CHINA_TZ)
    clock = _clock(config['time'])
    direction = -1 if previous else 1
    for offset in range(13):
        year, month_index = divmod(local.year * 12 + local.month - 1 + direction * offset, 12)
        month = month_index + 1
        last_day = monthrange(year, month)[1]
        day = last_day if config['day'] == 'last' else config['day']
        if day > last_day:
            continue
        candidate = datetime(year, month, day, clock.hour, clock.minute, tzinfo=CHINA_TZ)
        if (candidate <= local) if previous else (candidate > local):
            return candidate.astimezone(timezone.utc)
    raise ValueError('无法计算每月执行时间')


def compute_next_run(
    trigger_type: str,
    config: dict[str, Any] | None,
    after: datetime | str | None = None,
) -> str | None:
    config = normalize_trigger(trigger_type, config)
    after_utc = _aware(after)
    local_after = after_utc.astimezone(CHINA_TZ)

    if trigger_type == "manual":
        return None
    if trigger_type == "cron":
        return cron_times(config["expression"], after_utc, 1)[0].isoformat(timespec="seconds")
    if trigger_type == "once":
        candidate = _aware(config["run_at"])
        return candidate.isoformat(timespec="seconds") if candidate > after_utc else None
    if trigger_type == "interval":
        seconds = config["value"] * INTERVAL_SECONDS[config["unit"]]
        return (after_utc + timedelta(seconds=seconds)).isoformat(timespec="seconds")

    clock = _clock(config["time"])
    if trigger_type == "monthly":
        return monthly_occurrence(config, after_utc).isoformat(timespec="seconds")
    if trigger_type == "daily":
        candidate = datetime.combine(local_after.date(), clock, CHINA_TZ)
        if candidate <= local_after:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc).isoformat(timespec="seconds")

    weekdays = set(config["weekdays"])
    for offset in range(8):
        day = local_after.date() + timedelta(days=offset)
        if day.isoweekday() not in weekdays:
            continue
        candidate = datetime.combine(day, clock, CHINA_TZ)
        if candidate > local_after:
            return candidate.astimezone(timezone.utc).isoformat(timespec="seconds")
    raise ValueError("无法计算下一次执行时间")


def _plan_time(value=None):
    point = datetime.fromisoformat(value) if isinstance(value, str) else value
    point = point or datetime.now(timezone.utc)
    if point.tzinfo is None:
        raise ValueError('计划时间必须带时区')
    return point.astimezone(timezone.utc)


def _iso(value=None):
    return _plan_time(value).isoformat(timespec='seconds')


def preview_plan_times(trigger_type, config, after=None):
    if trigger_type not in (TRIGGER_TYPES - {'once'}):
        raise ValueError('请选择手动、间隔、每日、每周或每月定时')
    normalized = normalize_trigger(trigger_type, config)
    base = _plan_time(after)
    if trigger_type == 'interval':
        return {'trigger_type': trigger_type, 'trigger_config': normalized, 'timezone': 'Asia/Shanghai',
                'after': _iso(base), 'times': [], 'timing': 'after_completion'}
    point = base
    times = []
    for _ in range(5):
        value = compute_next_run(trigger_type, normalized, point)
        if value is None:
            break
        times.append(value)
        point = _plan_time(value)
    return {'trigger_type': trigger_type, 'trigger_config': normalized, 'timezone': 'Asia/Shanghai',
            'after': _iso(base), 'times': times}


def latest_slot(trigger_type, config, now):
    point = _plan_time(now)
    if trigger_type == 'cron':
        return previous_cron_time(config['expression'], point).isoformat(timespec='seconds')
    local = point.astimezone(CHINA_TZ)
    clock = datetime.strptime(config['time'], '%H:%M').time()
    if trigger_type == 'monthly':
        return monthly_occurrence(config, point, previous=True).isoformat(timespec='seconds')
    for offset in range(8):
        day = local.date() - timedelta(days=offset)
        if trigger_type == 'weekly' and day.isoweekday() not in config['weekdays']:
            continue
        candidate = datetime.combine(day, clock, CHINA_TZ)
        if candidate <= local:
            return _iso(candidate)
    raise ValueError('无法计算最近一次计划时间')


def decode_trigger_config(value: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def encode_trigger_config(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def reconcile_schedules() -> None:
    for task in fetch_all("SELECT * FROM tasks WHERE enabled = 1 AND trigger_type != 'manual'"):
        if task.get('target_host_id') is None and not task.get('first_environment_ready', 1):
            continue
        if task.get("next_run_at"):
            continue
        config = decode_trigger_config(task.get("trigger_config"))
        next_run = compute_next_run(task["trigger_type"], config)
        execute("UPDATE tasks SET next_run_at = ? WHERE id = ?", (next_run, task["id"]))


def _queue_remote_project_slot(task, now):
    from .database import transaction
    from .services.host_dispatch import dispatch_scheduled_in_transaction

    next_run = compute_next_run(task["trigger_type"], decode_trigger_config(task["trigger_config"]), after=now)
    with transaction() as conn:
        changed = conn.execute("""UPDATE tasks SET next_run_at=?, last_triggered_at=?, updated_at=?
            WHERE id=? AND version=? AND next_run_at=? AND target_host_id=? AND enabled=1 AND archived=0""",
            (next_run, task["next_run_at"], now, task["id"], task["version"], task["next_run_at"], task["target_host_id"]))
        if changed.rowcount:
            dispatch_scheduled_in_transaction(conn, task["id"])


async def scheduler_loop(enqueue: Callable[[int, str], Awaitable[int]]) -> None:
    while True:
        now = utc_now()
        from .services import cron_runs, execution_queue, interval_schedules
        # Restore accepted occurrences before accepting later schedule points.
        try:
            await asyncio.to_thread(cron_runs.reconcile, now=now)
            await asyncio.to_thread(cron_runs.dispatch_pending, execution_queue._enqueue_task_in_transaction)
            await asyncio.to_thread(interval_schedules.scan_tasks, now=now)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Cron 轮次核对或派发失败，保留登记记录并等待下次核对')
            await asyncio.sleep(1)
            continue
        due_tasks = await asyncio.to_thread(
            fetch_all,
            """
            SELECT tasks.*, EXISTS(SELECT 1 FROM project_packages p WHERE p.app_id=tasks.app_id) AS project_schedule
            FROM tasks
            WHERE enabled = 1
              AND trigger_type NOT IN ('manual','interval')
              AND next_run_at IS NOT NULL
              AND next_run_at <= ?
              AND (target_host_id IS NOT NULL OR first_environment_ready = 1)
            ORDER BY next_run_at ASC
            """,
            (now,),
        )
        for task in due_tasks:
            if task.get("project_schedule") and task["target_host_id"] is not None and task["trigger_type"] != "cron":
                try:
                    await asyncio.to_thread(_queue_remote_project_slot, task, now)
                except Exception:
                    logger.exception("项目任务 %s 未能在目标电脑入队，保留本次计划点", task["id"])
                continue
            if task["trigger_type"] == "cron" or (
                task["trigger_type"] in {"daily", "weekly", "monthly"} and task.get("project_schedule")
                and task["target_host_id"] is None
            ):
                try:
                    await asyncio.to_thread(
                        cron_runs.register_due, task["id"], now,
                        task["next_run_at"], task["version"],
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception('任务 %s 的 Cron 登记失败，计划点仍保留待核对', task['id'])
                continue
            config = decode_trigger_config(task.get("trigger_config"))
            scheduled_for = task["next_run_at"]
            next_run = compute_next_run(task["trigger_type"], config, after=now)
            _, changed = await asyncio.to_thread(
                execute_result,
                "UPDATE tasks SET next_run_at = ?, last_triggered_at = ?, updated_at = ? WHERE id = ? AND version=? AND enabled=1 AND archived=0 AND (target_host_id IS NOT NULL OR first_environment_ready=1)",
                (next_run, scheduled_for, now, task["id"], task['version']),
            )
            if changed != 1:
                continue
            try:
                await enqueue(task["id"], "schedule")
            except Exception:
                # 计划执行可与已有执行一同排队；其他环境/配置错误沿用原处理。
                continue
        await asyncio.sleep(1)
