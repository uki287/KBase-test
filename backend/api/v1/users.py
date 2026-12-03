# -*- coding: utf-8 -*-
"""users.py（api/v1）—— 用户管理：列表/新建/改角色状态/删除/角色枚举（admin）。

自我保护：不能修改/删除自己的角色与状态；不能删除/降级最后一个启用中的 admin。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request

from ...core.deps import current_ent, require_role, client_ip
from ...core.security import hash_password
from ...db import audit, fetch_one, get_conn
from ...response import AppError, ok
from ...schemas import UserCreateIn, UserUpdateIn

ROLES = {"admin": "企业管理员", "cs": "客服", "customer": "终端客户"}
VALID_STATUS = {"active", "disabled"}
router = APIRouter(prefix="/users", tags=["users"])


def _pub(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "status": row["status"], "created_at": row["created_at"]}


def _active_admin_count(conn, ent: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM user WHERE enterprise_id=? "
                        "AND role='admin' AND status='active'", (ent,)).fetchone()[0]


def _find(conn, uid: int, ent: str):
    row = fetch_one(conn, "SELECT * FROM user WHERE id=? AND enterprise_id=?", (uid, ent))
    if row is None:
        raise AppError(1006, "用户不存在")
    return row


@router.get("/roles", response_model=None)
def roles(_: dict = Depends(require_role("admin"))):
    return ok({"roles": [{"value": k, "label": v} for k, v in ROLES.items()]})


@router.get("", response_model=None)
def list_users(keyword: str = "", role: str = "", status: str = "",
               page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
               user: dict = Depends(require_role("admin"))):
    cond, params = ["enterprise_id=?"], [current_ent(user)]
    if keyword:
        cond.append("username LIKE ?")
        params.append(f"%{keyword}%")
    if role in ROLES:
        cond.append("role=?")
        params.append(role)
    if status in VALID_STATUS:
        cond.append("status=?")
        params.append(status)
    where = f"WHERE {' AND '.join(cond)}" if cond else ""
    conn = get_conn()
    total = conn.execute(f"SELECT COUNT(*) FROM user {where}", params).fetchone()[0]
    rows = conn.execute(f"SELECT id,username,role,status,created_at FROM user {where} "
                        f"ORDER BY id LIMIT ? OFFSET ?",
                        params + [size, (page - 1) * size]).fetchall()
    conn.close()
    return ok({"total": total, "page": page, "size": size, "items": [_pub(r) for r in rows]})


@router.post("", response_model=None)
def create_user(body: UserCreateIn, user: dict = Depends(require_role("admin")),
                request: Request = None):
    if body.role not in ROLES:
        raise AppError(1000, f"非法角色: {body.role}")
    ent = current_ent(user)
    ip = client_ip(request)
    conn = get_conn()
    try:
        if fetch_one(conn, "SELECT 1 FROM user WHERE username=?", (body.username,)):
            raise AppError(1000, "用户名已存在")
        conn.execute("INSERT INTO user(enterprise_id,username,password_hash,role) "
                     "VALUES(?,?,?,?)",
                     (ent, body.username, hash_password(body.password), body.role))
        conn.commit()
        row = fetch_one(conn, "SELECT id,username,role,status,created_at FROM user "
                              "WHERE username=?", (body.username,))
        audit(conn, ent, user["username"], "user", str(row["id"]), "create",
              after=json.dumps({"role": row["role"]}, ensure_ascii=False), ip=ip)
    finally:
        conn.close()
    return ok(_pub(row))


@router.put("/{uid}", response_model=None)
def update_user(uid: int, body: UserUpdateIn, user: dict = Depends(require_role("admin")),
                request: Request = None):
    if body.role is not None and body.role not in ROLES:
        raise AppError(1000, f"非法角色: {body.role}")
    if body.status is not None and body.status not in VALID_STATUS:
        raise AppError(1000, f"非法状态: {body.status}")
    ent = current_ent(user)
    ip = client_ip(request)
    conn = get_conn()
    try:
        row = _find(conn, uid, ent)
        if row["username"] == user["username"]:
            raise AppError(1002, "不能修改自己的角色或状态")
        demote = (body.role is not None and row["role"] == "admin" and body.role != "admin") or \
                 (body.status == "disabled" and row["role"] == "admin")
        if demote and _active_admin_count(conn, ent) <= 1:
            raise AppError(1002, "至少保留一名启用中的企业管理员")
        sets, params = [], []
        for col, val in (("role", body.role), ("status", body.status)):
            if val is not None:
                sets.append(f"{col}=?")
                params.append(val)
        if sets:
            before = {"role": row["role"], "status": row["status"]}
            conn.execute(f"UPDATE user SET {','.join(sets)} WHERE id=? AND enterprise_id=?",
                         params + [uid, ent])
            conn.commit()
            row = fetch_one(conn, "SELECT id,username,role,status,created_at FROM user "
                                  "WHERE id=? AND enterprise_id=?", (uid, ent))
            audit(conn, ent, user["username"], "user", str(uid), "update",
                  before=json.dumps(before, ensure_ascii=False),
                  after=json.dumps({"role": row["role"], "status": row["status"]},
                                   ensure_ascii=False), ip=ip)
    finally:
        conn.close()
    return ok(_pub(row))


@router.delete("/{uid}", response_model=None)
def delete_user(uid: int, user: dict = Depends(require_role("admin")),
                request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    conn = get_conn()
    try:
        row = _find(conn, uid, ent)
        if row["username"] == user["username"]:
            raise AppError(1002, "不能删除自己的账号")
        if row["role"] == "admin" and _active_admin_count(conn, ent) <= 1:
            raise AppError(1002, "至少保留一名启用中的企业管理员")
        conn.execute("DELETE FROM user WHERE id=? AND enterprise_id=?", (uid, ent))
        conn.commit()
        audit(conn, ent, user["username"], "user", str(uid), "delete",
              before=json.dumps({"username": row["username"], "role": row["role"]},
                                ensure_ascii=False), ip=ip)
    finally:
        conn.close()
    return ok(message="已删除")
