# -*- coding: utf-8 -*-
"""constants.py —— 检索阈值等跨模块共享默认值（唯一真源）。

数值来自 2026-09-10 全量 108 条评测校准：拒答 = 向量弱「且」精排弱。
"""

DEFAULT_SIMILARITY_THRESHOLD = 0.475      # 语义（向量）弱判定
DEFAULT_REJECT_RERANK_THRESHOLD = 0.505   # 精排弱判定
FALLBACK_VEC_THRESHOLD = 0.35             # 无 rerank 时的保守回退（语义不同，勿合并）
