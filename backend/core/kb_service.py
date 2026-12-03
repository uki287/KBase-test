# -*- coding: utf-8 -*-
"""kb_service.py —— 知识库服务：上传/入库/删除/分块管理的业务编排。

复用 scripts/parser 管线（解析→分块→落库→向量化），FAISS 采用【追加】语义；
删除/编辑后触发全量重建（向量不持久化，重编码剩余子块）。
任何 KB 变更后调用 rag_service.invalidate()，使在线检索器下次重建。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]          # backend/core -> KBase
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ..config import settings
from ..db import fetch_one, get_conn
from ..response import AppError
from . import rag_service

from scripts.parser.pipeline import ingest_file, rebuild_index, vectorize
from scripts.parser.splitter import ParentChildSplitter
from scripts.parser.store import SQLiteStore

SUPPORTED = ("pdf", "docx", "md", "txt")
UPLOAD_DIR = ROOT / "data" / "uploads"
DOC_COLS = ("doc_id", "file_name", "file_type", "file_size", "file_hash",
            "storage_path", "status", "chunk_count", "created_at",
            "created_by", "error_msg", "params")


def _store(enterprise_id: Optional[str] = None) -> SQLiteStore:
    """打开知识库存储。**enterprise_id 决定文档/知识块的隔离域**（多租户关键）。"""
    return SQLiteStore(settings.KB_DB_PATH, enterprise_id or settings.ENTERPRISE_ID)


def _row_doc(row) -> dict:
    d = dict(zip(DOC_COLS, row))
    try:
        d["params"] = json.loads(d["params"]) if d.get("params") else None
    except Exception:
        d["params"] = None
    return d


# ---------------- 任务跟踪（app.db task_status）----------------

def create_task(doc_id: int, username: str, enterprise_id: Optional[str] = None) -> str:
    task_id = f"t-{uuid.uuid4().hex[:10]}"
    conn = get_conn()
    conn.execute(
        "INSERT INTO task_status(task_id,enterprise_id,doc_id,stage,status) VALUES(?,?,?,?,?)",
        (task_id, enterprise_id or settings.ENTERPRISE_ID, doc_id, "queued", "pending"))
    conn.commit()
    conn.close()
    return task_id


def update_task(task_id: str, status: Optional[str] = None, stage: Optional[str] = None,
                progress: Optional[int] = None, error_msg: Optional[str] = None):
    if not task_id:
        return
    sets, params = [], []
    for col, val in (("status", status), ("stage", stage),
                     ("progress", progress), ("error_msg", error_msg)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(val)
    if not sets:
        return
    conn = get_conn()
    conn.execute(f"UPDATE task_status SET {','.join(sets)}, updated_at=CURRENT_TIMESTAMP "
                 f"WHERE task_id=?", params + [task_id])
    conn.commit()
    conn.close()


def _splitter() -> ParentChildSplitter:
    """全局默认分块器（文件未自定义参数时使用）。"""
    return _splitter_for(None)


def _splitter_for(params: Optional[dict],
                  enterprise_id: Optional[str] = None) -> ParentChildSplitter:
    """按文件级 params 构造分块器；字段缺失/非法时回退全局配置中心值。"""
    cfg = fetch_one(get_conn(), "SELECT chunk_size,chunk_overlap,parent_chunk_size "
                    "FROM config_retrieval WHERE enterprise_id=?",
                    (enterprise_id or settings.ENTERPRISE_ID,))
    g = {"chunk_size": int(cfg["chunk_size"]) if cfg else 512,
         "overlap": int(cfg["chunk_overlap"]) if cfg else 64,
         "parent_chunk_size": int(cfg["parent_chunk_size"]) if cfg else 1536}
    p = params or {}

    def num(key: str):
        v = p.get(key)
        return int(v) if isinstance(v, (int, float)) and v > 0 else g[key]
    return ParentChildSplitter(
        chunk_size=num("chunk_size"), overlap=num("overlap"),
        parent_chunk_size=num("parent_chunk_size"),
    )


def read_upload(upload, max_bytes: Optional[int] = None) -> bytes:
    """限额读取上传内容（批次 A）。

    此前由路由层 `f.file.read()` 整文件读进内存，之后才判大小 —— 大文件/多变体
    可把进程内存打满。改为：最多读 max_bytes+1 字节，超出即拒绝，绝不整文件入内存。
    """
    limit = max_bytes if max_bytes is not None else settings.MAX_FILE_SIZE_MB * 1024 * 1024
    data = upload.file.read(limit + 1)
    if data is None:
        data = b""
    if len(data) > limit:
        raise AppError(2002, f"文件超过 {limit // (1024 * 1024)}MB 限制")
    return data


def upload_file(filename: str, data: bytes, username: str,
                params: Optional[dict] = None,
                enterprise_id: Optional[str] = None) -> Dict:
    """校验 → 落盘 → 查重 → 预建文档(pending)。返回入库信息或 duplicate 标记。

    params：该文件的划分参数与提示词（可选），随文档保存，入库时生效。
    查重按企业维度（同文件在另一企业不算重复）。
    """
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED:
        raise AppError(2001, f"不支持的文件类型: {filename}")
    if len(data) > settings.MAX_FILE_SIZE_MB * 1024 * 1024:
        raise AppError(2002, f"文件超过 {settings.MAX_FILE_SIZE_MB}MB 限制")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = str(UPLOAD_DIR / f"{int(time.time() * 1000)}_{Path(filename).name}")
    Path(path).write_bytes(data)
    fh = hashlib.sha256(data).hexdigest()

    store = _store(enterprise_id)
    try:
        existing = store.find_by_hash(fh)
        if existing is not None:
            return {"duplicate": True, "doc_id": existing, "file_name": filename}
        doc_id = store.insert_document(filename, ext, len(data), fh, path)
        if params:
            store.conn.execute("UPDATE document SET params=? WHERE id=?",
                               (json.dumps(params, ensure_ascii=False), doc_id))
            store.conn.commit()
        store.set_doc_created_by(doc_id, username)
        store.set_doc_status(doc_id, "pending")
        task_id = create_task(doc_id, username, enterprise_id)
        return {"duplicate": False, "doc_id": doc_id, "file_name": filename,
                "path": path, "task_id": task_id}
    finally:
        store.close()


def run_ingest(doc_id: int, path: str, username: str = "", task_id: str = "",
               enterprise_id: Optional[str] = None) -> None:
    """后台任务：pending → processing → 解析分块入库 → 追加向量 → completed / failed。

    task_id 非空时同步推进 app.db task_status（stage/progress），供 /tasks/{id} 轮询。
    """
    update_task(task_id, status="processing", stage="parsing", progress=10)
    store = _store(enterprise_id)
    try:
        row = store.get_document(doc_id)
        origin = Path(row[1]).stem if row else Path(path).stem   # 原始上传名（去时间戳前缀）
        store.set_doc_status(doc_id, "processing")
        # 文件级参数优先，否则用全局默认（配置中心）
        params = {}
        try:
            prow = store.conn.execute("SELECT params FROM document WHERE id=? AND enterprise_id=?",
                                      (doc_id, store.enterprise_id)).fetchone()
            if prow and prow[0]:
                params = json.loads(prow[0]) or {}
        except Exception:
            params = {}
        r = ingest_file(store, path, _splitter_for(params, enterprise_id),
                        doc_id=doc_id, doc_name=origin)
        if r.get("error") or r.get("skipped"):
            err = r.get("error") or f"skipped:{r.get('skipped')}"
            store.set_doc_status(doc_id, "failed", err)
            update_task(task_id, status="failed", error_msg=err)
            return
        update_task(task_id, stage="embedding", progress=60)
        v = vectorize(store, rag_service.embed_model(), settings.FAISS_PATH)
        if v.get("error"):
            raise RuntimeError(v["error"])
        store.set_doc_status(doc_id, "completed")
        update_task(task_id, status="completed", stage="done", progress=100)
        rag_service.invalidate()                     # 在线检索器感知新库
    except Exception as e:
        err = str(e)[:500]
        store.set_doc_status(doc_id, "failed", err)
        update_task(task_id, status="failed", error_msg=err)
    finally:
        store.close()


def list_docs(keyword: str = "", status: str = "", page: int = 1, size: int = 20,
              enterprise_id: Optional[str] = None) -> Dict:
    store = _store(enterprise_id)
    try:
        cond, params = ["enterprise_id=?"], [store.enterprise_id]
        if keyword:
            cond.append("file_name LIKE ?")
            params.append(f"%{keyword}%")
        if status:
            cond.append("status=?")
            params.append(status)
        where = f"WHERE {' AND '.join(cond)}" if cond else ""
        sel = "id,file_name,file_type,file_size,file_hash,storage_path,status," \
              "chunk_count,created_at,created_by,error_msg,params"
        total = store.conn.execute(
            f"SELECT COUNT(*) FROM document {where}", params).fetchone()[0]
        rows = store.conn.execute(
            f"SELECT {sel} FROM document {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            params + [size, (page - 1) * size]).fetchall()
        return {"total": total, "page": page, "size": size,
                "items": [_row_doc(r) for r in rows]}
    finally:
        store.close()


def _owned_doc(store, doc_id: int):
    """取本企业内的文档行；不属于本企业一律按「不存在」处理（不泄露存在性）。"""
    return store.conn.execute(
        "SELECT id,file_name,file_type,file_size,file_hash,storage_path,status,chunk_count,"
        "created_at,created_by,error_msg,params FROM document WHERE id=? AND enterprise_id=?",
        (doc_id, store.enterprise_id)).fetchone()


def get_doc(doc_id: int, enterprise_id: Optional[str] = None) -> dict:
    store = _store(enterprise_id)
    try:
        row = _owned_doc(store, doc_id)
        if row is None:
            raise AppError(2003, "文档不存在")
        doc = _row_doc(row)
        parents = store.conn.execute(
            "SELECT COUNT(*) FROM chunk WHERE doc_id=? AND parent_id IS NULL",
            (doc_id,)).fetchone()[0]
        children = store.conn.execute(
            "SELECT COUNT(*) FROM chunk WHERE doc_id=? AND parent_id IS NOT NULL",
            (doc_id,)).fetchone()[0]
        doc["parent_count"], doc["child_count"] = parents, children
        return doc
    finally:
        store.close()


def delete_doc(doc_id: int, enterprise_id: Optional[str] = None) -> Dict:
    """删除文档（级联 chunk/向量映射/FTS）→ FAISS 全量重建 → 检索器失效。"""
    store = _store(enterprise_id)
    try:
        if _owned_doc(store, doc_id) is None:
            raise AppError(2003, "文档不存在")
        store.delete_document(doc_id)
        res = rebuild_index(store, rag_service.embed_model(), settings.FAISS_PATH)
        rag_service.invalidate()
        return res
    finally:
        store.close()


def list_chunks(doc_id: int, parent_only: bool = False,
                page: int = 1, size: int = 100,
                enterprise_id: Optional[str] = None) -> Dict:
    store = _store(enterprise_id)
    try:
        if _owned_doc(store, doc_id) is None:
            raise AppError(2003, "文档不存在")
        cond, params = ["doc_id=?"], [doc_id]
        if parent_only:
            cond.append("parent_id IS NULL")
        where = " AND ".join(cond)
        total = store.conn.execute(f"SELECT COUNT(*) FROM chunk WHERE {where}",
                                   params).fetchone()[0]
        rows = store.conn.execute(
            f"""SELECT id,parent_id,chunk_index,content,doc_name,section_path,
                       char_start,char_end,status FROM chunk WHERE {where}
                ORDER BY id LIMIT ? OFFSET ?""",
            params + [size, (page - 1) * size]).fetchall()
        return {"total": total, "items": [
            {"chunk_id": r[0], "parent_id": r[1], "chunk_index": r[2], "content": r[3],
             "doc_name": r[4], "section_path": r[5], "char_start": r[6],
             "char_end": r[7], "status": r[8]} for r in rows]}
    finally:
        store.close()


def update_chunk(chunk_id: int, content: str,
                 enterprise_id: Optional[str] = None) -> Dict:
    """编辑块内容 → 全量重建向量索引（内容变更需重编码该块向量）。"""
    store = _store(enterprise_id)
    try:
        if store.conn.execute("SELECT 1 FROM chunk WHERE id=? AND enterprise_id=?",
                              (chunk_id, store.enterprise_id)).fetchone() is None:
            raise AppError(2003, "知识块不存在")
        store.update_chunk(chunk_id, content, status="ready")
        res = rebuild_index(store, rag_service.embed_model(), settings.FAISS_PATH)
        rag_service.invalidate()
        return res
    finally:
        store.close()


def delete_chunk(chunk_id: int, enterprise_id: Optional[str] = None) -> Dict:
    store = _store(enterprise_id)
    try:
        if store.conn.execute("SELECT 1 FROM chunk WHERE id=? AND enterprise_id=?",
                              (chunk_id, store.enterprise_id)).fetchone() is None:
            raise AppError(2003, "知识块不存在")
        store.delete_chunk(chunk_id)
        res = rebuild_index(store, rag_service.embed_model(), settings.FAISS_PATH)
        rag_service.invalidate()
        return res
    finally:
        store.close()


def retry_doc(doc_id: int, enterprise_id: Optional[str] = None) -> dict:
    store = _store(enterprise_id)
    try:
        row = _owned_doc(store, doc_id)
        if row is None:
            raise AppError(2003, "文档不存在")
        store.delete_doc_chunks(doc_id)      # 旧块作废：否则重试会在原块之上重复入库（块数翻倍）
        store.set_doc_status(doc_id, "pending")
        task_id = create_task(doc_id, "admin", enterprise_id)
        return {"doc_id": doc_id, "path": row[5], "task_id": task_id}
    finally:
        store.close()


def save_doc_params(doc_id: int, params: Optional[dict], username: str = "",
                    enterprise_id: Optional[str] = None) -> Dict:
    """保存文件级划分参数与提示词 → 清空该文档知识块并触发按新参数重建。

    params 传 None/{} 表示恢复"跟随全局"（删除自定义）。
    返回任务信息（由调用方放入 BackgroundTasks 执行 run_ingest 重建）。
    """
    store = _store(enterprise_id)
    path = ""
    try:
        row = _owned_doc(store, doc_id)
        if row is None:
            raise AppError(2003, "文档不存在")
        path = row[5]
        raw = json.dumps(params, ensure_ascii=False) if params else None
        store.conn.execute("UPDATE document SET params=? WHERE id=?", (raw, doc_id))
        store.conn.commit()
        store.delete_doc_chunks(doc_id)               # 旧块作废，等待按新参数重入库
    finally:
        store.close()
    store = _store(enterprise_id)
    try:
        store.set_doc_status(doc_id, "pending")
    finally:
        store.close()
    task_id = create_task(doc_id, username or "admin", enterprise_id)
    return {"doc_id": doc_id, "path": path, "task_id": task_id}
