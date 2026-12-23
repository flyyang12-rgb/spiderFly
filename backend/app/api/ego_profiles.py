"""Ego 账号台账接口（登录成员共用，局域网明文存储）。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import security
from ..database import connection, transaction, utc_now
from ..ego_profiles import decode_ego_profiles, normalize_profile_name
from ..security import ready_user


router = APIRouter()


def _strip_optional(value: Any, *, max_length: int, field_label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_label}必须是文本")
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise ValueError(f"{field_label}不能超过 {max_length} 个字符")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{field_label}不能包含换行或控制字符")
    return cleaned


class EgoProfileCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    shop_name: str = Field(default="", max_length=120)
    username: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=200)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return normalize_profile_name(value)

    @field_validator("shop_name")
    @classmethod
    def check_shop_name(cls, value: str) -> str:
        return _strip_optional(value, max_length=120, field_label="店铺全称")

    @field_validator("username")
    @classmethod
    def check_username(cls, value: str) -> str:
        return _strip_optional(value, max_length=120, field_label="登录账号")

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return _strip_optional(value, max_length=200, field_label="登录密码")

    @field_validator("note")
    @classmethod
    def check_note(cls, value: str) -> str:
        return _strip_optional(value, max_length=200, field_label="备注")


class EgoProfileUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    shop_name: str | None = Field(default=None, max_length=120)
    username: str | None = Field(default=None, max_length=120)
    password: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=200)

    @field_validator("*", mode="before")
    @classmethod
    def reject_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("修改字段不能为 null；不修改的字段请省略")
        return value

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str | None) -> str | None:
        return normalize_profile_name(value) if value is not None else None

    @field_validator("shop_name")
    @classmethod
    def check_shop_name(cls, value: str | None) -> str | None:
        return _strip_optional(value, max_length=120, field_label="店铺全称") if value is not None else None

    @field_validator("username")
    @classmethod
    def check_username(cls, value: str | None) -> str | None:
        return _strip_optional(value, max_length=120, field_label="登录账号") if value is not None else None

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str | None) -> str | None:
        return _strip_optional(value, max_length=200, field_label="登录密码") if value is not None else None

    @field_validator("note")
    @classmethod
    def check_note(cls, value: str | None) -> str | None:
        return _strip_optional(value, max_length=200, field_label="备注") if value is not None else None


_PROFILE_SELECT = """
    SELECT
        p.id, p.name, p.shop_name, p.username, p.password, p.note,
        p.created_at, p.updated_at,
        creator.display_name AS created_by_name,
        updater.display_name AS updated_by_name
    FROM ego_profiles p
    LEFT JOIN users creator ON creator.id = p.created_by
    LEFT JOIN users updater ON updater.id = p.updated_by
