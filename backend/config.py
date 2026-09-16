# -*- coding: utf-8 -*-
"""config.py —— 配置中心：读取 .env（同目录或项目根）与默认值，全局常量。

密钥不进代码库：SECRET_KEY 等敏感项从 .env 读取，缺失时给开发期默认值并打印告警。
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # E:/workbuddy-space/KBase
DATA = ROOT / "data"


def _load_env():
    """极简 .env 加载（避免额外依赖），同名变量以系统环境为准。"""
    p = ROOT / "backend" / ".env"
    if not p.exists():
        p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def env(key: str, default: str) -> str:
    return os.environ.get(key, default)


class Settings:
    APP_ENV = env("APP_ENV", "dev")
    SECRET_KEY = env("SECRET_KEY", "dev-only-secret-change-me-please-32bytes!!")
    JWT_EXPIRE_MIN = int(env("JWT_EXPIRE_MIN", "1440"))
    CORS_ORIGINS = [o.strip() for o in env("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

    SQLITE_PATH = env("SQLITE_PATH", str(DATA / "app.db"))
    KB_DB_PATH = env("KB_DB_PATH", str(DATA / "kb_store.db"))
    FAISS_PATH = env("FAISS_PATH", str(DATA / "faiss.index"))
    BGE_MODEL_PATH = env("BGE_MODEL_PATH", r"F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master")
    BGE_RERANK_PATH = env("BGE_RERANK_PATH", r"F:\Qwen3_text\BAAI--bge-reranker-v2-m3\snapshots\master")

    MAX_FILE_SIZE_MB = int(env("MAX_FILE_SIZE_MB", "50"))
    DEFAULT_ADMIN_USER = env("DEFAULT_ADMIN_USER", "admin")
    DEFAULT_ADMIN_PASS = env("DEFAULT_ADMIN_PASS", "admin123")
    DEFAULT_ENTERPRISE = env("DEFAULT_ENTERPRISE", "默认企业")

    # 客服热线（转人工时展示/复制；可用环境变量 SUPPORT_HOTLINE 覆盖）
    SUPPORT_HOTLINE = env("SUPPORT_HOTLINE", "400-000-0000（示例，请在 backend/.env 中配置 SUPPORT_HOTLINE）")
    # 多轮上下文：带入最近 N 轮问答历史
    CHAT_HISTORY_ROUNDS = int(env("CHAT_HISTORY_ROUNDS", "3"))
    CHAT_HISTORY_MAX_CHARS = int(env("CHAT_HISTORY_MAX_CHARS", "300"))
    # 单次回答生成上限（tokens）：0=不限制（默认）。
    # 注意：对「推理型」模型设上限会先被思考 token 吃光，导致正文为空 —— 实测踩坑，
    # 故默认关闭；仅对确认非推理的模型才建议开启。
    LLM_MAX_TOKENS = int(env("LLM_MAX_TOKENS", "0"))

    # 单企业部署：全局配置挂在固定 enterprise_id 上，保留字段便于未来多租户
    ENTERPRISE_ID = "ENT_DEFAULT"


settings = Settings()
