# -*- coding: utf-8 -*-
"""
scripts/rag/__init__.py —— 任务 4 RAG 检索链路包。

目录对齐《开发技术文档》§6.2（验证阶段置于 scripts/rag，后续整体迁移 core/rag）：
    bm25.py      词法召回（内存 BM25 + jieba，与任务 2 基线同源可比；生产可切 FTS5）
    retriever.py 混合检索（向量 FAISS+BGE ∥ 词法 BM25 → RRF 融合 → rerank(可选) → 父子回带）
    eval_task4.py 离线评测（Top-5 命中率 / 可溯源率 / 拒答正确率，对标 BM25 基线）
"""
