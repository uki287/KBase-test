# -*- coding: utf-8 -*-
"""拒答阈值校准（全量 108 条）
------------------------------------------------------------------
对评测集每一条取三个置信信号：
  top1_vec   向量腿 Top-1 余弦（语义置信）
  lex_top1   词法腿最高 BM25 分（词面置信）
  rerank_top reranker 对 Top-1 候选的 0~1 分（相关性置信）
再以评测集 should_reject 为真值做网格搜索，找出最优判定规则。

用法：python eval_reject_calib.py
"""
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.core.rag_service import get_retriever  # noqa: E402

GOLDEN = os.path.join(ROOT, "data", "eval_golden_set.json")
OUT = os.path.join(ROOT, "data", "reject_calib.json")


def main():
    with open(GOLDEN, encoding="utf-8") as f:
        items = json.load(f)["items"]
    r = get_retriever()
    rows = []
    for n, it in enumerate(items, 1):
        out = r.retrieve(it["question"], top_k=8)
        rows.append({
            "id": it["id"], "should_reject": it["should_reject"],
            "category": it["category"], "question": it["question"],
            "top1_vec": out["top1_vec"], "lex_top1": out["lex_top1"],
            "rerank_top": out["rerank_top"], "elapsed": out["elapsed"],
        })
        if n % 20 == 0 or n == len(items):
            print(f"  {n}/{len(items)}", flush=True)

    rel = [x for x in rows if not x["should_reject"]]
    irr = [x for x in rows if x["should_reject"]]
    for tag, g in (("相关", rel), ("无关", irr)):
        print(f"\n{tag}题（{len(g)}）信号分布：")
        for key in ("top1_vec", "lex_top1", "rerank_top"):
            v = [x[key] for x in g if x[key] is not None]
            if not v:
                continue
            print(f"  {key:11} min={min(v):.4f} p25={statistics.quantiles(v, n=4)[0]:.4f} "
                  f"中位={statistics.median(v):.4f} max={max(v):.4f}")

    # 网格搜索（主规则）：拒答 = (top1_vec < V) 且 (rerank_top < R)
    def eval_rule(V, R):
        def rej(x):
            if x["top1_vec"] is None:
                return True
            return bool(x["top1_vec"] < V and x["rerank_top"] is not None
                        and x["rerank_top"] < R)
        fn = sum(1 for x in rel if rej(x))
        fp = sum(1 for x in irr if not rej(x))
        return fn, fp

    best = None
    Vs = [round(0.30 + 0.005 * i, 3) for i in range(61)]     # 0.300 ~ 0.600
    Rs = [round(0.500 + 0.0025 * i, 4) for i in range(81)]   # 0.5000 ~ 0.7000
    for V in Vs:
        for R in Rs:
            fn, fp = eval_rule(V, R)
            key = (fn + fp, fn, fp, -(V - 0.44) - (R - 0.515))
            if best is None or key < best[0]:
                best = (key, V, R, fn, fp)
    _, V, R, fn, fp = best
    print("\n" + "=" * 58)
    print("最优拒答规则（网格搜索 · AND 形式）")
    print("=" * 58)
    print(f"  规则: 拒答 = (top1_vec < {V}) 且 (rerank_top < {R})")
    print(f"  误拒答(相关题被拒) = {fn}    误放行(无关题未拒) = {fp}")
    print(f"  判定准确率 = {(len(rel) - fn + len(irr) - fp) / len(rows):.1%}  （基线 {len(rows)} 条）")

    print("\n  参数灵敏度（误拒答/误放行）：")
    header = "    V\\R    " + "".join(f"{r:>8.3f}" for r in (0.50, 0.505, 0.51, 0.515, 0.52, 0.53))
    print(header)
    for v in (0.44, 0.46, 0.48, 0.50, 0.52):
        cells = "".join(f"{'/'.join(map(str, eval_rule(v, r))):>8}" for r in (0.50, 0.505, 0.51, 0.515, 0.52, 0.53))
        print(f"    {v:.2f}   {cells}")

    # 对比：旧规则（仅向量阈值）
    for V0 in (0.35, 0.40, 0.45, 0.50):
        f0 = sum(1 for x in rel if x["top1_vec"] is None or x["top1_vec"] < V0)
        p0 = sum(1 for x in irr if not (x["top1_vec"] is None or x["top1_vec"] < V0))
        print(f"  [对比] 仅向量阈值 {V0}: 误拒答 {f0} / 误放行 {p0}")

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"best": {"V": V, "R": R, "fn": fn, "fp": fp},
                   "rows": rows}, f, ensure_ascii=False, indent=2)
    print(f"\n明细已保存：{OUT}")


if __name__ == "__main__":
    main()
