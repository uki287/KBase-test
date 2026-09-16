# -*- coding: utf-8 -*-
"""全量评测（打真实链路）
------------------------------------------------------------------
与 data/eval_metrics.py（BM25 基线）不同，本脚本直接调用**生产链路**：
  - 检索：backend.core.rag_service.retrieve（BGE 向量 + 词法混合 + rerank + 拒答闸门）
  - 提示词：backend.api.v1.chat.build_system_prompt（与线上同一份，无口径漂移）
  - 上下文：backend.api.v1.chat.build_context + doc_prompts（文件级提示词）
  - 生成：backend.core.llm_service.collect_chat（当前生效的共享模型）
  - 评判：LLM 裁判（对照 standard_answer）

对照任务书 4 项指标：
  1) Top-5 命中率  ≥ 90%
  2) 回答准确率    ≥ 85%
  3) 溯源率        100%
  4) 端到端延迟    ≤ 5s

用法：
  python eval_full.py --mode retrieve          # 仅检索指标（快，不调 LLM）
  python eval_full.py --mode answer            # 全链路（检索+生成+评判）
  python eval_full.py --mode answer --limit 20
"""
import argparse
import asyncio
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.config import settings                                   # noqa: E402
from backend.db import active_llm                                     # noqa: E402
from backend.core.security import decrypt_secret                      # noqa: E402
from backend.core.rag_service import retrieve, doc_prompts            # noqa: E402
from backend.core.llm_service import collect_chat, stream_chat          # noqa: E402
from backend.api.v1.chat import build_context, build_system_prompt    # noqa: E402

GOLDEN = os.path.join(ROOT, "data", "eval_golden_set.json")
REPORT_DIR = os.path.join(ROOT, "data")


def report_path(mode: str) -> str:
    return os.path.join(REPORT_DIR, f"eval_report_{mode}.json")


TOPK = 5


def _norm(s: str) -> str:
    return (s or "").replace(" ", "").replace("\u3000", "").strip()


def hit_matches(exp_doc: str, exp_sec: str, h) -> bool:
    """命中块是否对应评测集标注的 (doc, section)。section 取路由 section_path 的任一段。"""
    nd, hd = _norm(exp_doc), _norm(h.doc_name)
    if not (nd == hd or nd in hd or hd in nd):
        return False
    if not exp_sec:
        return True
    es = _norm(exp_sec)
    sp = _norm(h.section_path)
    return es in sp or es in [s for s in sp.split("/") if s]


def ranks_of_expected(hits, expected) -> list:
    out = []
    for i, h in enumerate(hits, 1):
        if any(hit_matches(d, s, h) for d, s in expected):
            out.append(i)
    return out


def pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1))))
    return round(s[k], 1)


# --------------------------------------------------------------------------
# 阶段 1：检索指标（不调 LLM）
# --------------------------------------------------------------------------
def run_retrieve(items):
    rows = []
    for n, it in enumerate(items, 1):
        expected = [(_norm(e["doc"]), _norm(e["section"])) for e in it["expected_chunks"]]
        t0 = time.time()
        r, refused, reason = retrieve(it["question"], TOPK)
        lat = (time.time() - t0) * 1000
        hits = r["hits"]
        rk = ranks_of_expected(hits, expected)
        rows.append({
            "id": it["id"], "question": it["question"], "category": it["category"],
            "should_reject": it["should_reject"],
            "refused": refused, "reason": reason,
            "hit@1": (1 in rk), "hit@5": any(x <= TOPK for x in rk),
            "ranks": rk, "n_hits": len(hits), "n_citations": len(hits),
            "top5": [{"doc": h.doc_name, "section": h.section_path,
                      "level": getattr(h, "level", None), "score": round(h.score, 4)} for h in hits],
            "doc_hit@5": any(hit_matches(d, "", h) for h in hits for d, _ in expected),
            "top1": ({"doc": hits[0].doc_name, "section": hits[0].section_path,
                      "score": round(hits[0].score, 4)} if hits else None),
            "expected": [{"doc": d, "section": s} for d, s in expected],
            "retrieve_ms": round(lat, 1),
        })
        if n % 20 == 0 or n == len(items):
            print(f"  [检索] {n}/{len(items)}", flush=True)
    return rows


