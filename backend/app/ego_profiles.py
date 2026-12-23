"""Ego 浏览器账号名称规范、任务绑定编解码与运行环境变量映射。"""

from __future__ import annotations

import json
from typing import Any

MAX_PROFILE_NAME_CHARS = 80
MAX_TASK_PROFILES = 20


def normalize_profile_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Ego 名称必须是文本")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Ego 名称不能为空")
    if len(cleaned) > MAX_PROFILE_NAME_CHARS:
        raise ValueError(f"Ego 名称不能超过 {MAX_PROFILE_NAME_CHARS} 个字符")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Ego 名称不能包含换行或控制字符")
    return cleaned


def normalize_ego_profiles(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    raw = value
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError("Ego 账号列表格式错误") from exc
    if not isinstance(raw, (list, tuple)):
        raise ValueError("Ego 账号列表必须是数组")
    items: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        if isinstance(entry, str) and not entry.strip():
            continue
        name = normalize_profile_name(entry)
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        items.append(name)
        if len(items) > MAX_TASK_PROFILES:
            raise ValueError(f"单个任务最多绑定 {MAX_TASK_PROFILES} 个 Ego 账号")
    return items


def decode_ego_profiles(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        items = raw
    elif isinstance(raw, str):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError:
            return []
    else:
        return []
    if not isinstance(items, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, str):
            continue
        name = entry.strip()
        if not name or any(ord(ch) < 32 for ch in name):
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
    return result


def encode_ego_profiles(value: Any) -> str:
    return json.dumps(normalize_ego_profiles(value), ensure_ascii=False)


def ego_runtime_env(profiles: list[str] | tuple[str, ...] | None) -> dict[str, str]:
    normalized = decode_ego_profiles(list(profiles or []))
    if not normalized:
        return {}
    env = {"SPIDERFLY_EGO_PROFILES": json.dumps(normalized, ensure_ascii=False)}
    if len(normalized) == 1:
        env["SPIDERFLY_EGO_PROFILE"] = normalized[0]
    return env
