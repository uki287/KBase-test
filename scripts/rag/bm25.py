# -*- coding: utf-8 -*-
"""bm25.py —— 词法召回：内存 BM25（jieba 分词），与任务 2 基线同源可比。

生产规模说明：子块数万级以上时建议迁移 SQLite FTS5（jieba 预处理后入库）。
retriever 中词法腿以 `lexical_search()` 为单一接口，替换实现不影响上层。
"""
from __future__ import annotations

import math
from typing import Dict, List

try:
    import jieba
    jieba.setLogLevel(20)
    def tok(s: str) -> List[str]:
        return [w for w in jieba.lcut(s or "") if w.strip()]
except Exception:  # pragma: no cover
    def tok(s: str) -> List[str]:
        return [c for c in (s or "") if not c.isspace()]


class BM25:
    def __init__(self, docs: List[List[str]], k1: float = 1.5, b: float = 0.75):
        """docs: List[token list]（已分词）。"""
        self.docs = docs
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.dl = [len(d) for d in docs]
        self.avgdl = sum(self.dl) / self.n if self.n else 0.0
        df: Dict[str, int] = {}
        for d in docs:
            for t in set(d):
                df[t] = df.get(t, 0) + 1
        self.idf = {t: math.log(1 + (self.n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def score_all(self, q: List[str]) -> List[float]:
        scores = [0.0] * self.n
        for t in set(q):
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i, d in enumerate(self.docs):
                tf = d.count(t)
                if tf == 0:
                    continue
                denom = tf + self.k1 * (1 - self.b + self.b * self.dl[i] / self.avgdl)
                scores[i] += idf * (tf * (self.k1 + 1)) / denom
        return scores
