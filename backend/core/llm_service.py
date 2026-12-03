# -*- coding: utf-8 -*-
"""llm_service.py —— LLM 调用（OpenAI 兼容，BYOK）。

密钥来自 config_llm 表（运行时解密），不进代码库。错误按 HTTP 状态码分桶：
  3003 上游/网络异常  3004 限流(429)  3005 鉴权(401/403)  3006 模型/资源不存在(404)
"""
from __future__ import annotations

import json
import time
from typing import AsyncGenerator, Dict, Tuple

import httpx


def _endpoint(api_base: str) -> str:
    base = (api_base or "").rstrip("/")
    if not base:
        base = "https://api.openai.com/v1"
    return f"{base}/chat/completions"


def _parse_err_msg(body: str) -> str:
    """OpenAI 兼容的错误体：尝试解析 JSON 提取 message；失败则返回原文（截断）。"""
    if not body:
        return ""
    try:
        obj = json.loads(body)
    except Exception:
        return body.strip()[:200]
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict):
        msg = err.get("message") or ""
        if msg:
            return str(msg)[:200]
    if isinstance(obj, dict) and obj.get("message"):
        return str(obj["message"])[:200]
    return body.strip()[:200]


def _status_to_code(status: int) -> int:
    """HTTP 状态码 → 业务错误码。"""
    if status in (401, 403):
        return 3005
    if status == 404:
        return 3006
    if status == 429:
        return 3004
    return 3003  # 上游/通用


def test_connection(api_base: str, api_key: str, model_name: str,
                    timeout: float = 10.0) -> Tuple[bool, int, int, str]:
    """用最小请求验证连通性。返回 (ok, latency_ms, error_code, msg)。

    msg 在失败时为厂商返回的 message 字段（已剥离 JSON 包装），前端可直接展示。
    """
    if not api_key:
        return False, 0, 3003, "未配置 API Key"
    payload = {
        "model": model_name or "gpt-3.5-turbo",
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 4, "temperature": 0,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    t0 = time.time()
    try:
        with httpx.Client(timeout=timeout) as c:
            r = c.post(_endpoint(api_base), json=payload, headers=headers)
        latency = int((time.time() - t0) * 1000)
        if r.status_code == 200:
            return True, latency, 0, "ok"
        code = _status_to_code(r.status_code)
        msg = _parse_err_msg(r.text)
        if code == 3005:
            prefix = "鉴权失败"
        elif code == 3006:
            prefix = "模型或资源不存在"
        elif code == 3004:
            prefix = "限流"
        else:
            prefix = f"上游错误 {r.status_code}"
        return False, latency, code, f"{prefix}：{msg}" if msg else prefix
    except httpx.TimeoutException:
        return False, int((time.time() - t0) * 1000), 3003, "调用超时"
    except Exception as e:
        # 连通性检测仅管理员可调（配置中心），此处保留上游原文（含地址/状态）以便排障；
        # 面向终端客户/普通用户的出口另经 core/redact.safe_error 脱敏。
        return False, int((time.time() - t0) * 1000), 3003, str(e)[:200]


async def stream_chat(api_base: str, api_key: str, model_name: str,
                      temperature: float, messages: list,
                      max_tokens: int = 0) -> AsyncGenerator[str, None]:
    """流式对话，逐段 yield 文本。调用方需先确认 api_key 非空。

    max_tokens > 0 时限制单次生成上限（防止长尾跑飞拖慢端到端延迟）。
    """
    payload = {
        "model": model_name or "gpt-3.5-turbo",
        "messages": messages, "temperature": temperature, "stream": True,
    }
    if max_tokens and max_tokens > 0:
        payload["max_tokens"] = int(max_tokens)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    timeout = httpx.Timeout(30.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as c:
        async with c.stream("POST", _endpoint(api_base), json=payload, headers=headers) as resp:
            if resp.status_code != 200:
                code = _status_to_code(resp.status_code)
                msg = _parse_err_msg(resp.read().decode("utf-8", "ignore"))
                raise RuntimeError(f"LLM {code}：{msg}" if msg else f"LLM HTTP {resp.status_code}")
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    delta = chunk["choices"][0]["delta"].get("content")
                    if delta:
                        yield delta
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue


async def collect_chat(api_base: str, api_key: str, model_name: str,
                       temperature: float, messages: list,
                       max_tokens: int = 0) -> str:
    """非流式聚合：把 stream_chat 的增量拼成完整文本（用于话术改写等短任务）。"""
    out = []
    async for delta in stream_chat(api_base, api_key, model_name, temperature,
                                   messages, max_tokens=max_tokens):
        out.append(delta)
    return "".join(out)
