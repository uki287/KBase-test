# -*- coding: utf-8 -*-
"""schemas.py —— 请求/响应 Pydantic 模型（分层：schemas 禁止混入业务逻辑）。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .core.constants import (DEFAULT_REJECT_RERANK_THRESHOLD,
                             DEFAULT_SIMILARITY_THRESHOLD)


# ---------------- 鉴权 ----------------
class RegisterIn(BaseModel):
    """公开注册入参：不接受角色与企业名，防止调用方自带 role 提权。"""
    username: str = Field(..., min_length=2, max_length=32)
    # 公开注册口令下限 8 位（与后台建用户一致的最小要求），避免空口令/弱口令账号
    password: str = Field(..., min_length=8, max_length=128)


class LoginIn(BaseModel):
    username: str
    password: str


class LoginOut(BaseModel):
    token: str
    user: dict


# ---------------- 配置：LLM（BYOK 多模型 profile）----------------
class LLMProfileIn(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    name: str = "默认模型"
    api_base: str = ""
    api_key: str = ""          # 仅写入时传；编辑留空 = 不修改已存密钥
    clear_key: bool = False    # 显式置空 api_key_enc（解决 Key 失效后无法覆盖的问题）
    model_name: str = ""
    temperature: float = 0.3


class LLMProfileOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    id: int
    name: str
    api_base: str = ""
    api_key: str = ""          # 脱敏展示 sk-****1234
    model_name: str = ""
    temperature: float = 0.3
    is_active: bool = False
    configured: bool = False   # 已配置可用 Key


# ---------------- 配置：检索/分块 ----------------
class RetrievalConfigIn(BaseModel):
    chunk_size: int = 512
    chunk_overlap: int = 64
    parent_chunk_size: int = 1536
    top_k: int = 5
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD
    reject_rerank_threshold: float = DEFAULT_REJECT_RERANK_THRESHOLD
    enable_hybrid: bool = True
    enable_rerank: bool = True
    rerank_top_k: int = 20


class RetrievalConfigOut(RetrievalConfigIn):
    chunk_params_next_build: bool = True   # 分块参数下次建库生效的提示标记


# ---------------- 客服与转人工（拒答兜底文案 + 热线，后台可配） ----------------
class SupportConfigIn(BaseModel):
    """写入用：空字符串 = 使用默认回落（热线回落环境变量 SUPPORT_HOTLINE）。"""
    support_hotline: str = Field("", max_length=64)
    reject_title: str = Field("", max_length=60)
    reject_hint: str = Field("", max_length=200)
    show_human: bool = True                 # 拒答卡是否展示「转人工客服」入口


class SupportConfigOut(BaseModel):
    """读取用：表单字段给【原始值】（避免把兜底值写回库），生效值另给一份供直接渲染。"""
    support_hotline: str = ""               # 后台原始值（空 = 未配置）
    reject_title: str = ""                  # 后台原始值（空 = 用默认文案）
    reject_hint: str = ""                   # 后台原始值（空 = 用默认文案）
    show_human: bool = True
    effective_hotline: str = ""              # 实际展示的热线
    hotline_from_env: bool = False           # True = 热线来自环境变量而非后台配置
    effective_reject_title: str = ""         # 实际展示的拒答标题（已回落默认）
    effective_reject_hint: str = ""          # 实际展示的拒答提示语（已回落默认）


# ---------------- 对话 ----------------
class SessionCreate(BaseModel):
    title: str = ""


class ChatMessageIn(BaseModel):
    content: str = Field(..., min_length=1)


# ---------------- 知识库 ----------------
class ChunkUpdateIn(BaseModel):
    content: str = Field(..., min_length=1)


# ---------------- 敏感词（企业自定义词表）----------------
class SensitiveWordIn(BaseModel):
    word: str = Field(..., min_length=1, max_length=64)
    allow_short: bool = False       # 短词（≤2字）豁免守卫：显式开启才生效，避免误杀
    note: str = ""


class SensitiveWordUpdateIn(BaseModel):
    enabled: bool | None = None
    allow_short: bool | None = None
    note: str | None = None


# ---------------- 用户管理 ----------------
class UserCreateIn(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=6)
    role: str = "customer"


class UserUpdateIn(BaseModel):
    role: str | None = None
    status: str | None = None
