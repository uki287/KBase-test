# -*- coding: utf-8 -*-
"""stats.py（api/v1）—— 统计模块：指标卡/趋势/文档使用情况（admin / cs 只读）。

指标来自 app.db message/feedback（对话与反馈）与 kb_store.db（文档/知识块）；
wow 环比暂无历史基线，返回 null（前端显示“—”）。
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[3]          # api/v1/stats.py -> KBase
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import APIRouter, Depends, Query

from ...config import settings
from ...core.deps import require_role, current_ent
from ...db import get_conn
from ...response import ok
from scripts.parser.store import SQLiteStore

router = APIRouter(prefix="/stats", tags=["stats"])
_READONLY = require_role("admin", "cs")


def _r(v) -> float:
    return round(float(v), 4)
@router.get("/overview", response_model=None)
def overview(user: dict = Depends(_READONLY)):
    ent = current_ent(user)
    conn = get_conn()
    def cnt(sql: str, *params) -> int:
        return conn.execute(sql, params).fetchone()[0]
    n_user = cnt("SELECT COUNT(*) FROM message m JOIN session s ON m.session_id=s.session_id "
                 "WHERE m.role='user' AND s.enterprise_id=?", ent)
    n_ai = cnt("SELECT COUNT(*) FROM message m JOIN session s ON m.session_id=s.session_id "
               "WHERE m.role='assistant' AND s.enterprise_id=?", ent)
    n_ref = cnt("SELECT COUNT(*) FROM message m JOIN session s ON m.session_id=s.session_id "
                "WHERE m.role='assistant' AND m.is_refused=1 AND s.enterprise_id=?", ent)
    n_hit = cnt("SELECT COUNT(*) FROM message m JOIN session s ON m.session_id=s.session_id "
                "WHERE m.role='assistant' AND m.is_refused=0 AND m.citations IS NOT NULL "
                "AND m.citations<>'[]' AND s.enterprise_id=?", ent)
    likes = cnt("SELECT COUNT(*) FROM feedback f JOIN message m ON f.message_id=m.message_id "
                "JOIN session s ON m.session_id=s.session_id WHERE f.rating=1 AND s.enterprise_id=?", ent)
    dislikes = cnt("SELECT COUNT(*) FROM feedback f JOIN message m ON f.message_id=m.message_id "
                   "JOIN session s ON m.session_id=s.session_id WHERE f.rating=-1 AND s.enterprise_id=?", ent)
    conn.close()
    return ok({
        "qa_count": {"value": n_user, "wow": None},
        "hit_rate": {"value": _r(n_hit / n_ai) if n_ai else None, "wow": None},
        "refuse_rate": {"value": _r(n_ref / n_ai) if n_ai else None, "wow": None},
        "satisfaction": {"value": _r(likes / (likes + dislikes)) if likes + dislikes else None,
                         "wow": None},
    })


@router.get("/trend", response_model=None)
def trend(days: int = Query(30, ge=1, le=365), metric: str = "qa_count",
          user: dict = Depends(_READONLY)):
    if metric not in ("qa_count", "hit_rate", "refuse_rate", "satisfaction"):
        metric = "qa_count"
    ent = current_ent(user)
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    conn = get_conn()
    if metric == "qa_count":
        data = {d: c for d, c in conn.execute(
            "SELECT date(m.created_at,'localtime'), COUNT(*) FROM message m "
            "JOIN session s ON m.session_id=s.session_id "
            "WHERE m.role='user' AND s.enterprise_id=? "
            "AND date(m.created_at,'localtime')>=? GROUP BY 1", (ent, start)).fetchall()}
    elif metric in ("hit_rate", "refuse_rate"):
        data = {}
        for d, n, ref, hit in conn.execute(
            "SELECT date(m.created_at,'localtime'), COUNT(*), "
            "SUM(CASE WHEN m.is_refused=1 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN m.is_refused=0 AND m.citations IS NOT NULL AND m.citations<>'[]' "
            "THEN 1 ELSE 0 END) FROM message m JOIN session s ON m.session_id=s.session_id "
            "WHERE m.role='assistant' AND s.enterprise_id=? "
            "AND date(m.created_at,'localtime')>=? GROUP BY 1", (ent, start)).fetchall():
            data[d] = (hit / n if metric == "hit_rate" else ref / n) if n else 0
    else:  # satisfaction
        data = {}
        for d, up, down in conn.execute(
            "SELECT date(f.created_at,'localtime'), "
            "SUM(CASE WHEN f.rating=1 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN f.rating=-1 THEN 1 ELSE 0 END) FROM feedback f "
            "JOIN message m ON f.message_id=m.message_id "
            "JOIN session s ON m.session_id=s.session_id "
            "WHERE s.enterprise_id=? AND date(f.created_at,'localtime')>=? GROUP BY 1",
            (ent, start)).fetchall():
            data[d] = up / (up + down) if up + down else 0
    conn.close()
    series = []
    for i in range(days):
        dk = (date.today() - timedelta(days=days - 1 - i)).isoformat()
        v = data.get(dk, 0)
        series.append({"date": dk, "value": _r(v) if isinstance(v, float) else v})
    return ok({"metric": metric, "days": days, "series": series})


@router.get("/documents", response_model=None)
def documents(sort: str = "use_count", unused_only: bool = False,
              page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
              user: dict = Depends(_READONLY)):
    ent = current_ent(user)
    store = SQLiteStore(settings.KB_DB_PATH, ent)
    docs = {r[0]: {"doc_id": r[0], "file_name": r[1], "file_type": r[2],
                   "chunk_count": r[3], "created_at": r[4], "created_by_name": r[5],
                   "use_count": 0, "last_used_at": None, "last_used_by_name": None}
            for r in store.conn.execute(
                "SELECT id,file_name,file_type,chunk_count,created_at,created_by "
                "FROM document WHERE enterprise_id=?", (ent,)).fetchall()}
    chunk_doc = {}
    for cid, did in store.conn.execute(
        "SELECT id,doc_id FROM chunk WHERE enterprise_id=?", (ent,)).fetchall():
        chunk_doc.setdefault(did, set()).add(cid)
    store.close()

    conn = get_conn()
    refs = conn.execute(
        "SELECT m.retrieved_chunk_ids, m.created_at FROM message m "
        "JOIN session s ON m.session_id=s.session_id "
        "WHERE m.role='assistant' AND m.is_refused=0 "
        "AND m.retrieved_chunk_ids IS NOT NULL AND m.retrieved_chunk_ids<>'[]' "
        "AND s.enterprise_id=?", (ent,)).fetchall()
    conn.close()
    for ids_str, ts in refs:
        try:
            ids = set(json.loads(ids_str))
        except Exception:
            continue
        for did, chunk_ids in chunk_doc.items():
            meta = docs.get(did)
            if meta and ids & chunk_ids:
                meta["use_count"] += 1
                if meta["last_used_at"] is None or ts > meta["last_used_at"]:
                    meta["last_used_at"] = ts
    items = [m for m in docs.values() if not unused_only or m["use_count"] == 0]
    items.sort(key=lambda m: m["use_count"], reverse=True) if sort == "use_count" else \
        items.sort(key=lambda m: m["last_used_at"] or "", reverse=True)
    return ok({"total": len(items), "page": page, "size": size,
               "items": items[(page - 1) * size:page * size]})


@router.get("/ops", response_model=None)
def ops(days: int = Query(7, ge=1, le=365), user: dict = Depends(_READONLY)):
    """运营看板：AI 解决率/拒答率/兜底量/反馈 + 高频/拒答/差评问题榜。"""
    from collections import Counter

    from .logs import _collect
    ent = current_ent(user)
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    pairs, _ = _collect(start, None, ent)
    n = len(pairs)

    def _zero():
        return {"days": days, "summary": {
            "qa_total": 0, "solved": 0, "solved_rate": None,
            "refuse_count": 0, "refuse_rate": None,
            "fallback_count": 0, "transfer_count": 0,
            "avg_latency_ms": None, "like_count": 0, "dislike_count": 0,
            "satisfaction": None}, "tops": {"high_freq": [], "refused_top": [],
                                            "dislike_top": []}}
    if not n:
        return ok(_zero())

    refuse = sum(1 for p in pairs if p["refused"])

    def _is_fb(p):                    # 引用回显兜底：新数据看 mode，旧数据看内容前缀
        return p["mode"] == "fallback" or "当前未配置大模型" in p["answer"]
    fallback = sum(1 for p in pairs if _is_fb(p))
    solved = sum(1 for p in pairs if (not p["refused"]) and (not _is_fb(p)) and p["answer"])
    transfer = sum(1 for p in pairs if "转人工" in p["answer"])
    lat = [p["latency_ms"] or 0 for p in pairs if p["latency_ms"]]
    likes = sum(1 for p in pairs if p["rating"] == 1)
    dislikes = sum(1 for p in pairs if p["rating"] == -1)

    def _top(fn, k=15):
        return [{"question": q, "count": c} for q, c in Counter(
            p["question"] for p in pairs if fn(p)).most_common(k)]

    return ok({"days": days, "summary": {
        "qa_total": n, "solved": solved, "solved_rate": _r(solved / n),
        "refuse_count": refuse, "refuse_rate": _r(refuse / n),
        "fallback_count": fallback, "transfer_count": transfer,
        "avg_latency_ms": int(sum(lat) / len(lat)) if lat else None,
        "like_count": likes, "dislike_count": dislikes,
        "satisfaction": _r(likes / (likes + dislikes)) if likes + dislikes else None,
    }, "tops": {
        "high_freq": _top(lambda p: True),
        "refused_top": _top(lambda p: p["refused"]),
        "dislike_top": _top(lambda p: p["rating"] == -1, 10),
    }})
