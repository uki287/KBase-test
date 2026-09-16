"""
run_ingest.py —— 任务 3 离线入库管线入口（CLI）。

用法：
    python run_ingest.py \
        --corpus-dir ../data/corpus \
        --format-dir ../data/corpus_format \
        --db ../data/kb_store.db \
        --index-path ../data/faiss.index

    # 跳过向量化（快速验证解析/分块/去重）：
    python run_ingest.py --skip-vectorize

默认模型路径：环境变量 BGE_MODEL_PATH，否则回退到 test_bge.py 验证过的本地路径。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))  # KBase 根目录
sys.path.insert(0, ROOT)

from scripts.parser.store import SQLiteStore
from scripts.parser.splitter import ParentChildSplitter
from scripts.parser.pipeline import ingest_file, vectorize

DEFAULT_MODEL = os.environ.get(
    "BGE_MODEL_PATH",
    r"F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master",
)


def iter_files(*dirs):
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            for f in sorted(files):
                if f.lower().endswith((".pdf", ".docx", ".md", ".txt")) and not f.startswith("~"):
                    yield os.path.join(root, f)


def main():
    ap = argparse.ArgumentParser(description="任务3 离线入库管线")
    ap.add_argument("--corpus-dir", default=os.path.join(HERE, "..", "..", "data", "corpus"))
    ap.add_argument("--format-dir", default=os.path.join(HERE, "..", "..", "data", "corpus_format"))
    ap.add_argument("--db", default=os.path.join(HERE, "..", "..", "data", "kb_store.db"))
    ap.add_argument("--index-path", default=os.path.join(HERE, "..", "..", "data", "faiss.index"))
    ap.add_argument("--model-path", default=DEFAULT_MODEL)
    ap.add_argument("--enterprise-id", default="ENT_DEFAULT")
    ap.add_argument("--chunk-size", type=int, default=512)
    ap.add_argument("--overlap", type=int, default=64)
    ap.add_argument("--parent-size", type=int, default=1536)
    ap.add_argument("--skip-vectorize", action="store_true")
    args = ap.parse_args()

    store = SQLiteStore(args.db, args.enterprise_id)
    splitter = ParentChildSplitter(args.chunk_size, args.overlap, args.parent_size)

    print(f"== 任务3 入库：corpus={args.corpus_dir} format={args.format_dir}")
    print(f"   分块参数 子块={args.chunk_size} 重叠={args.overlap} 父块={args.parent_size}")
    results = []
    n_dup = n_scan = n_err = n_ok = 0
    for path in iter_files(args.corpus_dir, args.format_dir):
        r = ingest_file(store, path, splitter)
        results.append(r)
        if r.get("duplicate"):
            n_dup += 1
            print(f"  [重复拦截] {os.path.basename(path)}  doc_id={r['doc_id']}")
        elif r.get("skipped") == "scanned":
            n_scan += 1
            print(f"  [扫描件跳过] {os.path.basename(path)}")
        elif r.get("error"):
            n_err += 1
            print(f"  [解析失败] {os.path.basename(path)}  {r['error']}")
        else:
            n_ok += 1
            print(f"  [入库] {os.path.basename(path):40s} 章节={r.get('sections')} "
                  f"父块={r.get('parents')} 子块={r.get('children')} 类型={r.get('file_type')}")

    report = {
        "ingest": {
            "total": len(results), "ingested": n_ok,
            "duplicate_blocked": n_dup, "scanned_skipped": n_scan, "errors": n_err,
        },
        "files": results,
    }

    if not args.skip_vectorize:
        print(f"== 向量化：model={args.model_path}")
        v = vectorize(store, args.model_path, args.index_path)
        if v.get("error"):
            print(f"  [向量化跳过] {v['error']}")
        else:
            print(f"  [向量化完成] 编码={v.get('encoded')} 维度={v.get('dim')} "
                  f"索引={v.get('index_path')} 耗时={v.get('elapsed_sec')}s")
        report["vectorize"] = v
    else:
        print("== 跳过向量化（--skip-vectorize）")

    store.close()
    out = os.path.join(os.path.dirname(args.db), "ingest_report.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"== 报告已写 {out}")


if __name__ == "__main__":
    main()