# --------------------------------------------------------------------------
# 阶段 2：全链路（检索 + 生成）
# --------------------------------------------------------------------------
async def gen_one(it, base, key, model, temp):
    expected = [(_norm(e["doc"]), _norm(e["section"])) for e in it["expected_chunks"]]
    t0 = time.time()
    # 检索：偶发首调异常 → 重试一次（与线上 chat_message 同策略）
    r, refused, reason, t_ret = None, False, None, 0.0
    for attempt in range(2):
        try:
            t_r0 = time.time()
            r, refused, reason = await asyncio.to_thread(retrieve, it["question"], TOPK)
            t_ret = (time.time() - t_r0) * 1000
            break
        except Exception:
            if attempt:
                r = {"hits": [], "top1_vec": None, "lex_top1": 0.0,
                     "rerank_top": None, "elapsed": 0.0}
    hits = r["hits"]
    rk = ranks_of_expected(hits, expected)
    if refused:
        return {"id": it["id"], "question": it["question"], "category": it["category"],
                "should_reject": it["should_reject"], "refused": True, "reason": reason,
                "answer": "", "mode": "refused",
                "hit@1": (1 in rk), "hit@5": any(x <= TOPK for x in rk), "ranks": rk,
                "n_citations": len(hits), "retrieve_ms": round(t_ret, 1),
                "e2e_ms": round((time.time() - t0) * 1000, 1),
                "expected": [{"doc": d, "section": s} for d, s in expected]}
    context = build_context(hits)
    extra = doc_prompts([h.doc_name for h in hits])
    messages = [
        {"role": "system", "content": build_system_prompt(extra)},
        {"role": "user", "content": f"问题：{it['question']}\n\n参考资料：\n{context}"},
    ]
    t_gen = time.time()
    answer, ttft = "", None
    async for delta in stream_chat(base, key, model, temp, messages,
                                   max_tokens=settings.LLM_MAX_TOKENS):
        if ttft is None:                       # 首字延迟：流式场景用户真正感知的等待
            ttft = round((time.time() - t_gen) * 1000, 1)
        answer += delta
    answer = (answer or "").strip()
    return {"id": it["id"], "question": it["question"], "category": it["category"],
            "should_reject": it["should_reject"], "refused": False, "reason": None,
            "answer": answer, "mode": "llm",
            "hit@1": (1 in rk), "hit@5": any(x <= TOPK for x in rk), "ranks": rk,
            "doc_hit@5": any(hit_matches(d, "", h) for h in hits for d, _ in expected),
            "n_citations": len(hits), "retrieve_ms": round(t_ret, 1),
            "ttft_ms": ttft,
            "e2e_ms": round((time.time() - t0) * 1000, 1),
            "expected": [{"doc": d, "section": s} for d, s in expected]}


JUDGE = """你是严格的答案评审员。请判断【模型回答】是否正确回答了【问题】，要求：
- 与【标准答案】的**关键信息点一致**即算正确（措辞不同、更啰嗦都算对）；
- 若标准答案含具体数值/条件（如 38 摄氏度、7 天、95%），模型回答必须给出等价值才算对；
- 若模型回答明确表示"未找到/无法回答"，而标准答案有内容 → 算错误。

问题：{q}
标准答案：{std}
模型回答：{ans}

只输出一行 JSON，不要解释：{{"correct": 0 或 1, "missing": "缺失的关键点(无则空)"}}"""


def _parse_json(txt):
    t = (txt or "").strip()
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


