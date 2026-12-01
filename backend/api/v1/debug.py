# -*- coding: utf-8 -*-
"""debug.py（api/v1）—— 命中测试调试台（纯只读诊断）。

POST /api/debug/hit-test {query}
  → 展示一条问题在检索链路的完整内部决策：命中了哪些块、各置信度、
    是否拒答及原因、生效的检索参数、命中文档的文件级配置（分块档位/是否带提示词）。
不写入任何数据，供客服/管理员自查"为什么这么答/为什么答错"。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[3]          # api/v1/debug.py -> KBase
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ...config import settings
from ...core.deps import current_ent, require_role
from ...core import rag_service
from ...db import fetch_one, get_conn
from ...response import AppError, ok

router = APIRouter(prefix="/debug", tags=["debug"])
_READONLY = require_role("admin", "cs")


class HitTestIn(BaseModel):
    query: str
    top_k: Optional[int] = None


def _doc_params_map(ent: str):
    """doc 名（含/去扩展名）→ 文件级 params 摘要（仅当前企业）。"""
    from scripts.parser.store import SQLiteStore
    store = SQLiteStore(settings.KB_DB_PATH, ent)
    try:
        rows = store.conn.execute(
            "SELECT file_name, params FROM document "
            "WHERE enterprise_id=? AND params IS NOT NULL AND params != ''",
            (ent,)).fetchall()
    finally:
        store.close()
    m = {}
    for fn, raw in rows:
        try:
            p = json.loads(raw) or {}
        except Exception:
            p = {}
        m[fn] = m[os.path.splitext(fn)[0]] = p
    return m


@router.post("/hit-test", response_model=None)
def hit_test(body: HitTestIn, user: dict = Depends(_READONLY)):
    if not body.query or not body.query.strip():
        raise AppError(1000, "请输入要测试的问题")
    ent = current_ent(user)
    k = body.top_k if body.top_k and body.top_k > 0 else rag_service.top_k(ent)
    r, refused, reason = rag_service.retrieve(body.query.strip(), k, ent)
    cfg = fetch_one(get_conn(), "SELECT top_k,similarity_threshold,enable_hybrid,"
                    "enable_rerank,rerank_top_k FROM config_retrieval WHERE enterprise_id=?",
                    (ent,))
    docp = _doc_params_map(ent)

    seen = set()
    doc_files = []
    hits = []
    for h in r["hits"]:
        body_txt = (h.parent_content or h.content or "")
        hits.append({
            "chunk_id": h.chunk_id, "doc_name": h.doc_name,
            "section_path": h.section_path, "level": h.level,
            "clause_no": h.clause_no or "", "score": round(float(h.score), 4),
            "content_len": len(h.content),
            "ctx_len": len(body_txt),
            "excerpt": body_txt[:260],
        })
        if h.doc_name not in seen:
            seen.add(h.doc_name)
            p = docp.get(h.doc_name) or {}
            doc_files.append({
                "doc_name": h.doc_name,
                "file_params": {kk: p.get(kk) for kk in
                                ("mode", "chunk_size", "overlap", "parent_chunk_size")},
                "has_prompt": bool((p.get("prompt") or "").strip()),
            })
    return ok({
        "query": body.query.strip(), "top_k": k,
        "params": {kk: cfg[kk] if cfg else None for kk in
                   ("top_k", "similarity_threshold", "enable_hybrid", "enable_rerank", "rerank_top_k")},
        "refused": bool(refused), "reason": reason,
        "top1_vec": r["top1_vec"], "lex_top1": r["lex_top1"],
        "rerank_top": r.get("rerank_top"), "elapsed": r.get("elapsed"),
        "hit_count": len(r["hits"]),
        "doc_files": doc_files, "hits": hits,
    })
