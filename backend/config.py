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


# ---------- 安全默认值哨兵（批次 A）----------
# 非 dev/test 环境若仍在用这些内置默认值，启动即拒绝 —— 否则
#   · 公开的 SECRET_KEY 可被用来伪造任意用户/企业的 JWT；
#   · admin123 会让任何人一键登入管理员。
DEFAULT_SECRET_KEY = "dev-only-secret-change-me-please-32bytes!!"
WEAK_ADMIN_PASSWORDS = {"", "admin", "admin123", "admin1234", "admin12345", "123456",
                        "12345678", "password", "passw0rd", "kbase", "kbase123"}


class Settings:
    APP_ENV = env("APP_ENV", "dev")
    SECRET_KEY = env("SECRET_KEY", DEFAULT_SECRET_KEY)
    JWT_EXPIRE_MIN = int(env("JWT_EXPIRE_MIN", "1440"))
    CORS_ORIGINS = [o.strip() for o in env("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

    SQLITE_PATH = env("SQLITE_PATH", str(DATA / "app.db"))
    KB_DB_PATH = env("KB_DB_PATH", str(DATA / "kb_store.db"))
    FAISS_PATH = env("FAISS_PATH", str(DATA / "faiss.index"))
    BGE_MODEL_PATH = env("BGE_MODEL_PATH", r"F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master")
    BGE_RERANK_PATH = env("BGE_RERANK_PATH", r"F:\Qwen3_text\BAAI--bge-reranker-v2-m3\snapshots\master")

    MAX_FILE_SIZE_MB = int(env("MAX_FILE_SIZE_MB", "50"))
    # 单次上传的文件个数上限（防止一次请求塞大量文件耗尽内存/磁盘）
    MAX_UPLOAD_FILES = int(env("MAX_UPLOAD_FILES", "10"))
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

    @property
    def is_dev(self) -> bool:
        """dev / test 视为开发环境：不安全的默认值只告警，不阻断启动。"""
        return self.APP_ENV in ("dev", "test")

    def security_issues(self) -> list:
        """返回当前配置中的不安全项（启动自检用，详见 assert_production_secrets）。"""
        issues = []
        if self.SECRET_KEY == DEFAULT_SECRET_KEY:
            issues.append("SECRET_KEY 仍是代码内置默认值（公开串，可伪造任意用户/企业的 JWT）")
        elif len(self.SECRET_KEY) < 32:
            issues.append(f"SECRET_KEY 长度不足 32 位（当前 {len(self.SECRET_KEY)} 位）")
        if (self.DEFAULT_ADMIN_PASS or "").strip().lower() in WEAK_ADMIN_PASSWORDS:
            issues.append("DEFAULT_ADMIN_PASS 为弱口令（默认管理员账号按此口令建库）")
        if "*" in self.CORS_ORIGINS:
            issues.append("CORS_ORIGINS 含通配符 *，生产应收敛为实际前端域名")
        return issues

    def assert_production_secrets(self) -> None:
        """启动自检（由 backend.main 在进程启动时调用）。

        非 dev/test：存在不安全默认值 → 抛错拒绝启动（fail fast，避免"带病上线"）；
        dev/test：只打印告警，保持本地开发体验。
        """
        issues = self.security_issues()
        if not issues:
            return
        detail = "；".join(issues)
        if self.is_dev:
            print(f"[warn] 存在不安全默认配置（APP_ENV={self.APP_ENV}，生产环境将拒绝启动）：{detail}",
                  flush=True)
            return
        raise RuntimeError(
            f"[fatal] 生产环境安全检查未通过（APP_ENV={self.APP_ENV}）：{detail}。"
            "请在 backend/.env 中设置 ≥32 位的随机 SECRET_KEY 与强管理员口令后重启。")


settings = Settings()