"""


def _task_usage_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT ego_profiles FROM tasks WHERE archived = 0").fetchall():
        for name in decode_ego_profiles(row["ego_profiles"]):
            key = name.casefold()
            counts[key] = counts.get(key, 0) + 1
    return counts


def _public_profile(row: dict[str, Any], counts: dict[str, int]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "shop_name": row.get("shop_name") or "",
        "username": row.get("username") or "",
        "password": row.get("password") or "",
        "note": row.get("note") or "",
        "task_count": counts.get(row["name"].casefold(), 0),
        "created_by_name": row.get("created_by_name") or "",
        "updated_by_name": row.get("updated_by_name") or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _rename_task_bindings(conn: sqlite3.Connection, old_name: str, new_name: str) -> None:
    if old_name == new_name:
        return
    old_key = old_name.casefold()
    new_key = new_name.casefold()
    for row in conn.execute("SELECT id, ego_profiles FROM tasks WHERE ego_profiles != '[]'").fetchall():
        current = decode_ego_profiles(row["ego_profiles"])
        if not any(item.casefold() == old_key for item in current):
            continue
        updated: list[str] = []
        seen: set[str] = set()
        for item in current:
            candidate = new_name if item.casefold() == old_key else item
            key = candidate.casefold()
            if key in seen:
                continue
            seen.add(key)
            updated.append(candidate)
        if updated != current or (old_key == new_key and row["ego_profiles"] != json.dumps(updated, ensure_ascii=False)):
            conn.execute(
                "UPDATE tasks SET ego_profiles = ? WHERE id = ?",
                (json.dumps(updated, ensure_ascii=False), row["id"]),
            )


@router.get("/api/ego-profiles")
def list_ego_profiles(user: dict = Depends(ready_user)) -> list[dict[str, Any]]:
    del user
    with connection() as conn:
        counts = _task_usage_counts(conn)
        rows = conn.execute(f"{_PROFILE_SELECT} ORDER BY p.name COLLATE NOCASE ASC, p.id ASC").fetchall()
        return [_public_profile(dict(row), counts) for row in rows]


@router.post("/api/ego-profiles", status_code=201)
def create_ego_profile(
    payload: EgoProfileCreatePayload,
    request: Request,
    user: dict = Depends(ready_user),
) -> dict[str, Any]:
    now = utc_now()
    try:
        with transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO ego_profiles (
                    name, shop_name, username, password, note,
                    created_by, updated_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.name,
                    payload.shop_name,
                    payload.username,
                    payload.password,
                    payload.note,
                    user["id"],
                    user["id"],
                    now,
                    now,
                ),
            )
            profile_id = int(cursor.lastrowid)
            security.write_audit(
                request,
                user,
                "create_ego_profile",
                target_type="ego_profile",
                target_id=profile_id,
                summary=f"新增 Ego 账号 {payload.name}",
                conn=conn,
            )
            row = conn.execute(f"{_PROFILE_SELECT} WHERE p.id = ?", (profile_id,)).fetchone()
            counts = _task_usage_counts(conn)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="这个 Ego 名称已存在") from exc
    return _public_profile(dict(row), counts)


@router.patch("/api/ego-profiles/{profile_id}")
def update_ego_profile(
    profile_id: int,
    payload: EgoProfileUpdatePayload,
    request: Request,
    user: dict = Depends(ready_user),
) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    try:
        with transaction() as conn:
            existing = conn.execute("SELECT * FROM ego_profiles WHERE id = ?", (profile_id,)).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Ego 账号不存在")
            if not changes:
                row = conn.execute(f"{_PROFILE_SELECT} WHERE p.id = ?", (profile_id,)).fetchone()
                return _public_profile(dict(row), _task_usage_counts(conn))
            next_name = changes.get("name", existing["name"])
            next_shop = changes.get("shop_name", existing["shop_name"])
            next_username = changes.get("username", existing["username"])
            next_password = changes.get("password", existing["password"])
            next_note = changes.get("note", existing["note"])
            conn.execute(
                """
                UPDATE ego_profiles
                SET name = ?, shop_name = ?, username = ?, password = ?, note = ?,
                    updated_by = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_name,
                    next_shop,
                    next_username,
                    next_password,
                    next_note,
                    user["id"],
                    utc_now(),
                    profile_id,
                ),
            )
            if next_name != existing["name"]:
                _rename_task_bindings(conn, existing["name"], next_name)
            summary = (
                f"更新 Ego 账号 {existing['name']} → {next_name}"
                if next_name != existing["name"]
                else f"更新 Ego 账号 {next_name}"
            )
            security.write_audit(
                request,
                user,
                "update_ego_profile",
                target_type="ego_profile",
                target_id=profile_id,
                summary=summary,
                conn=conn,
            )
            row = conn.execute(f"{_PROFILE_SELECT} WHERE p.id = ?", (profile_id,)).fetchone()
            counts = _task_usage_counts(conn)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="这个 Ego 名称已存在") from exc
    return _public_profile(dict(row), counts)


@router.delete("/api/ego-profiles/{profile_id}", status_code=204)
def delete_ego_profile(
    profile_id: int,
    request: Request,
    user: dict = Depends(ready_user),
) -> None:
    with transaction() as conn:
        existing = conn.execute("SELECT id, name FROM ego_profiles WHERE id = ?", (profile_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Ego 账号不存在")
        conn.execute("DELETE FROM ego_profiles WHERE id = ?", (profile_id,))
        security.write_audit(
            request,
            user,
            "delete_ego_profile",
            target_type="ego_profile",
            target_id=profile_id,
            summary=f"删除 Ego 账号 {existing['name']}",
            conn=conn,
        )
