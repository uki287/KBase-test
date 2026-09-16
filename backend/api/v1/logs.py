# -*- coding: utf-8 -*-
"""logs.py（api/v1）—— 问答日志：检索（admin/cs）与 CSV 导出。

配对规则：同一会话内 assistant 消息与其最近一条 user 消息组成"一问一答"，
附账号/角色/是否拒答/回答模式(llm|fallback)/引用块数/耗时/用户反馈。
导出带 UTF-8 BOM，Excel 直接打开不乱码。日志只读保留，不做删除。
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[3]          # api/v1/logs.py -> KBase
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import APIRouter, Depends, Query, Response

from ...core.deps import require_role, current_ent
from ...db import get_conn
from ...response import ok

router = APIRouter(prefix="/logs", tags=["logs"])
_READONLY = require_role("admin", "cs")


def _collect(start: Optional[str], end: Optional[str],
             ent: Optional[str] = None) -> Tuple[List[dict], Dict[str, int]]:
    """时间窗内全部 message → 按会话配对的问答列表 + feedback 映射。

    ent：限定只统计该企业（多租户隔离）；None 不过滤（保留向后兼容）。
    """
    where, params = ["(m.role='user' OR m.role='assistant')"], []
    if start:
        where.append("date(m.created_at,'localtime')>=?")
        params.append(start)
    if end:
        where.append("date(m.created_at,'localtime')<=?")
        params.append(end)
    if ent:
        where.append("s.enterprise_id=?")
        params.append(ent)
    conn = get_conn()
    try:
        rows = conn.execute(
            f"""SELECT m.id, m.session_id, m.message_id, m.role, m.content, m.is_refused,
                       m.refused_reason, m.answer_mode, m.retrieved_chunk_ids,
                       m.latency_ms, m.created_at, u.username, u.role AS user_role
                FROM message m
                LEFT JOIN session s ON m.session_id=s.session_id
                LEFT JOIN user u ON s.user_id=u.id
                WHERE {' AND '.join(where)} ORDER BY m.id""", params).fetchall()
        fb_sql = ("SELECT f.message_id, f.rating FROM feedback f "
                  "JOIN message m ON f.message_id=m.message_id "
                  "JOIN session s ON m.session_id=s.session_id")
        if ent:
            fb_sql += " WHERE s.enterprise_id=?"
            fb_rows = conn.execute(fb_sql, (ent,)).fetchall()
        else:
            fb_rows = conn.execute(fb_sql).fetchall()
        fb = {mid: rating for mid, rating in fb_rows}
    finally:
        conn.close()

    last_user: Dict[str, tuple] = {}
    out: List[dict] = []
    for (rid, sid_, amid, role_, content, is_refused, reason, amode,
         ret_ids, latency, created_at, username, user_role) in rows:
        content = content or ""
        if role_ == "user":
            last_user[sid_] = (rid, content, created_at, username, user_role)
            continue
        u = last_user.pop(sid_, None)
        if u is None:
            continue
        qid, question, q_at, q_user, q_role = u
        ret = []
        if ret_ids:
            try:
                ret = json.loads(ret_ids)
            except Exception:
                ret = []
        out.append({
            "at": (created_at or "")[:19], "username": q_user or "—",
            "role": q_role or "—", "question": question,
            "answer": content, "refused": bool(is_refused),
            "reason": reason or "", "mode": amode or "",
            "retrieved": ret, "latency_ms": latency,
            "rating": fb.get(amid),
        })
    return out, fb


def _filtered(pairs: List[dict], keyword: str, refused: Optional[int],
              role: str, answered: Optional[int]) -> List[dict]:
    res = []
    for p in pairs:
        if keyword and keyword not in p["question"] and keyword not in p["answer"]:
            continue
        if refused is not None and (1 if p["refused"] else 0) != refused:
            continue
        if role and p["role"] != role:
            continue
        if answered is not None:
            fb = p["mode"] == "fallback" or "当前未配置大模型" in p["answer"]
            is_ok = (not p["refused"]) and (not fb) and bool(p["answer"])
            if (1 if is_ok else 0) != answered:
                continue
        res.append(p)
    res.sort(key=lambda p: p["at"], reverse=True)
    return res


@router.get("/qa", response_model=None)
def qa_logs(start: Optional[str] = None, end: Optional[str] = None,
            keyword: str = "", refused: Optional[int] = Query(None, ge=0, le=1),
            role: str = "", answered: Optional[int] = Query(None, ge=0, le=1),
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user: dict = Depends(_READONLY)):
    pairs, _ = _collect(start, end, current_ent(user))
    filtered = _filtered(pairs, keyword, refused, role, answered)
    total = len(filtered)
    items = filtered[(page - 1) * size:page * size]
    # answer 截断返回，question 完整
    for it in items:
        it["answer_excerpt"] = it["answer"][:500]
        it["retrieved_count"] = len(it.get("retrieved") or [])
        it.pop("answer", None)
        it.pop("retrieved", None)
    return ok({"total": total, "page": page, "size": size, "items": items})


@router.get("/qa/export", response_model=None)
def qa_export(start: Optional[str] = None, end: Optional[str] = None,
              keyword: str = "", refused: Optional[int] = Query(None, ge=0, le=1),
              role: str = "", answered: Optional[int] = Query(None, ge=0, le=1),
              user: dict = Depends(_READONLY)):
    pairs, _ = _collect(start, end, current_ent(user))
    filtered = _filtered(pairs, keyword, refused, role, answered)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间", "账号", "角色", "问题", "回答", "是否拒答", "拒答原因",
                "回答模式", "引用块数", "引用块ID", "耗时ms", "用户反馈"])
    for p in filtered:
        w.writerow([
            p["at"], p["username"], p["role"], p["question"], p["answer"],
            "是" if p["refused"] else "否", p["reason"], p["mode"],
            len(p["retrieved"]), " ".join(map(str, p["retrieved"])),
            p["latency_ms"] or "",
            {1: "赞", -1: "踩"}.get(p["rating"], ""),
        ])
    csv_data = "\ufeff" + buf.getvalue()      # BOM → Excel 不乱码
    return Response(
        content=csv_data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 'attachment; filename="qa_logs_%s.csv"' % (start or "all")})
