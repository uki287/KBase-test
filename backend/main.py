# -*- coding: utf-8 -*-
"""main.py —— 应用入口：FastAPI 实例、CORS、路由注册、启动建库。

启动：uvicorn backend.main:app --reload --port 8000  （工作目录 = KBase 根）
文档：http://localhost:8000/docs
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .db import init_db
from .response import register_handlers
from .api.v1 import auth, chat, config, debug, kb, logs, stats, tasks, users

# 启动自检：生产环境若仍在用内置默认 SECRET_KEY / 弱管理员口令，直接拒绝启动（批次 A）
settings.assert_production_secrets()

# 文档开关：dev 开放 /docs；非 dev（生产）关闭，避免暴露内部接口契约给终端
_DOCS = {} if settings.APP_ENV == "dev" else \
    {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="企业知识库智能客服 API", version="1.0.0", **_DOCS)

app.add_middleware(
    CORSMiddleware, allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)

register_handlers(app)

app.include_router(auth.router, prefix="/api")
app.include_router(config.router, prefix="/api")
app.include_router(kb.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(stats.router, prefix="/api")
app.include_router(logs.router, prefix="/api")
app.include_router(debug.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(tasks.router, prefix="/api")


@app.on_event("startup")
def startup():
    init_db()                       # 建表 + 默认企业/管理员/配置
    _warmup_retriever()             # 预热检索模型（消除首条请求 10s+ 冷启动与首调异常）


def _warmup_retriever() -> None:
    """启动即加载 BGE 向量/重排模型并跑一次检索。

    懒加载会让「进程首条请求」承担模型加载（实测 ~12s）且在 to_thread 下偶发异常；
    启动时预热后，用户侧首条提问即为稳态延迟。失败只告警、不阻断启动。
    """
    try:
        from .core.rag_service import get_retriever, retrieve
        get_retriever()
        retrieve("预热", top_k=1)
        print("[startup] 检索模型预热完成", flush=True)
    except Exception as e:           # 空库/模型缺失等 → 不阻断服务启动
        print(f"[startup] 检索预热跳过：{e}", flush=True)


@app.get("/health", response_model=None)
def health():
    return {"code": 0, "message": "ok", "data": {"status": "up"}}
