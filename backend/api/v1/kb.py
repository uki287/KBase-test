# -*- coding: utf-8 -*-
"""kb.py（api/v1）—— 知识库模块：上传/列表/详情/删除/分块管理/重试/文件级参数。

上传走 BackgroundTasks 异步入库（pending→processing→completed/failed），立即返回 task_id；
每个文档对应一条 task_status（GET /api/tasks/{task_id} 轮询 stage/progress）。
文件级参数（分块档位/提示词）随上传或单独保存，保存后按新参数重建该文件。
"""
from __future__ import annotations

import json
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile

from ...core import kb_service
from ...core.deps import require_role, current_ent, client_ip
from ...config import settings
from ...db import audit, get_conn
from ...response import AppError, ok
from ...schemas import ChunkUpdateIn

router = APIRouter(prefix="/kb", tags=["kb"])


def _parse_params(raw: str):
    """解析上传表单里的 params JSON；非法/空返回 None。"""
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


@router.post("/upload", response_model=None)
def upload(files: List[UploadFile] = File(...),
           params: str = Form(""),
           user: dict = Depends(require_role("admin")),
           background: BackgroundTasks = BackgroundTasks(),
           request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    if len(files) > settings.MAX_UPLOAD_FILES:   # 防止一次请求塞大量文件
        raise AppError(1000, f"一次最多上传 {settings.MAX_UPLOAD_FILES} 个文件")
    cfg = _parse_params(params)               # 应用于本次上传的所有文件
    docs, first_task = [], ""
    for f in files:
        name = f.filename or "未命名"
        try:
            # 限额读取（不再整文件入内存）；大小/格式不合法 → 单文件拒绝，不影响其余
            data = kb_service.read_upload(f)
            info = kb_service.upload_file(name, data, user["username"], cfg,
                                          enterprise_id=ent)
        except AppError as e:
            docs.append({"file_name": name, "status": "rejected", "message": e.message})
            continue
        if info.get("duplicate"):
            docs.append({"doc_id": info["doc_id"], "file_name": name,
                         "status": "skipped", "duplicate": True})
            continue
        docs.append({"doc_id": info["doc_id"], "file_name": name,
                     "status": "pending", "duplicate": False,
                     "task_id": info["task_id"]})
        audit(get_conn(), ent, user["username"], "document", str(info["doc_id"]),
              "upload", after=json.dumps({"file_name": name}, ensure_ascii=False),
              ip=ip)
        first_task = first_task or info["task_id"]
        background.add_task(kb_service.run_ingest, info["doc_id"], info["path"],
                            user["username"], info["task_id"], ent)
    return ok({"task_id": first_task, "docs": docs})


@router.get("", response_model=None)
def list_docs(keyword: str = "", status: str = "",
              page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
              user: dict = Depends(require_role("admin"))):
    return ok(kb_service.list_docs(keyword, status, page, size, current_ent(user)))


@router.get("/{doc_id}", response_model=None)
def get_doc(doc_id: int, user: dict = Depends(require_role("admin"))):
    return ok(kb_service.get_doc(doc_id, current_ent(user)))


@router.delete("/{doc_id}", response_model=None)
def delete_doc(doc_id: int, user: dict = Depends(require_role("admin")),
                request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    try:                                    # 删除后查不到，先留档文件名
        d = kb_service.get_doc(doc_id, ent) or {}
        before = json.dumps({"file_name": d.get("file_name", "")}, ensure_ascii=False)
    except Exception:
        before = ""
    res = kb_service.delete_doc(doc_id, ent)
    audit(get_conn(), ent, user["username"], "document", str(doc_id), "delete",
          before=before, ip=ip)
    return ok(res, message="文档已删除并重建索引")


@router.put("/{doc_id}/params", response_model=None)
def save_params(doc_id: int, body: dict,
                user: dict = Depends(require_role("admin")),
                background: BackgroundTasks = BackgroundTasks(),
                request: Request = None):
    """保存文件级分块参数与提示词 → 清空该文件知识块并按新参数重建（后台任务）。"""
    ent = current_ent(user)
    ip = client_ip(request)
    info = kb_service.save_doc_params(doc_id, body.get("params"), user["username"], ent)
    background.add_task(kb_service.run_ingest, info["doc_id"], info["path"],
                        user["username"], info["task_id"], ent)
    audit(get_conn(), ent, user["username"], "document", str(doc_id), "rebuild",
          after=json.dumps(body.get("params") or {}, ensure_ascii=False), ip=ip)
    return ok({"task_id": info["task_id"], "doc_id": doc_id},
              message="参数已保存，正在按新配置重建该文件…")


@router.get("/{doc_id}/chunks", response_model=None)
def list_chunks(doc_id: int, parent_only: bool = False,
                page: int = Query(1, ge=1), size: int = Query(100, ge=1, le=500),
                user: dict = Depends(require_role("admin"))):
    return ok(kb_service.list_chunks(doc_id, parent_only, page, size, current_ent(user)))


@router.post("/{doc_id}/retry", response_model=None)
def retry_doc(doc_id: int,
              user: dict = Depends(require_role("admin")),
              background: BackgroundTasks = BackgroundTasks(),
              request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    info = kb_service.retry_doc(doc_id, ent)
    background.add_task(kb_service.run_ingest, info["doc_id"], info["path"],
                        user["username"], info["task_id"], ent)
    audit(get_conn(), ent, user["username"], "document", str(doc_id), "retry", ip=ip)
    return ok({"task_id": info["task_id"], "doc_id": doc_id})


@router.put("/chunks/{chunk_id}", response_model=None)
def edit_chunk(chunk_id: int, body: ChunkUpdateIn,
               user: dict = Depends(require_role("admin")),
               request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    res = kb_service.update_chunk(chunk_id, body.content, ent)
    audit(get_conn(), ent, user["username"], "chunk", str(chunk_id), "update",
          after=json.dumps({"content_len": len(body.content)}, ensure_ascii=False),
          ip=ip)
    return ok(res, message="已更新并重建索引")


@router.delete("/chunks/{chunk_id}", response_model=None)
def remove_chunk(chunk_id: int, user: dict = Depends(require_role("admin")),
                    request: Request = None):
    ent = current_ent(user)
    ip = client_ip(request)
    res = kb_service.delete_chunk(chunk_id, ent)
    audit(get_conn(), ent, user["username"], "chunk", str(chunk_id), "delete", ip=ip)
    return ok(res, message="知识块已删除并重建索引")
