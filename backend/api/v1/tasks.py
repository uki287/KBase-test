# -*- coding: utf-8 -*-
"""tasks.py（api/v1）—— 任务模块：查询文档入库任务进度（前端轮询解析进度条）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.deps import require_role
from ...db import get_conn
from ...response import AppError, ok

router = APIRouter(prefix="/tasks", tags=["tasks"])

_COLS = ("task_id", "doc_id", "stage", "progress", "status",
         "retry_count", "error_msg", "created_at", "updated_at")


@router.get("/{task_id}", response_model=None)
def get_task(task_id: str, _: dict = Depends(require_role("admin"))):
    conn = get_conn()
    row = conn.execute("SELECT " + ",".join(_COLS) +
                       " FROM task_status WHERE task_id=?", (task_id,)).fetchone()
    conn.close()
    if row is None:
        raise AppError(1006, "任务不存在")
    return ok(dict(zip(_COLS, row)))


@router.get("", response_model=None)
def list_tasks(size: int = 20, _: dict = Depends(require_role("admin"))):
    conn = get_conn()
    rows = conn.execute(
        f"SELECT {','.join(_COLS)} FROM task_status ORDER BY id DESC LIMIT ?", (size,)).fetchall()
    conn.close()
    return ok([dict(zip(_COLS, r)) for r in rows])
