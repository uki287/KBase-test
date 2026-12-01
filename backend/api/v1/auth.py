# -*- coding: utf-8 -*-
"""auth.py（api/v1）—— 鉴权：注册 / 登录 / 当前用户 / 登出。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from ...config import settings
from ...core.deps import get_current_user
from ...core.security import create_token, hash_password, verify_password
from ...db import fetch_one, get_conn
from ...response import AppError, ok
from ...schemas import LoginIn, LoginOut, RegisterIn

router = APIRouter(prefix="/auth", tags=["auth"])


def _public_user(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "enterprise_id": row["enterprise_id"]}


@router.post("/register", response_model=None)
def register(body: RegisterIn):
    conn = get_conn()
    try:
        if fetch_one(conn, "SELECT 1 FROM user WHERE username=?", (body.username,)):
            raise AppError(1000, "用户名已存在")
        # 公开注册一律降为 customer：不读取请求体角色，防止匿名调用方自带 role 提权
        conn.execute(
            "INSERT INTO user(enterprise_id,username,password_hash,role) VALUES(?,?,?,'customer')",
            (settings.ENTERPRISE_ID, body.username, hash_password(body.password)))
        conn.commit()
        row = fetch_one(conn, "SELECT * FROM user WHERE username=?", (body.username,))
    finally:
        conn.close()
    token = create_token(row["id"], row["username"], row["role"], row["enterprise_id"])
    return ok(LoginOut(token=token, user=_public_user(row)).model_dump())


@router.post("/login", response_model=None)
def login(body: LoginIn):
    row = fetch_one(get_conn(), "SELECT * FROM user WHERE username=?", (body.username,))
    if not row or not verify_password(body.password, row["password_hash"]):
        raise AppError(1001, "用户名或密码错误")
    if row["status"] != "active":
        raise AppError(1002, "账号已被禁用")
    token = create_token(row["id"], row["username"], row["role"], row["enterprise_id"])
    return ok(LoginOut(token=token, user=_public_user(row)).model_dump())


@router.get("/me", response_model=None)
def me(user: dict = Depends(get_current_user)):
    return ok({"id": user["sub"], "username": user["username"],
               "role": user["role"], "enterprise_id": user["ent"]})


@router.post("/logout", response_model=None)
def logout(_: dict = Depends(get_current_user)):
    return ok(message="已登出")
