# -*- coding: utf-8 -*-
"""
rebuild_kb.py —— 知识库全量重建工具（任务 3/4 迭代用）。

清空 kb_store.db 中 document/chunk/vector_index/chunk_fts 四张表（DROP 方式，不删文件），
重新遍历 data/corpus + data/corpus_format 入库并 BGE 向量化。

用法：
    python scripts/rebuild_kb.py                 # 全量：解析 + 分块 + 向量化
    python scripts/rebuild_kb.py --skip-vectorize  # 快速：仅解析 + 分块（验证用）
    python scripts/rebuild_kb.py --db <path> --index-path <path> --model-path <path>
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)

from scripts.parser.store import SQLiteStore
from scripts.parser.splitter import ParentChildSplitter
from scripts.parser.pipeline import ingest_file, vectorize

TABLES = ["chunk_fts", "vector_index", "chunk", "document"]


def main():
    ap = argparse.ArgumentParser(description="知识库全量重建")
    ap.add_argument("--db", default=os.path.join(ROOT, "data", "kb_store.db"))
    ap.add_argument("--index-path", default=os.path.join(ROOT, "data", "faiss.index"))
    ap.add_argument("--corpus-dir", default=os.path.join(ROOT, "data", "corpus"))
    ap.add_argument("--format-dir", default=os.path.join(ROOT, "data", "corpus_format"))
    ap.add_argument("--upload-dir", default=os.path.join(ROOT, "data", "uploads"))
    ap.add_argument("--enterprise-id", default="ENT_DEFAULT")
    ap.add_argument("--chunk-size", type=int, default=512)
    ap.add_argument("--overlap", type=int, default=64)
    ap.add_argument("--parent-size", type=int, default=1536)
    ap.add_argument("--model-path", default=os.environ.get(
        "BGE_MODEL_PATH", r"F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master"))
    ap.add_argument("--skip-vectorize", action="store_true")
    args = ap.parse_args()

    # 1) DROP 四表（不删除文件，绕开文件系统删除限制）
    con = sqlite3.connect(args.db)
    con.execute("PRAGMA foreign_keys=OFF")
    for t in TABLES:
        con.execute(f"DROP TABLE IF EXISTS {t}")
    con.commit()
    con.close()

    # 2) 重建 + 入库
    store = SQLiteStore(args.db, args.enterprise_id)
    splitter = ParentChildSplitter(args.chunk_size, args.overlap, args.parent_size)
    stats = {"ok": 0, "dup": 0, "scan": 0, "err": 0, "by_type": {}}
    dirs = [(args.corpus_dir, False), (args.format_dir, False)]
    if os.path.isdir(args.upload_dir):
        dirs.append((args.upload_dir, True))       # 用户上传文件（时间戳前缀_原名）
    print(f"== 重建入库：corpus + format + uploads")
    for d, is_upload in dirs:
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            for f in sorted(files):
                if not f.lower().endswith((".pdf", ".docx", ".md", ".txt")) or f.startswith("~"):
                    continue
                path = os.path.join(root, f)
                # 上传文件剥离时间戳前缀作为 doc_name，避免溯源显示难看
                doc_name = None
                if is_upload:
                    base = re.sub(r"^\d+_", "", f)
                    doc_name = os.path.splitext(base)[0]
                r = ingest_file(store, path, splitter, doc_name=doc_name)
                if r.get("duplicate"):
                    stats["dup"] += 1
                elif r.get("skipped") == "scanned":
                    stats["scan"] += 1
                elif r.get("error"):
                    stats["err"] += 1
                    print(f"  [解析失败] {f}  {r['error']}")
                else:
                    stats["ok"] += 1
                    ft = r.get("file_type")
                    stats["by_type"][ft] = stats["by_type"].get(ft, 0) + 1
                    print(f"  [入库] {f:42s} 章节={r.get('sections')} 父块={r.get('parents')} 子块={r.get('children')}")

    # 3) 向量化
    if not args.skip_vectorize:
        v = vectorize(store, args.model_path, args.index_path)
        if v.get("error"):
            print(f"  [向量化跳过] {v['error']}")
        else:
            print(f"== 向量化完成：编码={v.get('encoded')} 维度={v.get('dim')} 索引={v.get('index_path')}")
    else:
        print("== 跳过向量化（--skip-vectorize）")

    store.close()

    # 4) 汇总
    con = sqlite3.connect(args.db)
    n_doc = con.execute("SELECT COUNT(*) FROM document").fetchone()[0]
    n_chunk = con.execute("SELECT COUNT(*) FROM chunk").fetchone()[0]
    n_child = con.execute("SELECT COUNT(*) FROM chunk WHERE parent_id IS NOT NULL").fetchone()[0]
    con.close()
    print(f"== 汇总：入库={stats['ok']}（{stats['by_type']}）文档={n_doc} 总块={n_chunk} 子块={n_child}")


if __name__ == "__main__":
    main()