async def run_answer(items, base, key, model, temp):
    rows = []
    std = {it["id"]: it.get("standard_answer", "") for it in items}
    for n, it in enumerate(items, 1):
        try:
            row = await gen_one(it, base, key, model, temp)
        except Exception as e:
            row = {"id": it["id"], "question": it["question"], "category": it["category"],
                   "should_reject": it["should_reject"], "refused": False, "answer": "",
                   "mode": "error", "error": str(e)[:200], "hit@1": False, "hit@5": False,
                   "ranks": [], "n_citations": 0, "retrieve_ms": None, "e2e_ms": None}
        # 评判：无关题看是否拒答；相关题交给 LLM 裁判
        if it["should_reject"]:
            row["correct"] = bool(row.get("refused"))
            row["judge"] = "refused" if row.get("refused") else "not_refused"
        else:
            if row.get("refused"):
                row["correct"] = False
                row["judge"] = "false_refuse"
            elif not row.get("answer"):
                row["correct"] = False
                row["judge"] = "empty"
            else:
                try:
                    jr = await collect_chat(base, key, model, 0.0, [
                        {"role": "user", "content": JUDGE.format(
                            q=it["question"], std=std.get(it["id"], ""), ans=row["answer"][:1800])}])
                    p = _parse_json(jr) or {}
                    row["correct"] = (int(p.get("correct", 0)) == 1)
                    row["judge"] = p.get("missing") or ("correct" if row["correct"] else "wrong")
                except Exception as e:
                    row["correct"] = None
                    row["judge"] = f"judge_error:{str(e)[:80]}"
        rows.append(row)
        if n % 10 == 0 or n == len(items):
            ok = sum(1 for x in rows if x.get("correct"))
            print(f"  [全链路] {n}/{len(items)}  累计正确 {ok}", flush=True)
    return rows


def summarize(rows):
    rel = [r for r in rows if not r["should_reject"]]
    irr = [r for r in rows if r["should_reject"]]
    n = len(rows)
    hit5 = sum(1 for r in rel if r.get("hit@5"))
    hit1 = sum(1 for r in rel if r.get("hit@1"))
    doc5 = sum(1 for r in rel if r.get("doc_hit@5"))
    cite = sum(1 for r in rel if r.get("n_citations", 0) > 0)
    judged = [r for r in rel if r.get("correct") is not None]
    ok_rel = sum(1 for r in judged if r["correct"])
    ok_irr = sum(1 for r in irr if r.get("correct"))
    e2e = [r["e2e_ms"] for r in rows if r.get("e2e_ms")]
    ret = [r["retrieve_ms"] for r in rows if r.get("retrieve_ms")]
    ttft = [r["ttft_ms"] for r in rows if r.get("ttft_ms")]
    return {
        "total": n, "relevant": len(rel), "irrelevant": len(irr),
        "top5_hit_rate": round(hit5 / len(rel), 4) if rel else None,
        "doc_top5_rate": round(doc5 / len(rel), 4) if rel else None,
        "top1_trace_rate": round(hit1 / len(rel), 4) if rel else None,
        "traceability_rate": round(cite / len(rel), 4) if rel else None,
        "answer_acc_rel": round(ok_rel / len(judged), 4) if judged else None,
        "reject_rate_irr": round(ok_irr / len(irr), 4) if irr else None,
        "overall_acc": round((ok_rel + ok_irr) / n, 4) if n else None,
        "false_reject": sum(1 for r in rel if r.get("refused")),
        "false_accept": sum(1 for r in irr if not r.get("refused")),
        "e2e_p50_ms": pct(e2e, 50), "e2e_p95_ms": pct(e2e, 95),
        "ttft_p50_ms": pct(ttft, 50), "ttft_p95_ms": pct(ttft, 95),
        "retrieve_p50_ms": pct(ret, 50), "retrieve_p95_ms": pct(ret, 95),
    }


