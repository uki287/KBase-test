# -*- coding: utf-8 -*-
"""security.py —— 安全层：JWT、密码哈希、LLM Key 加密与脱敏。

- JWT（HS256，python-jose）：登录签发，依赖注入校验。
- 密码哈希：passlib pbkdf2_sha256（纯 Python，免 bcrypt 原生依赖）。
- LLM Key（BYOK）：Fernet 对称加密落库（api_key_enc），由 SECRET_KEY 派生密钥；
  GET 接口脱敏返回 sk-****1234，绝不回传明文。
"""
from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.hash import pbkdf2_sha256

from ..config import settings

ALG = "HS256"


# ---------------- 密码 ----------------
def hash_password(pwd: str) -> str:
    return pbkdf2_sha256.hash(pwd)


def verify_password(pwd: str, hashed: str) -> bool:
    try:
        return pbkdf2_sha256.verify(pwd, hashed)
    except Exception:
        return False


# ---------------- JWT ----------------
def create_token(user_id: int, username: str, role: str, enterprise_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id), "username": username, "role": role,
        "ent": enterprise_id, "iat": now, "exp": now + timedelta(minutes=settings.JWT_EXPIRE_MIN),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALG)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[ALG])
    except JWTError:
        return None


# ---------------- LLM Key 加解密 ----------------
def _fernet_key() -> bytes:
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plain: str) -> str:
    """加密明文密钥为可存储字符串（Fernet）。"""
    from cryptography.fernet import Fernet
    return Fernet(_fernet_key()).encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    """解密存储令牌回明文（调用 LLM 时使用）。"""
    from cryptography.fernet import Fernet
    return Fernet(_fernet_key()).decrypt(token.encode("utf-8")).decode("utf-8")


def mask_secret(plain: str) -> str:
    """脱敏展示：保留前 3 + 后 4，中间 ****。"""
    if not plain:
        return ""
    if len(plain) <= 7:
        return "****"
    return f"{plain[:3]}****{plain[-4:]}"
