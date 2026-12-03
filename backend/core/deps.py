# -*- coding: utf-8 -*-
"""deps.py —— 依赖注入：当前用户解析 + 角色校验。

路由用 `Depends(get_current_user)` 取用户，`Depends(require_role("admin"))` 强约束权限。
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .security import decode_token
from ..config import settings
from ..response import AppError

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    req: Request,
    cred: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> dict:
    # 优先从请求态取（AuthMiddleware 已解析），否则现场解析 Bearer
    state_user = getattr(req.state, "user", None)
    if state_user:
        return state_user
    if not cred or not cred.credentials:
        raise AppError(1001, "未认证或 Token 无效")
    payload = decode_token(cred.credentials)
    if not payload:
        raise AppError(1001, "未认证或 Token 无效")
    return payload


def require_role(*roles: str):
    def _dep(user: dict = Depends(get_current_user)) -> dict:
        if user.get("role") not in roles:
            raise AppError(1002, "权限不足")
        return user
    return _dep


def current_ent(user: dict) -> str:
    """当前请求应作用于哪个企业 —— **多租户数据隔离的唯一取值入口**。

    企业 ID 来自 JWT 的 `ent` 声明（登录时写入），**不再使用全局 settings.ENTERPRISE_ID**，
    否则所有企业的数据都会落到同一个默认企业里，隔离形同不存在。
    """
    return (user or {}).get("ent") or settings.ENTERPRISE_ID


def client_ip(req: Request) -> str:
    """取调用方 IP（批次 B：审计日志需记录 IP）。

    经 nginx 等反代时 `X-Forwarded-For` 才是真实来源，取其首个值；
    直连场景取 socket 对端地址。
    """
    forwarded = req.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return req.client.host if req.client else ""
