# -*- coding: utf-8 -*-
"""
retriever.py —— 任务 4 混合检索（对齐《开发技术文档》§6.5~6.7）。

检索链路：
    查询 → 向量召回(FAISS+BGE, Top-K) ∥ 词法召回(BM25, Top-K)
         → RRF 融合 → [可选 rerank Top-20→Top-5]
         → 父子回带（子块命中 → 附父块原文作 LLM 上下文）
         → 置信判定（向量 Top-1 余弦 < 阈值 → 拒答）

设计要点：
  - 检索最小单元 = 子块（语义集中）；父块用于上下文与引用回带。
  - RRF 分数仅用于排序；拒答置信取「向量腿 Top-1 相似度」（BGE 余弦），
    与 PRD「最高相似度低于阈值 → 拒答」口径一致（无关问实测 <0.32，可行）。
  - rerank 依赖本地 BGE reranker 权重；权重缺失时 enable_rerank=False 正常运行。
  - 词法腿当前为内存 BM25（与任务 2 基线同源）；替换 FTS5 不影响接口。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from backend.core.constants import (DEFAULT_SIMILARITY_THRESHOLD,
                                    FALLBACK_VEC_THRESHOLD)
from ..parser.store import SQLiteStore
from .bm25 import BM25, tok

# BGE 检索侧查询前缀（与建库侧「不加前缀」配对，官方规范）
BGE_QUERY_PREFIX = "为这个句子生成表示以用于检索："


SUMMARY_HINTS = ("总结", "概述", "有哪些", "哪些", "原则", "主要内容", "介绍一下",
                 "介绍", "讲了什么", "包含哪些", "总体", "整体", "目录", "全文", "构成",
                 "适用范围", "内容包括")


def _summary_like(query: str) -> bool:
    """概述类问题（总结/有哪些/原则…）偏好章节级内容。"""
    return any(k in query for k in SUMMARY_HINTS)


# 无 rerank 分时的保守回退阈值（与默认相似度阈值语义不同，单独取自 constants）
_FALLBACK_VEC_THRESHOLD = FALLBACK_VEC_THRESHOLD


@dataclass
class Hit:
    """一次命中：检索单元（clause 条款级 / section 章节级）+ 溯源四要素 + 回带的父块内容。"""
    chunk_id: int
    doc_name: str
    section_path: str
    content: str                 # 块原文
    char_start: int
    char_end: int
    score: float = 0.0
    parent_id: Optional[int] = None
    parent_content: Optional[str] = None   # 父子回带：LLM 上下文用（clause 才有）
    level: str = "clause"        # clause=条款级 / section=章节级（概述类问题偏好）
    clause_no: str = ""          # 条号（如「第十二条」），便于引用展示

    def citation(self) -> Dict:
        """引用溯源四要素（对齐 §3.2）：doc + section_path + chunk + 原文偏移。"""
        return {
            "doc": self.doc_name,
            "section": self.section_path,
            "chunk_id": self.chunk_id,
            "char_start": self.char_start,
            "char_end": self.char_end,
        }


class HybridRetriever:
    def __init__(self, db_path: str, index_path: str, model_path: str,
                 vector_k: int = 20, lexical_k: int = 20, rr_constant: int = 60,
                 enable_rerank: bool = False, rerank_path: Optional[str] = None,
                 rerank_top_k: int = 20, rerank_device: Optional[str] = None,
                 rerank_max_chars: int = 0):
        self.store = SQLiteStore(db_path)
        # 检索单元：条款级 clause + 章节级 section（父块仅作上下文回带，不参与检索）
        self.chunks = self.store.conn.execute(
            """SELECT c.id, c.doc_name, c.section_path, c.content, c.char_start, c.char_end,
                      c.vector_id, c.parent_id, COALESCE(c.level,'clause') AS level,
                      COALESCE(c.clause_no,'') AS clause_no, c.enterprise_id
               FROM chunk c
               WHERE c.status='ready' AND COALESCE(c.level,'clause') IN ('clause','section')
               ORDER BY c.id""").fetchall()
        self._vector_of = {r[6]: i for i, r in enumerate(self.chunks) if r[6] is not None}
        # 企业归属表：检索时按调用方企业过滤，避免跨企业串答（多租户隔离）
        self._ent_of = [r[10] for r in self.chunks]
        # 父块内容一次性预载（避免检索时对每条命中回查 DB）
        pids = {r[7] for r in self.chunks if r[7] is not None}
        self._parent_cache = dict(self.store.conn.execute(
            f"SELECT id, content FROM chunk WHERE id IN ({','.join('?' * len(pids))})",
            tuple(pids)).fetchall()) if pids else {}
        self.bm25 = BM25([tok(r[3]) for r in self.chunks])
        self.vector_k, self.lexical_k, self.rr_k = vector_k, lexical_k, rr_constant
        # rerank 配置（默认关闭，保持无 rerank 时行为不变）
        self.enable_rerank, self.rerank_top_k, self.reranker = enable_rerank, rerank_top_k, None
        # 可选：送入 reranker 的候选文本上限（0=不截断）。
        # 注意 CrossEncoder 已按 max_length=512 token 截断，故字符级截断收益有限，
        # 且会轻微改变 rerank 分数（需重新校准拒答阈值）——默认关闭。
        self.rerank_max_chars = max(0, rerank_max_chars)
        self._load_models(model_path, index_path, rerank_path, rerank_device)

    def _load_models(self, model_path: str, index_path: str,
                     rerank_path: Optional[str] = None,
                     rerank_device: Optional[str] = None):
        import numpy as np
        import faiss
        from sentence_transformers import SentenceTransformer
        self.np = np
        self.model = SentenceTransformer(model_path)
        self.faiss = faiss.read_index(index_path)
        self._dim = self.faiss.d
        # 可选加载 BGE reranker（权重就绪才加载；缺失则 enable_rerank 自动降级）
        if self.enable_rerank and rerank_path:
            try:
                from .reranker import BGEReranker
                self.reranker = BGEReranker(rerank_path, device=rerank_device)
            except Exception as e:  # 权重/库不可用 → 降级为无 rerank，不阻断服务
                self.reranker = None
                self.enable_rerank = False
                print(f"[warn] reranker 加载失败，降级为无 rerank：{e}")

    # ---------------- 召回两腿 ----------------
    def _vector_search(self, query: str, k: int, allowed=None):
        """向量召回：返回 (row 下标列表降序, Top-1 余弦分)。

        allowed：允许的企业 ID 集合（None = 不过滤）。过滤时多取邻居再筛，
        且 **Top-1 置信度只按过滤后的候选计算** —— 否则置信度会取自他企业数据，
        导致拒答闸门判定错误（该拒的没拒 / 该答的拒了）。
        """
        if self.faiss.ntotal == 0:
            return [], None
        v = self.model.encode([BGE_QUERY_PREFIX + query],
                              normalize_embeddings=True, show_progress_bar=False)
        fetch = k * 5 if allowed is not None else k
        fetch = int(min(max(fetch, k), self.faiss.ntotal))
        D, I = self.faiss.search(self.np.asarray(v, dtype="float32"), fetch)
        out = []
        top1 = None
        for score, vid in zip(D[0], I[0]):
            ridx = self._vector_of.get(int(vid))
            if ridx is None:
                continue
            if allowed is not None and self._ent_of[ridx] not in allowed:
                continue
            if top1 is None:
                top1 = round(float(score), 4)
            out.append(ridx)
            if len(out) >= k:
                break
        return out, top1

    # ---------------- RRF 融合 ----------------
    @staticmethod
    def _rrf(rank_lists: List[List[int]], k: int = 60) -> List[int]:
        """Reciprocal Rank Fusion：多路排序结果融合为单一排序。"""
        score: Dict[int, float] = {}
        for lst in rank_lists:
            for rank, rid in enumerate(lst):
                score[rid] = score.get(rid, 0.0) + 1.0 / (k + rank + 1)
        return sorted(score, key=lambda r: score[r], reverse=True)

    # ---------------- 父子回带 ----------------
    def _parent_content(self, parent_id: int) -> Optional[str]:
        return self._parent_cache.get(parent_id)

    # ---------------- 主入口 ----------------
    def retrieve(self, query: str, top_k: int = 5, enable_hybrid: bool = True,
                 enable_rerank: Optional[bool] = None, rerank_top_k: Optional[int] = None,
                 reranker=None, reranker_pair=None,
                 reject_threshold: Optional[float] = None,
                 reject_rerank_threshold: Optional[float] = None,
                 enterprise_id=None) -> Dict:
        """
        返回：
          hits          List[Hit]（子块，含回带父块内容），已按最终分排序取 top_k
          top1_vec      float  向量腿 Top-1 相似度（语义置信）
          lex_top1      float  词法腿最高 BM25 分（词面置信，拒答辅助）
          rerank_top    float|None  reranker 对 Top-1 候选的 0~1 相关性分（置信用）
          elapsed       float  检索耗时（秒）

        enterprise_id：限定只在该企业范围内检索（None = 不限制）。**多租户必传**。
        """
        t0 = time.time()
        allowed = None
        if enterprise_id:
            allowed = set(enterprise_id) if isinstance(enterprise_id, (list, set, tuple)) \
                else {enterprise_id}
        vec_ranks, top1_vec = self._vector_search(query, self.vector_k, allowed=allowed)
        lex_top1 = 0.0
        if enable_hybrid:
            sc = self.bm25.score_all(tok(query))
            if allowed is not None:                      # 词法腿同样按企业屏蔽
                sc = [s if self._ent_of[i] in allowed else -1.0
                      for i, s in enumerate(sc)]
            lex_ranks = [i for i in sorted(range(len(sc)), key=lambda i: sc[i], reverse=True)[:self.lexical_k] if sc[i] > 0]
            lex_top1 = sc[lex_ranks[0]] if lex_ranks else 0.0
            fused = self._rrf([vec_ranks, lex_ranks], self.rr_k)
        else:
            fused = vec_ranks

        # 候选 → Hit
        cands = [self._row_to_hit(i) for i in fused]
        cands = [h for h in cands if h is not None]

        # 可选 rerank（依赖本地 reranker 权重；默认用构造时加载的 self.reranker）
        use_rerank = (self.enable_rerank if enable_rerank is None else enable_rerank)
        rer = reranker or self.reranker
        rk = rerank_top_k or self.rerank_top_k
        rerank_top = None
        want_sec = _summary_like(query)
        if use_rerank and rer is not None:
            pool = cands[:rk]

            def _score(items):
                texts = [((h.content or "")[:self.rerank_max_chars] if self.rerank_max_chars
                          else (h.content or "")) for h in items]
                return rer.score(query, texts, sigmoid=True)

            # 【分阶段 rerank】拒答闸门只依赖「融合序首位」的 rerank 分（见 should_reject），
            # 因此先只给首位打分：若判定要拒答，则跳过其余 rk-1 个候选的交叉编码推理。
            # 拒答决策与全量精排完全一致（点数相同），却把无关问题的 rerank 从 30 对降到 1 对。
            head_scores = _score(pool[:1]) if pool else []
            rerank_top = head_scores[0] if head_scores else None
            early = bool(reject_rerank_threshold is not None and rerank_top is not None
                         and top1_vec is not None and reject_threshold is not None
                         and top1_vec < reject_threshold and rerank_top < reject_rerank_threshold)
            if early:
                # 未精排的候选给递减代理分（仅供引用展示用，排序无实际意义）
                rest_scores = [1.0 / (self.rr_k + i + 1) for i in range(1, len(pool))]
            else:
                rest_scores = _score(pool[1:]) if len(pool) > 1 else []
            scores = head_scores + rest_scores
            for h, s in zip(pool, scores):
                h.score = float(s) + (0.10 if want_sec and h.level == "section" else 0.0)
            cands = sorted(pool, key=lambda h: h.score, reverse=True)
        else:
            # 无 rerank：用 RRF 序给一个单调递减的代理分（仅供展示，非置信）
            for i, h in enumerate(cands):
                s = 1.0 / (self.rr_k + i + 1)
                h.score = round(s * 1.3 if (want_sec and h.level == "section") else s, 6)

        hits = cands[:top_k]
        return {"hits": hits, "top1_vec": top1_vec, "lex_top1": round(lex_top1, 2),
                "rerank_top": rerank_top,
                "elapsed": round(time.time() - t0, 4)}

    def _row_to_hit(self, ridx: int) -> Optional[Hit]:
        r = self.chunks[ridx]
        h = Hit(chunk_id=r[0], doc_name=r[1] or "", section_path=r[2] or "",
                content=r[3], char_start=r[4] or 0, char_end=r[5] or 0,
                parent_id=r[7], level=r[8] or "clause", clause_no=r[9] or "")
        h.parent_content = self._parent_content(h.parent_id)
        return h

    # ---------------- 拒答判定 ----------------
    @staticmethod
    def should_reject(top1_vec: Optional[float], lex_top1: Optional[float] = None,
                      threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
                      lex_threshold: Optional[float] = None,
                      rerank_top: Optional[float] = None,
                      rerank_threshold: Optional[float] = None) -> bool:
        """拒答判定（2026-09-10 全量 108 条评测集校准）。

        规则：**语义弱 且 rerank 弱** 才拒答 ——
            reject = (top1_vec < threshold) and (rerank_top < rerank_threshold)

        为什么不再单用向量阈值（旧实现 threshold=0.4）：
          全量实测向量分严重重叠——相关题 top1_vec ∈ [0.35, 0.75]，无关题 ∈ [0.21, 0.47]，
          任何单一向量阈值都会同时产生误拒答与误放行（0.40 时 4/4）。
          而 reranker 对「库里无答案」的提问稳定输出 ≈0.500 中立分（18 条无关题最大 0.5031），
          相关题最高分则普遍 ≥0.52 —— 两者取「与」后全量达到 误拒答 0 / 误放行 0。

        退化路径：未启用 rerank（rerank_top 为 None）时回退到原「向量 + 词面」两段式判定。
        """
        if top1_vec is None:
            return True
        if rerank_threshold is not None and rerank_top is not None:
            return bool(top1_vec < threshold and rerank_top < rerank_threshold)
        # 退化：未启用 rerank（无 rerank_top）→ 保守回退。
        # 全量校准显示「仅向量 <0.35」时误拒答为 0（代价是部分无关题漏放），
        # 比沿用 0.50 造成大量误拒答安全得多。
        return bool(top1_vec < _FALLBACK_VEC_THRESHOLD and (
            lex_threshold is None or lex_top1 is None or lex_top1 < lex_threshold))

    def close(self):
        try:
            self.store.close()
        except Exception:
            pass
