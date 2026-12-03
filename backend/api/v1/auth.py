# -*- coding: utf-8 -*-
"""auth.py（api/v1）—— 鉴权：注册 / 登录 / 当前用户 / 登出。"""
from __future__ import annotations

import uuid
import json

from fastapi import APIRouter, Depends, Request

from ...config import settings
from ...core.deps import get_current_user, current_ent, client_ip
from ...core.security import create_token, hash_password, verify_password
from ...db import audit, fetch_one, get_conn
from ...response import AppError, ok
from ...schemas import LoginIn, LoginOut, RegisterIn

router = APIRouter(prefix="/auth", tags=["auth"])


def _public_user(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "enterprise_id": row["enterprise_id"]}


@router.post("/register", response_model=None)
def register(body: RegisterIn, request: Request = None):
    conn = get_conn()
    ip = client_ip(request)
    try:
        if fetch_one(conn, "SELECT 1 FROM user WHERE username=?", (body.username,)):
            raise AppError(1000, "用户名已存在")
        # 公开注册一律降为 customer：不读取请求体角色，防止匿名调用方自带 role 提权
        conn.execute(
            "INSERT INTO user(enterprise_id,username,password_hash,role) VALUES(?,?,?,'customer')",
            (settings.ENTERPRISE_ID, body.username, hash_password(body.password)))
        conn.commit()
        row = fetch_one(conn, "SELECT * FROM user WHERE username=?", (body.username,))
        audit(conn, row["enterprise_id"], row["username"], "user", str(row["id"]), "create",
              after=json.dumps({"role": "customer"}, ensure_ascii=False), ip=ip)
    finally:
        conn.close()
    token = create_token(row["id"], row["username"], row["role"], row["enterprise_id"])
    return ok(LoginOut(token=token, user=_public_user(row)).model_dump())


@router.post("/login", response_model=None)
def login(body: LoginIn, request: Request = None):
    """登录。PRD 验收要求「登录等操作均产生日志」：成功与失败都记审计（含 IP）。"""
    conn = get_conn()
    ip = client_ip(request)
    try:
        row = fetch_one(conn, "SELECT * FROM user WHERE username=?", (body.username,))
        ent = row["enterprise_id"] if row else settings.ENTERPRISE_ID
        uid = str(row["id"]) if row else ""
        if not row or not verify_password(body.password, row["password_hash"]):
            audit(conn, ent, body.username or "-", "user", uid, "login_failed",
                  after="用户名或密码错误", ip=ip)
            raise AppError(1001, "用户名或密码错误")
        if row["status"] != "active":
            audit(conn, ent, row["username"], "user", uid, "login_failed",
                  after="账号已被禁用", ip=ip)
            raise AppError(1002, "账号已被禁用")
        audit(conn, ent, row["username"], "user", uid, "login", ip=ip)
        token = create_token(row["id"], row["username"], row["role"], row["enterprise_id"])
        return ok(LoginOut(token=token, user=_public_user(row)).model_dump())
    finally:
        conn.close()


@router.get("/me", response_model=None)
def me(user: dict = Depends(get_current_user)):
    return ok({"id": user["sub"], "username": user["username"],
               "role": user["role"], "enterprise_id": user["ent"]})


@router.post("/logout", response_model=None)
def logout(user: dict = Depends(get_current_user), request: Request = None):
    """登出：前端清除本地凭据，服务端留审计，便于追查异常会话。"""
    audit(get_conn(), current_ent(user), user["username"], "user", str(user["sub"]),
          "logout", ip=client_ip(request))
    return ok(message="已登出")
