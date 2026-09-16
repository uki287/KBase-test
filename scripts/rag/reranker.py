# -*- coding: utf-8 -*-
"""
reranker.py —— BGE reranker 加载与打分（对齐《开发技术文档》§6.6）。

模型：BAAI/bge-reranker-v2-m3（本地权重，路径取自 BGE_RERANK_PATH）。
作用：交叉编码器（cross-encoder），对 (query, passage) 对输出相关性分数，
     用于混合检索融合后 Top-20 → Top-5 精排，提升 Top-5 命中率
     （直接支撑 PRD「≥90%」指标）。

关键点（与 embedding 侧区分）：
- reranker 不需要 embedding 侧的「为这个句子生成表示以用于检索：」查询前缀。
- v2-m3 架构 = XLMRobertaForSequenceClassification，num_labels=1；
  CrossEncoder 对每对输出「单个 logit」（回归式），非 softmax 分布。
- 排序只需相对大小（用 raw logit）；需要 0~1 置信区间时用 sigmoid 归一化。
- 加载依赖 sentence_transformers.CrossEncoder（项目已装 3.1.1），无需 FlagEmbedding。
"""
from __future__ import annotations

import numpy as np
from typing import List, Optional


def _gpu_available() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


class BGEReranker:
    """bge-reranker-v2-m3 封装：对候选 (query, passage) 逐对打相关性分。"""

    def __init__(self, model_path: str, device: Optional[str] = None,
                 max_length: int = 512, batch_size: int = 32):
        from sentence_transformers import CrossEncoder
        self.device = device or ("cuda" if _gpu_available() else "cpu")
        # CrossEncoder 自动识别 XLMRobertaForSequenceClassification 结构
        self.model = CrossEncoder(model_path, max_length=max_length, device=self.device)
        self.batch_size = batch_size

    def score(self, query: str, passages: List[str], sigmoid: bool = True) -> List[float]:
        """对 (query, passage) 逐对打分，返回与 passages 等长的分数列表。

        sigmoid=True  → 归一化到 0~1（置信用，越大越相关）
        sigmoid=False → 原始 logit（排序用，正负无界但保序）
        passages 为空时返回空列表（不报错）。
        """
        if not passages:
            return []
        raw = [float(x) for x in self.model.predict(
            [[query, p] for p in passages], batch_size=self.batch_size,
            show_progress_bar=False, apply_softmax=False)]
        return raw if not sigmoid else (1.0 / (1.0 + np.exp(-np.array(raw)))).tolist()
