# -*- coding: utf-8 -*-
"""rag_service.py —— 检索服务：懒加载 HybridRetriever（单例），复用已建知识库。

知识库 = data/kb_store.db + data/faiss.index + BGE 模型；检索参数来自 config_retrieval。
首问前加载（避免冷启动超时），之后复用，禁止每次请求重复加载模型。
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]          # backend/core -> KBase
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ..config import settings                       # backend.config
from ..db import fetch_one, get_conn
from ..response import AppError
from .constants import (DEFAULT_REJECT_RERANK_THRESHOLD,
                        DEFAULT_SIMILARITY_THRESHOLD)

_retriever = None
_embed = None
_index_sig = None          # 构建 _retriever 时的索引文件指纹 (mtime_ns, size)
_build_lock = threading.Lock()


def _index_signature():
    """索引文件指纹：文件被重建/替换（含脚本侧重建）后指纹变化 → 检索器重建。

    仅 invalidate() 置 None 时，进程外改库（脚本重建索引）或"删除后尚未失效"
    的短窗口会让旧实例继续服务；比对指纹可消除这类陈旧读。
    """
    try:
        st = os.stat(settings.FAISS_PATH)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _cfg(enterprise_id: Optional[str] = None):
    """取该企业的检索配置行（多租户：配置按企业隔离）。"""
    return fetch_one(get_conn(), "SELECT * FROM config_retrieval WHERE enterprise_id=?",
                     (enterprise_id or settings.ENTERPRISE_ID,))


def doc_prompts(names, limit: int = 3, max_chars: int = 300,
                enterprise_id: Optional[str] = None) -> str:
    """查询命中文档配置的【文件提示词】（限量限长，防多文件提示词冲突/超长）。

    命中 chunk.doc_name 与 document.file_name 的差异做兼容（去扩展名匹配）。
    只读取该企业自己的文档配置。返回拼好的附加指引文本；无则返回空串。
    """
    from scripts.parser.store import SQLiteStore
    store = SQLiteStore(settings.KB_DB_PATH, enterprise_id or settings.ENTERPRISE_ID)
    try:
        rows = store.conn.execute(
            "SELECT file_name, params FROM document "
            "WHERE enterprise_id=? AND params IS NOT NULL AND params != ''",
            (store.enterprise_id,)).fetchall()
    finally:
        store.close()
    lookup = {}
    for fn, raw in rows:
        try:
            p = json.loads(raw) or {}
        except Exception:
            continue
        pr = (p.get("prompt") or "").strip()
        if not pr:
            continue
        lookup[fn] = lookup[os.path.splitext(fn)[0]] = pr
    parts, seen = [], set()
    for nm in names:
        pr = lookup.get(nm)
        if not pr or pr in seen:
            continue
        seen.add(pr)
        parts.append("- " + pr[:max_chars])
        if len(parts) >= limit:
            break
    return "\n".join(parts)


def get_retriever():
    global _retriever, _index_sig
    sig = _index_signature()
    if _retriever is not None and sig == _index_sig:
        return _retriever
    # 并发下只让一个协程/线程重建，其余等锁后直接复用（避免重复加载模型）
    with _build_lock:
        sig = _index_signature()
        if _retriever is not None and sig == _index_sig:
            return _retriever
        from scripts.parser.store import SQLiteStore
        from scripts.rag.retriever import HybridRetriever

        # 空库（或索引缺失）时直接 3002，避免构造期读空/缺索引崩溃
        probe = SQLiteStore(settings.KB_DB_PATH)
        n = probe.conn.execute(
            "SELECT COUNT(*) FROM chunk WHERE parent_id IS NOT NULL").fetchone()[0]
        probe.close()
        if not n:
            raise AppError(3002, "知识库未就绪（空库或未构建完成）")

        cfg = fetch_one(get_conn(), "SELECT * FROM config_retrieval WHERE enterprise_id=?",
                        (settings.ENTERPRISE_ID,))
        enable_rerank = bool(cfg["enable_rerank"]) if cfg else True
        rerank_top_k = int(cfg["rerank_top_k"]) if cfg else 20
        _retriever = HybridRetriever(
            settings.KB_DB_PATH, settings.FAISS_PATH, settings.BGE_MODEL_PATH,
            enable_rerank=enable_rerank, rerank_path=settings.BGE_RERANK_PATH,
            rerank_top_k=rerank_top_k,
        )
        _index_sig = sig
        return _retriever


def invalidate():
    """KB 变更（上传/删除/编辑）后使检索器失效，下次请求重建。

    索引文件指纹同时参与判定：即使漏调本函数，文件被替换后也会自动重建。
    """
    global _retriever
    _retriever = None


def embed_model():
    """建索引用编码器：优先复用已加载检索器的 model，否则进程内缓存单例。"""
    global _embed
    if _retriever is not None:
        return _retriever.model
    if _embed is None:
        from sentence_transformers import SentenceTransformer
        _embed = SentenceTransformer(settings.BGE_MODEL_PATH)
    return _embed


def _dedup_by_parent(hits, limit: int):
    """去重：按【文本指纹】保留不同内容块，避免同源碎片 / section 与其 clause
    同内容重复占坑；不足 limit 时用重复项补齐，保证召回条数不减少。
    """
    out, seen, rest = [], set(), []
    for h in hits:
        body = h.parent_content or h.content or ""
        key = (h.doc_name, body[:80])
        if key not in seen:
            seen.add(key)
            out.append(h)
        else:
            rest.append(h)
    if len(out) < limit:
        out += rest
    return out[:limit]


def retrieve(query: str, top_k: int = 5, enterprise_id: Optional[str] = None):
    """检索 + 拒答判定，返回 (hits, refused, reason)。

    enterprise_id：**多租户必传** —— 限定只在该企业知识库范围内检索，
    否则会拿别企业的文档作答（跨企业串答）。
    """
    retr = get_retriever()
    if not retr.chunks:
        raise AppError(3002, "知识库未就绪（空库或未构建完成）")
    cfg = _cfg(enterprise_id)
    threshold = float(cfg["similarity_threshold"]) if cfg else DEFAULT_SIMILARITY_THRESHOLD
    try:
        rerank_threshold = float(cfg["reject_rerank_threshold"])
    except Exception:
        rerank_threshold = DEFAULT_REJECT_RERANK_THRESHOLD
    enable_hybrid = bool(cfg["enable_hybrid"]) if cfg else True
    enable_rerank = bool(cfg["enable_rerank"]) if cfg else True
    rerank_top_k = int(cfg["rerank_top_k"]) if cfg else 20
    # 先多召回（3 倍），再按父块去重收敛到 top_k —— 提升信息覆盖度
    # 同时把拒答阈值传入，使检索阶段可「分阶段 rerank」：判定拒答即跳过其余候选推理
    r = retr.retrieve(query, top_k=max(top_k * 3, top_k + 10),
                      enable_hybrid=enable_hybrid,
                      reject_threshold=threshold,
                      reject_rerank_threshold=rerank_threshold,
                      enable_rerank=enable_rerank, rerank_top_k=rerank_top_k,
                      enterprise_id=enterprise_id)
    r["hits"] = _dedup_by_parent(r["hits"], top_k)
    # 拒答闸门：语义弱「且」rerank 弱才拒（全量 108 条校准为 误拒答0/误放行0）
    refused = retr.should_reject(r["top1_vec"], r["lex_top1"], threshold,
                                 rerank_top=r["rerank_top"],
                                 rerank_threshold=rerank_threshold)
    return r, refused, ("low_similarity" if refused else None)


def top_k(enterprise_id: Optional[str] = None) -> int:
    cfg = _cfg(enterprise_id)
    return int(cfg["top_k"]) if cfg else 5
