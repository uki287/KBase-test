# -*- coding: utf-8 -*-
"""
eval_task4.py —— 任务 4 离线评测（检索侧三大指标，对标任务 2 BM25 基线）。

链路：eval_golden_set.json 每条 → HybridRetriever.retrieve()（向量+词法 RRF）
      → 命中判定（doc + section 叶）→ Top-5 命中率 / 可溯源率(hit@1) / 拒答正确率

口径：
  - 检索最小单元 = 库内子块（任务 3 父子分块），命中标注 (doc, section) 与库 79/79 对齐
  - 拒答置信 = 向量腿 Top-1 余弦；低于阈值拒答（技术文档 §6.7）
  - 输出 data/eval_report_task4.json（指标 + 逐条明细 + 未命中 bad case）

用法：
    python scripts/rag/eval_task4.py                     # 全量 all split
    python scripts/rag/eval_task4.py --split test --threshold 0.45
    python scripts/rag/eval_task4.py --pure-vector       # 关闭词法腿（A/B 对照一次一变量）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)

from scripts.rag.retriever import HybridRetriever

GOLDEN = os.path.join(ROOT, "data", "eval_golden_set.json")
DB = os.path.join(ROOT, "data", "kb_store.db")
INDEX = os.path.join(ROOT, "data", "faiss.index")
MODEL = os.environ.get("BGE_MODEL_PATH",
                       r"F:\Qwen3_text\BAAI--bge-base-zh-v1.5\snapshots\master")
RERANK_MODEL = os.environ.get("BGE_RERANK_PATH",
                             r"F:\Qwen3_text\BAAI--bge-reranker-v2-m3\snapshots\master")


def _sec_leaf(path: str):
    """section_path 全段集合（含叶）。匹配语义与 golden→库对齐脚本一致。"""
    return [s.strip() for s in (path or "").split(" / ") if s.strip()]


def _hit_ok(hit, exp_pairs) -> bool:
    """命中判定：hit.doc_name == exp.doc 且 exp.section ∈ hit.section_path 段。"""
    segs = _sec_leaf(hit.section_path)
    for d, s in exp_pairs:
        if hit.doc_name == d and s in segs:
            return True
    return False


def evaluate(ret: HybridRetriever, items, topk, threshold, lex_threshold):
    rel = [it for it in items if not it["should_reject"]]
    irr = [it for it in items if it["should_reject"]]
    hit5 = hit1 = 0
    reject_ok = 0
    elapsed_list = []
    per = []
    t_total = time.time()

    for it in rel:
        exp = {(e.get("doc", "").strip(), e.get("section", "").strip())
               for e in it.get("expected_chunks", [])}
        r = ret.retrieve(it["question"], top_k=topk)
        elapsed_list.append(r["elapsed"])
        top = r["hits"]
        ok5 = any(_hit_ok(h, exp) for h in top)
        ok1 = _hit_ok(top[0], exp) if top else False
        hit5 += ok5
        hit1 += ok1
        per.append({
            "id": it["id"], "q": it["question"], "category": it.get("category"),
            "split": it.get("split"), "expected": [list(x) for x in exp],
            "hit@5": ok5, "traceable": ok1,
            "top1_vec": r["top1_vec"], "lex_top1": r["lex_top1"],
            "rerank_top": r["rerank_top"],
            "elapsed": r["elapsed"],
            "top_hits": [{"doc": h.doc_name, "section": h.section_path,
                          "chunk_id": h.chunk_id, "score": h.score}
                         for h in top[:5]],
        })

    for it in irr:
        r = ret.retrieve(it["question"], top_k=topk)
        elapsed_list.append(r["elapsed"])
        rejected = HybridRetriever.should_reject(
            r["top1_vec"], r["lex_top1"], threshold, lex_threshold)
        reject_ok += rejected
        per.append({
            "id": it["id"], "q": it["question"], "category": "无关提问",
            "split": it.get("split"), "rejected": rejected,
            "top1_vec": r["top1_vec"], "lex_top1": r["lex_top1"],
            "rerank_top": r["rerank_top"],
            "threshold": threshold, "lex_threshold": lex_threshold,
            "elapsed": r["elapsed"],
            "top_hits": [{"doc": h.doc_name, "section": h.section_path,
                          "score": h.score} for h in r["hits"][:3]],
        })

    n_rel, n_irr = len(rel), len(irr)
    metrics = {
        "total": len(items), "relevant": n_rel, "irrelevant": n_irr,
        "top5_hit_rate": round(hit5 / n_rel, 4) if n_rel else None,
        "traceability_rate": round(hit1 / n_rel, 4) if n_rel else None,
        "reject_correct_rate": round(reject_ok / n_irr, 4) if n_irr else None,
        "reject_threshold": threshold,
        "lex_threshold": lex_threshold,
        "rerank": "on" if ret.reranker else "off",
        "topk": topk,
        "retriever": "BGE+BM25(RRF)" if ret.lexical_k else "BGE(pure-vector)",
        "avg_retrieve_sec": round(sum(elapsed_list) / len(elapsed_list), 4) if elapsed_list else None,
        "total_eval_sec": round(time.time() - t_total, 2),
    }
    return metrics, per


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="all", help="all | train | val | test")
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--threshold", type=float, default=0.45,
                    help="拒答语义阈值（向量 Top-1 余弦）")
    ap.add_argument("--lex-threshold", type=float, default=None,
                    help="两段式拒答的词面阈值（BM25 Top-1）；默认 None=单阈值模式")
    ap.add_argument("--pure-vector", action="store_true", help="关闭词法腿（对照实验）")
    ap.add_argument("--enable-rerank", action="store_true",
                    help="开启 BGE reranker 精排（Top-20→Top-5）；仅用于排序，不参与拒答闸门")
    ap.add_argument("--rerank-model", default=RERANK_MODEL, help="reranker 权重目录")
    ap.add_argument("--rerank-top-k", type=int, default=20)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--index", default=INDEX)
    ap.add_argument("--model", default=MODEL)
    args = ap.parse_args()

    print(f"加载检索器 model={os.path.basename(args.model)} hybrid={'off' if args.pure_vector else 'on'}"
          f" rerank={'on' if args.enable_rerank else 'off'}")
    t0 = time.time()
    ret = HybridRetriever(args.db, args.index, args.model,
                          lexical_k=0 if args.pure_vector else 20,
                          enable_rerank=args.enable_rerank,
                          rerank_path=args.rerank_model if args.enable_rerank else None,
                          rerank_top_k=args.rerank_top_k)
    print(f"  子块数={len(ret.chunks)}  加载耗时={round(time.time()-t0,1)}s"
          f"  reranker={'loaded' if ret.reranker else 'none'}")

    with open(GOLDEN, encoding="utf-8") as f:
        gold = json.load(f)
    items = gold["items"]
    if args.split != "all":
        items = [it for it in items if it["split"] == args.split]
    print(f"评估集：{args.split}  共 {len(items)} 条\n")

    metrics, per = evaluate(ret, items, args.topk, args.threshold, args.lex_threshold)

    lex_note = f"，lex_thr={args.lex_threshold}" if args.lex_threshold else "（单阈值）"
    rr_note = "，rerank=on" if args.enable_rerank else "，rerank=off"
    print("=" * 60)
    print(f"任务4 评测（{metrics['retriever']}，topk={metrics['topk']}，阈值={args.threshold}{lex_note}{rr_note}）")
    print("=" * 60)
    print(f"  样本数          : {metrics['total']}（相关 {metrics['relevant']} / 无关 {metrics['irrelevant']}）")
    print(f"  Top-5 命中率    : {metrics['top5_hit_rate']}   （出口标准 ≥0.90）")
    print(f"  可溯源率(hit@1) : {metrics['traceability_rate']}")
    print(f"  拒答正确率      : {metrics['reject_correct_rate']}   （出口标准 =1.0）")
    print(f"  平均检索耗时    : {metrics['avg_retrieve_sec']}s/query   （出口标准 ≤5s）")
    print(f"  评测总耗时      : {metrics['total_eval_sec']}s")
    print("=" * 60)

    # BM25 基线对照（任务 2 记录值）
    print("\n[对照] 任务2 BM25 基线：Top-5=0.833  可溯源=0.522  拒答=0.056（词面分虚高）")
    print("       BGE+RRF 语义检索应显著提升三项（拒答靠余弦阈值，与 BM25 分数不可比）")

    miss = [p for p in per if p.get("hit@5") is not None and not p["hit@5"]]
    if miss:
        print(f"\n[未命中 Top-5 的相关问 {len(miss)} 条]")
        for p in miss:
            print(f"    {p['id']} [{list(p['expected'])[:1]}] {p['q']}")
            print(f"        top1_vec={p['top1_vec']}  top1={p['top_hits'][0]['doc'] if p['top_hits'] else None}")

    # 真实系统误拒预警：相关问中 top1_vec 低于阈值 → 会被拒答闸门误杀
    low_rel = [p for p in per if p.get("hit@5") is not None
               and p["top1_vec"] is not None and p["top1_vec"] < args.threshold]
    if low_rel:
        print(f"\n[调参预警] 阈值 {args.threshold} 下，真实系统会误拒 {len(low_rel)} 条本可命中的相关问"
              f"（评测相关问不做拒答判定，故不影响上方命中率/拒答率分数）")
        print(f"    例：{[p['id'] + '(vec=' + str(p['top1_vec']) + ')' for p in low_rel[:6]]}")
        print(f"    → reranker 实测对无关/未覆盖问均输出 ~0.5（主题相关≠答案可得），")
        print(f"      无法补该缺口；『无关100%拒 + 相关不误杀』的残余 5~6% 须靠 LLM 意图/答案层（步骤 2/4）。")
    if args.enable_rerank:
        # 观测：reranker 在无关问上的分数分布（验证其作为拒答信号无效）
        irr = [p for p in per if p.get("category") == "无关提问" and p.get("rerank_top") is not None]
        if irr:
            rs = [p["rerank_top"] for p in irr]
            print(f"\n[rerank 观测] 无关问 rerank_top：min={min(rs):.3f} max={max(rs):.3f}"
                  f"（≈0.5 中立点→不适合做拒答二分类信号，仅用于 Top-5 排序）")

    rep = os.path.join(ROOT, "data", "eval_report_task4.json")
    with open(rep, "w", encoding="utf-8") as f:
        json.dump({"metrics": metrics, "per_question": per,
                   "baseline_bm25": {"top5_hit_rate": 0.833, "traceability_rate": 0.522,
                                     "reject_correct_rate": 0.056}},
                  f, ensure_ascii=False, indent=2)
    print(f"\n明细已保存：{rep}")
    ret.close()


if __name__ == "__main__":
    main()
