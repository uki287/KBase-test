# -*- coding: utf-8 -*-
"""tasks.py（api/v1）—— 任务模块：查询文档入库任务进度（前端轮询解析进度条）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ...core.deps import current_ent, require_role
from ...db import get_conn
from ...response import AppError, ok

router = APIRouter(prefix="/tasks", tags=["tasks"])

_COLS = ("task_id", "doc_id", "stage", "progress", "status",
         "retry_count", "error_msg", "created_at", "updated_at")


@router.get("/{task_id}", response_model=None)
def get_task(task_id: str, user: dict = Depends(require_role("admin"))):
    ent = current_ent(user)
    conn = get_conn()
    row = conn.execute("SELECT " + ",".join(_COLS) +
                       " FROM task_status WHERE task_id=? AND enterprise_id=?",
                       (task_id, ent)).fetchone()
    conn.close()
    if row is None:
        raise AppError(1006, "任务不存在")
    return ok(dict(zip(_COLS, row)))


@router.get("", response_model=None)
def list_tasks(size: int = 20, user: dict = Depends(require_role("admin"))):
    ent = current_ent(user)
    conn = get_conn()
    rows = conn.execute(
        f"SELECT {','.join(_COLS)} FROM task_status WHERE enterprise_id=? "
        f"ORDER BY id DESC LIMIT ?", (ent, size)).fetchall()
    conn.close()
    return ok([dict(zip(_COLS, r)) for r in rows])
