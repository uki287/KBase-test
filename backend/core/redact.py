# -*- coding: utf-8 -*-
"""redact.py —— 对外错误文本脱敏（批次 A）。

只用于**非管理员**可见的错误出口，例如：
  - `POST /chat/sessions/{sid}/messages` 的 SSE `error` 事件（终端客户可见）
  - `POST /chat/rewrite` 的失败信息（任何登录用户可见）

管理员专属接口（如配置中心的 LLM 连通性检测）**不脱敏** —— 那里需要保留上游
原始报错（401/404/连接超时）才能排障，且调用方本身就是管理员。

脱敏目标：抹掉可能带出内部信息的片段，保留可读的失败原因。
"""
from __future__ import annotations

import re

# 上游地址（含 api_base，可能带内网域名）
_URL = re.compile(r"(?:https?|ftp|wss?)://[^\s'\"<>]+", re.I)
# Windows / Unix 绝对路径（Unix 仅匹配常见系统目录，避免误伤「/api/xxx」这类路由）
_WIN_PATH = re.compile(r"[A-Za-z]:\\[^\s'\"<>]+")
_UNIX_PATH = re.compile(r"(?<![\w.])/(?:home|root|Users|Users/|opt|var|etc|tmp|usr|srv|mnt)/[^\s'\"<>]*")
# 密钥样式串（sk-xxx / api_key=xxx / Bearer xxx）
_KEYLIKE = re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9\-_]{6,}\b", re.I)
_CRED = re.compile(r"(?:bearer|token|api[-_]?key|password)\s*[:=]?\s*[A-Za-z0-9\-_.]{8,}", re.I)

_RULES = ((_URL, "<地址已隐藏>"), (_WIN_PATH, "<路径已隐藏>"),
          (_UNIX_PATH, "<路径已隐藏>"), (_KEYLIKE, "<密钥已隐藏>"),
          (_CRED, "<凭据已隐藏>"))


def safe_error(exc: object, limit: int = 160) -> str:
    """把异常转成可对外返回的短文本：抹掉地址/路径/凭据，压缩空白，截断到 limit。"""
    text = str(exc) or exc.__class__.__name__
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    text = " ".join(text.split())            # 折叠换行与多余空格，避免多行堆栈外泄
    return text[:limit]