def print_metrics(m, tag):
    print("=" * 60)
    print(f"评测结果 · {tag}")
    print("=" * 60)
    print(f"  样本            : {m['total']}（相关 {m['relevant']} / 无关 {m['irrelevant']}）")
    if m.get("top5_hit_rate") is not None:
        print(f"  Top-5 命中率    : {m['top5_hit_rate']:.1%}   （目标 ≥90%，section 级）")
        if m.get("doc_top5_rate") is not None:
            print(f"  文档级 Top-5    : {m['doc_top5_rate']:.1%}   （只要求命中正确文档）")
        print(f"  Top-1 溯源命中  : {m['top1_trace_rate']:.1%}")
        print(f"  溯源率(有引用)  : {m['traceability_rate']:.1%}   （目标 100%）")
    if m.get("answer_acc_rel") is not None:
        print(f"  相关题准确率    : {m['answer_acc_rel']:.1%}   （目标 ≥85%）")
        print(f"  无关题拒答率    : {m['reject_rate_irr']:.1%}")
        print(f"  综合准确率      : {m['overall_acc']:.1%}")
        print(f"  误拒答/误放行   : {m['false_reject']} / {m['false_accept']}")
    if m.get("e2e_p50_ms"):
        print(f"  端到端 P50/P95  : {m['e2e_p50_ms']}ms / {m['e2e_p95_ms']}ms   （目标 ≤5000ms）")
    if m.get("ttft_p50_ms"):
        print(f"  首字延迟 P50/P95: {m['ttft_p50_ms']}ms / {m['ttft_p95_ms']}ms   （流式体感指标）")
    if m.get("retrieve_p50_ms"):
        print(f"  检索   P50/P95  : {m['retrieve_p50_ms']}ms / {m['retrieve_p95_ms']}ms")
    print("=" * 60)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="retrieve", choices=["retrieve", "answer"])
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    with open(GOLDEN, encoding="utf-8") as f:
        items = json.load(f)["items"]
    if args.limit:
        items = items[:args.limit]
    print(f"评测集：{len(items)} 条\n")

    if args.mode == "retrieve":
        retrieve("预热查询", 1)            # 预热：避免首条把模型加载时长计入延迟
        rows = run_retrieve(items)
        m = summarize(rows)
        print_metrics(m, "阶段1 检索（真实链路，不调 LLM）")
        m["mode"] = "retrieve"
        out = {"metrics": m, "per_question": rows}
    else:
        row = active_llm(settings.ENTERPRISE_ID)
        if not row or not row["api_key_enc"]:
            print("[中止] 未配置共享模型 API Key，无法跑全链路。")
            return
        key = decrypt_secret(row["api_key_enc"])
        base, model = row["api_base"] or "", row["model_name"] or "gpt-3.5-turbo"
        temp = float(row["temperature"] or 0.3)
        print(f"模型：{model}  base={base}\n")
        retrieve("预热查询", 1)            # 预热检索模型（同时消除首调异常）
        rows = asyncio.run(run_answer(items, base, key, model, temp))
        m = summarize(rows)
        print_metrics(m, "阶段2 全链路（检索+生成+LLM 评判）")
        m["mode"] = "answer"
        out = {"metrics": m, "per_question": rows}

    rep = report_path(args.mode)
    with open(rep, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n明细已保存：{rep}")

    # 未命中/错误清单，便于定位
    bad = [r for r in out["per_question"]
           if (not r["should_reject"] and not r.get("hit@5"))]
    if bad:
        print(f"\n[未命中 Top-5 的相关问 {len(bad)} 条]")
        for r in bad[:25]:
            exp = r.get("expected") or []
            print(f"  {r['id']} 「{r['question']}」 ← 期望 {exp[0]['doc'] if exp else ''} / {exp[0]['section'] if exp else ''}")
    wrong = [r for r in out["per_question"]
             if (not r["should_reject"] and r.get("correct") is False)]
    if wrong:
        print(f"\n[相关问答错的 {len(wrong)} 条]")
        for r in wrong[:25]:
            print(f"  {r['id']} 「{r['question']}」 → {str(r.get('judge'))[:70]}")


if __name__ == "__main__":
    main()
