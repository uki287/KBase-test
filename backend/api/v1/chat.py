# -*- coding: utf-8 -*-
"""chat.py（api/v1）—— 对话：会话管理 + SSE 流式问答（检索 → 引用 → LLM 生成）。

SSE 事件：stage / citations / delta / done / error（对齐开发技术文档 §5.4）。
拒答：向量余弦 + 词法两段式（should_reject）；LLM 走 BYOK 配置，无 Key 返回 3003。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ...config import settings
from ...core import sensitive
from ...core.deps import current_ent, get_current_user, require_role
from ...core.llm_service import collect_chat, stream_chat
from ...core.rag_service import doc_prompts, retrieve, top_k
from ...core.redact import safe_error
from ...core.security import decrypt_secret
from ...db import active_llm, fetch_one, get_conn, get_support, log_sensitive_hit
from ...response import AppError, ok
from ...schemas import ChatMessageIn, SessionCreate

router = APIRouter(prefix="/chat", tags=["chat"])

# 真流式开关：默认开启；置 CHAT_TRUE_STREAM=0 可回退到"整段生成后再脱敏推送"
_TRUE_STREAM = os.getenv("CHAT_TRUE_STREAM", "1") == "1"


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def build_context(hits, max_blocks: int = 5, max_chars: int = 1200) -> str:
    """拼装 LLM 上下文：优先用【父块原文】（完整语义），按文本指纹去重，
    避免同源碎片与 section/clause 同内容重复占坑。

    旧实现只取子块前 200 字，导致模型看到的是截断碎片（准确率首要瓶颈）。
    """
    lines, seen = [], set()
    for h in hits:
        body = (h.parent_content or h.content or "").strip()
        if not body:
            continue
        fp = (h.doc_name, body[:80])          # 同文档 + 同开头 80 字视为重复
        if fp in seen:
            continue
        seen.add(fp)
        if len(body) > max_chars:
            body = body[:max_chars] + "…"
        sec = (h.section_path or "（无章节）").strip()
        lines.append(f"〔{len(lines) + 1}〕《{h.doc_name}》- {sec}\n{body}")
        if len(lines) >= max_blocks:
            break
    return "\n\n".join(lines) if lines else "（本次未检索到相关知识库内容）"


def _require_session(sid: str, user: dict) -> dict:
    row = fetch_one(get_conn(), "SELECT * FROM session WHERE session_id=?", (sid,))
    # 跨企业一律按「不存在」处理（不泄露他企业会话的存在性）
    if not row or row["enterprise_id"] != current_ent(user):
        raise AppError(3001, "会话不存在")
    if row["user_id"] != int(user["sub"]) and user["role"] != "admin":
        raise AppError(1002, "权限不足")
    return row


def _history_messages(sid: str, reset_at=None):
    """多轮上下文：取该会话最近 N 轮的 用户问 + AI 答（跳过"清空上下文"之前的消息）。

    每轮最多 CHAT_HISTORY_ROUNDS，每条截断到 CHAT_HISTORY_MAX_CHARS，避免 token 膨胀。
    """
    limit = settings.CHAT_HISTORY_ROUNDS * 2
    conn = get_conn()
    try:
        sql = "SELECT role, content FROM message WHERE session_id=?"
        params = [sid]
        if reset_at:
            sql += " AND created_at > ?"
            params.append(reset_at)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    out = []
    for r in reversed(rows):
        txt = (r["content"] or "").strip()
        if not txt:
            continue
        if len(txt) > settings.CHAT_HISTORY_MAX_CHARS:
            txt = txt[:settings.CHAT_HISTORY_MAX_CHARS] + "…"
        out.append({"role": "user" if r["role"] == "user" else "assistant", "content": txt})
    return out


class RewriteIn(BaseModel):
    text: str


@router.post("/sessions", response_model=None)
def create_session(body: SessionCreate, user: dict = Depends(get_current_user)):
    sid = f"s-{uuid.uuid4().hex[:12]}"
    conn = get_conn()
    conn.execute("INSERT INTO session(session_id,enterprise_id,user_id,title) VALUES(?,?,?,?)",
                 (sid, current_ent(user), int(user["sub"]), body.title or "新对话"))
    conn.commit()
    conn.close()
    return ok({"session_id": sid})


@router.get("/sessions", response_model=None)
def list_sessions(user: dict = Depends(get_current_user)):
    """会话列表（左栏用）。V6.17：补 last_message / last_at，并按「最后活动时间」倒序，
    否则 30 个会话标题全是「新对话」根本认不出谁是谁。

    多租户：**始终限定在当前企业内**（admin 也只是「企业内的 admin」，不跨企业）。
    """
    conn = get_conn()
    sql = ("""SELECT s.session_id, s.title, s.created_at,
                     (SELECT m.content FROM message m
                       WHERE m.session_id=s.session_id AND m.role='user'
                       ORDER BY m.id DESC LIMIT 1) AS last_message,
                     (SELECT MAX(m.created_at) FROM message m
                       WHERE m.session_id=s.session_id) AS last_at
              FROM session s {where} LIMIT 100""")
    if user["role"] == "admin":
        rows = conn.execute(sql.format(where="WHERE s.enterprise_id=?"),
                            (current_ent(user),)).fetchall()
    else:
        rows = conn.execute(sql.format(where="WHERE s.enterprise_id=? AND s.user_id=?"),
                            (current_ent(user), int(user["sub"]))).fetchall()
    conn.close()
    items = [{"session_id": r["session_id"], "title": r["title"], "created_at": r["created_at"],
              "last_message": (r["last_message"] or "")[:60],
              "last_at": r["last_at"] or r["created_at"]} for r in rows]
    # 按最后活动时间倒序（无消息的旧会话自然沉底）
    items.sort(key=lambda x: x["last_at"] or "", reverse=True)
    return ok(items)


@router.get("/sessions/{sid}", response_model=None)
def get_session(sid: str, user: dict = Depends(get_current_user)):
    row = _require_session(sid, user)
    reset_at = row["context_reset_at"] if "context_reset_at" in row.keys() else None
    conn = get_conn()
    # 与 LLM 上下文同一套边界：只回放「清空上下文」之后的消息，
    # 否则用户点了清空、重新进入会话又看到旧消息，会以为没清成功。
    # （旧消息仍保留在库中，问答日志/运营看板/审计照常可查）
    if reset_at:
        rows = conn.execute("SELECT * FROM message WHERE session_id=? AND created_at > ? "
                            "ORDER BY id", (sid, reset_at)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM message WHERE session_id=? ORDER BY id",
                            (sid,)).fetchall()
    conn.close()
    return ok([{"role": r["role"], "content": r["content"], "is_ai": bool(r["is_ai"]),
                "citations": json.loads(r["citations"]) if r["citations"] else [],
                "is_refused": bool(r["is_refused"]),
                # V6.16：补回 message_id / 耗时 / 回答模式 —— 否则历史回放时
                # 👍👎、耗时、「引用回显」标识都不显示，与当场提问体验不一致
                "message_id": r["message_id"], "latency_ms": r["latency_ms"],
                "answer_mode": r["answer_mode"]} for r in rows])


@router.delete("/sessions/{sid}", response_model=None)
def delete_session(sid: str, user: dict = Depends(get_current_user)):
    _require_session(sid, user)
    conn = get_conn()
    conn.execute("DELETE FROM message WHERE session_id=?", (sid,))
    conn.execute("DELETE FROM session WHERE session_id=?", (sid,))
    conn.commit()
    conn.close()
    return ok(message="已删除")


def build_system_prompt(extra: str = "") -> str:
    """系统提示（线上与离线评测复用同一份，避免口径漂移）。"""
    content = ("你是企业知识库智能客服，只能依据下方「参考资料」回答，严禁编造或臆测：\n"
               "1. 资料中有答案：充分运用资料信息作答，并直接写明来源，"
               "例如「根据《七天无理由退换货服务政策》适用范围……」，不要只写数字编号〔1〕；\n"
               "2. 资料中没有答案或信息不足：明确说明「知识库中未找到相关依据」，"
               "并建议转人工客服，不要猜测、不要编造；\n"
               "3. 回答简洁直接、分点清晰，避免冗长与重复；\n"
               "4. 用纯文本作答，不要使用 Markdown 标记（如 ** 加粗、# 标题、表格符号），"
               "便于界面直接展示；\n"
               "5. 若用户问的是故障现象/症状/报错（例如「显示消失」「不制冷」「无法启动」"
               "「按钮不起作用」）：\n"
               "   - 只要资料中存在【相关现象描述】（不要求字面完全一致），就必须给出"
               "对应的「可能原因」与「检查/处理建议」，不得轻易说未找到；\n"
               "   - 资料中若有多个相近现象条目，按与用户描述【最贴近】的那一条作答，"
               "必要时补充其他可能条目；\n"
               "   - 回答结构：最匹配的现象 → 原因 → 建议的检查/处理步骤；\n"
               "   - 只有在资料中完全没有任何相近现象或原因时，才说明未找到并建议转人工。")
    if extra:
        content += "\n\n【本次命中文档的附加指引，请按文件特性约束回答】\n" + extra
    return content


@router.post("/sessions/{sid}/messages", response_model=None)
async def chat_message(sid: str, body: ChatMessageIn, user: dict = Depends(get_current_user)):
    sess_row = _require_session(sid, user)
    ent = current_ent(user)
    try:
        reset_at = sess_row["context_reset_at"]
    except Exception:
        reset_at = None
    # 输入侧敏感词拦截：命中 → 4001（不回显命中词、不落库提问），仅记命中日志
    bad = sensitive.check(body.content, ent)
    if bad:
        log_sensitive_hit(ent, "input", bad, sid, user.get("username"))
        raise AppError(4001, "您的问题包含敏感内容，无法提交")
    k = top_k(ent)
    # 检索（含 rerank 推理）放线程池，避免同步阻塞事件循环；
    # 实测「进程首条异步检索」偶发异常（错误信息为空），故重试一次后再优雅降级。
    r, refused, reason = None, False, None
    for attempt in range(2):
        try:
            r, refused, reason = await asyncio.to_thread(retrieve, body.content, k, ent)
            break
        except Exception:
            if attempt:
                r = {"hits": [], "top1_vec": None, "lex_top1": 0.0,
                     "rerank_top": None, "elapsed": 0.0}
    # 引用摘要也是输出旁路：必须脱敏后再下发给前端/落库，避免整段 mask 之外漏出原文
    citations = []
    for h in r["hits"]:
        snippet, masked = sensitive.mask(h.content[:200], ent)
        for w in masked:
            log_sensitive_hit(ent, "output", w, sid, user.get("username"))
        citations.append({"chunk_id": h.chunk_id, "doc_name": h.doc_name,
                          "section_path": h.section_path, "snippet": snippet})
    retrieved_ids = [h.chunk_id for h in r["hits"]]
    t0 = time.time()

    async def gen():
        # 多轮上下文：在落库本轮提问之前取，避免把"当前问题"重复注入到 history（会重复且虚增轮数）
        # 边界受「清空上下文」约束（只取 context_reset_at 之后的消息）
        hist = _history_messages(sid, reset_at)
        used_rounds = len(hist) // 2
        # 先落库用户提问（stats qa_count / 历史回放用）
        user_mid = f"u-{uuid.uuid4().hex[:10]}"
        conn = get_conn()
        conn.execute("INSERT INTO message(message_id,session_id,role,content,is_ai) VALUES(?,?,?,?,0)",
                     (user_mid, sid, "user", body.content))
        # V6.17：标题仍是默认值时，用首次提问自动命名（否则左栏里全是「新对话」，无法辨认）
        cur = conn.execute("SELECT title FROM session WHERE session_id=?", (sid,)).fetchone()
        if cur is not None and (cur["title"] or "").strip() in ("", "新对话"):
            auto = " ".join(body.content.split())[:20] or "新对话"
            conn.execute("UPDATE session SET title=? WHERE session_id=?", (auto, sid))
        conn.commit()
        conn.close()

        yield _sse("stage", {"stage": "retrieving", "msg": "检索知识库"})
        yield _sse("citations", {"citations": citations})
        if refused:
            mid = f"m-{uuid.uuid4().hex[:10]}"
            # 转人工入口开关：后台「客服与转人工」配置控制（关闭后前端拒答卡不出现该入口）
            suggest_human = bool(get_support(ent)["show_human"])
            conn = get_conn()
            conn.execute("INSERT INTO message(message_id,session_id,role,content,is_ai,is_refused,"
                         "refused_reason,retrieved_chunk_ids) VALUES(?,?,?,?,1,1,?,?)",
                         (mid, sid, "assistant", "", reason,
                          json.dumps(retrieved_ids)))
            conn.commit()
            conn.close()
            yield _sse("done", {"message_id": mid, "is_refused": True, "reason": reason,
                                "suggest_human": suggest_human, "used_rounds": 0,
                                "latency_ms": int((time.time() - t0) * 1000),
                                "retrieved": retrieved_ids, "ai_label": True})
            return
        # LLM：客服端维护的共享激活模型（客服与终端用户共用）；无 Key → 引用回显兜底
        row = active_llm(ent)
        answer, mode = "", "fallback"
        if row and row["api_key_enc"]:
            try:
                key = decrypt_secret(row["api_key_enc"])
                # RAG：把命中引用作为上下文注入用户消息（核心修复 — 否则 LLM 没有引用就只能瞎答）
                context = build_context(r["hits"])
                # 文件级提示词：命中文档配置的附加指引（限量限长，防止多文件冲突）
                extra = doc_prompts([h.doc_name for h in r["hits"]], enterprise_id=ent)
                sys_content = build_system_prompt(extra)
                messages = [{"role": "system", "content": sys_content}] + hist + [
                    {"role": "user",
                     "content": f"问题：{body.content}\n\n参考资料：\n{context}"},
                ]
                mode = "llm"
                stream = stream_chat(row["api_base"] or "",
                                     key, row["model_name"] or "gpt-3.5-turbo",
                                     float(row["temperature"] or 0.3), messages,
                                     max_tokens=settings.LLM_MAX_TOKENS)
                if _TRUE_STREAM:
                    # 真流式：逐 delta 增量脱敏，首字在生成结束前即可推送
                    async for piece, words in sensitive.mask_stream_async(stream, ent):
                        for w in words:
                            log_sensitive_hit(ent, "output", w, sid, user.get("username"))
                        answer += piece
                        yield _sse("delta", {"text": piece})
                else:
                    # 回退分支（CHAT_TRUE_STREAM=0）：整段生成后统一 mask
                    async for delta in stream:
                        answer += delta
                    answer, masked = sensitive.mask(answer, ent)
                    for w in masked:
                        log_sensitive_hit(ent, "output", w, sid, user.get("username"))
                    for i in range(0, len(answer), 90):
                        yield _sse("delta", {"text": answer[i:i + 90]})
            except Exception as e:
                # 真流式可能已推送半段：把已脱敏内容落库，避免"前端有答案、库里没记录"
                if answer:
                    answer, _ = sensitive.mask(answer, ent)   # 幂等：已是脱敏文本时不改变
                    conn = get_conn()
                    try:
                        conn.execute(
                            "INSERT INTO message(message_id,session_id,role,content,citations,"
                            "retrieved_chunk_ids,latency_ms,is_ai,is_refused,answer_mode,model_name) "
                            "VALUES(?,?,?,?,?,?,?,1,0,?,?)",
                            (f"m-{uuid.uuid4().hex[:10]}", sid, "assistant", answer,
                             json.dumps(citations, ensure_ascii=False),
                             json.dumps(retrieved_ids),
                             int((time.time() - t0) * 1000), "llm_partial",
                             row["model_name"] if row else None))
                        conn.commit()
                    finally:
                        conn.close()
                # 终端客户可见的错误出口：服务端留完整原文，对外只回脱敏后的短文本
                print(f"[chat] 大模型调用失败: {e!r}", flush=True)
                yield _sse("error", {"code": 3003,
                                     "message": f"大模型调用失败：{safe_error(e)}"})
                return
        else:
            seg = [f"〔{c['doc_name']} · {str(c.get('section_path') or '').rsplit(' / ', 1)[-1]}〕{c['snippet']}"
                   for c in citations[:3]]
            answer = ("（当前未配置大模型 API Key，以下为知识库引用回显；"
                      "在「配置中心」填入模型后将自动生成正式回答）\n\n" + "\n\n".join(seg)) \
                if seg else "（未检索到与问题相关的知识内容）"
            # 输出侧脱敏（引用回显同样可能含敏感词）
            answer, masked = sensitive.mask(answer, ent)
            for w in masked:
                log_sensitive_hit(ent, "output", w, sid, user.get("username"))
            for i in range(0, len(answer), 90):
                yield _sse("delta", {"text": answer[i:i + 90]})

        mid = f"m-{uuid.uuid4().hex[:10]}"
        latency = int((time.time() - t0) * 1000)
        yield _sse("done", {"message_id": mid, "is_refused": False, "latency_ms": latency,
                            "retrieved": retrieved_ids, "ai_label": True, "answer_mode": mode,
                            "used_rounds": used_rounds})
        # 落库 AI 回答（用户提问已在流开始处落库）
        conn = get_conn()
        conn.execute("INSERT INTO message(message_id,session_id,role,content,citations,"
                     "retrieved_chunk_ids,latency_ms,is_ai,is_refused,answer_mode,model_name) "
                     "VALUES(?,?,?,?,?,?,?,1,0,?,?)",
                     (mid, sid, "assistant", answer, json.dumps(citations, ensure_ascii=False),
                      json.dumps(retrieved_ids), latency, mode,
                      row["model_name"] if (mode == "llm" and row) else None))
        conn.commit()
        conn.close()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/feedback", response_model=None)
def feedback(body: dict, user: dict = Depends(get_current_user)):
    mid = body.get("message_id")
    rating = body.get("rating")
    if not mid or rating not in (1, -1):
        raise AppError(1000, "参数错误")
    ent = current_ent(user)
    conn = get_conn()
    try:
        # 归属校验：message 必须属于当前企业的会话；查不到静默成功，不泄露消息是否存在
        own = conn.execute(
            "SELECT 1 FROM message m JOIN session s ON s.session_id=m.session_id "
            "WHERE m.message_id=? AND s.enterprise_id=?", (mid, ent)).fetchone()
        if own:
            conn.execute("INSERT INTO feedback(message_id,user_id,rating) VALUES(?,?,?)",
                         (mid, int(user["sub"]), rating))
            conn.commit()
    finally:
        conn.close()
    return ok(message="已记录")


# ---------------- 对话页体验：引用详情 / 高频问题 / 热线 / 话术改写 / 清空上下文 ----------------

@router.get("/citations/{chunk_id}", response_model=None)
def citation_detail(chunk_id: int, user: dict = Depends(get_current_user)):
    """引用详情：完整知识块内容 + 溯源信息（对话页点开引用查看原文）。"""
    ent = current_ent(user)
    from scripts.parser.store import SQLiteStore
    store = SQLiteStore(settings.KB_DB_PATH, ent)
    try:
        # 必须带企业条件，否则可按 chunk_id 越权读他企业原文
        row = store.conn.execute(
            "SELECT id,doc_name,section_path,content,char_start,char_end,"
            "COALESCE(level,'clause'),COALESCE(clause_no,'') FROM chunk "
            "WHERE id=? AND enterprise_id=?",
            (chunk_id, ent)).fetchone()
    finally:
        store.close()
    if row is None:
        raise AppError(1006, "引用块不存在")
    return ok({"chunk_id": row[0], "doc_name": row[1] or "", "section_path": row[2] or "",
               "content": row[3] or "", "char_start": row[4], "char_end": row[5],
               "level": row[6], "clause_no": row[7]})


@router.get("/hot-questions", response_model=None)
def hot_questions(limit: int = 6, user: dict = Depends(get_current_user)):
    """空态快捷提问：真实高频问题（按提问次数聚合），按当前企业隔离。"""
    limit = max(1, min(limit, 12))
    ent = current_ent(user)
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT m.content, COUNT(*) AS c FROM message m "
            "JOIN session s ON m.session_id=s.session_id "
            "WHERE m.role='user' AND s.enterprise_id=? "
            "AND length(m.content) BETWEEN 4 AND 60 GROUP BY m.content "
            "ORDER BY c DESC, m.content LIMIT ?", (ent, limit)).fetchall()
    finally:
        conn.close()
    return ok([{"question": r[0], "count": r[1]} for r in rows])


@router.get("/hotline", response_model=None, deprecated=True)
def hotline(user: dict = Depends(get_current_user)):
    """客服热线（**已废弃**，保留仅为兼容旧前端/外部调用）。

    前端自 V6.18 起统一走 `GET /config/support`（一次拿热线 + 拒答文案 + 入口开关），
    本接口不再被调用；如需热线单一来源，请用 /config/support 的 effective_hotline。
    """
    return ok({"hotline": get_support(current_ent(user))["effective_hotline"]})


@router.post("/rewrite", response_model=None)
async def rewrite_to_cs(body: RewriteIn, user: dict = Depends(require_role("admin", "cs"))):
    """把知识库答案改写为可直接发给客户的【客服话术】（需已配置大模型）。

    权限：运营类操作，仅管理员/客服可用（PRD §2.2），终端客户不可调用（否则白耗大模型额度）。
    """
    text = (body.text or "").strip()
    if not text:
        raise AppError(1000, "内容为空")
    ent = current_ent(user)
    row = active_llm(ent)
    if not row or not row["api_key_enc"]:
        raise AppError(3003, "尚未配置大模型，无法生成客服话术")
    key = decrypt_secret(row["api_key_enc"])
    messages = [
        {"role": "system",
         "content": "你是资深电商客服。请把给出的知识库答案改写为【可直接发给客户的话术】："
                    "口吻礼貌自然、去掉「根据《XX》」等内部引用标记、保留全部关键信息与数字、"
                    "分点清晰、不超过 200 字。只输出话术本身，不要解释。"},
        {"role": "user", "content": text[:1500]},
    ]
    try:
        out = await collect_chat(row["api_base"] or "", key,
                                 row["model_name"] or "gpt-3.5-turbo",
                                 float(row["temperature"] or 0.3), messages)
    except Exception as e:
        print(f"[chat] 话术生成失败: {e!r}", flush=True)     # 服务端留原文，对外脱敏
        raise AppError(3003, f"话术生成失败：{safe_error(e)}")
    # 输出侧脱敏：话术同样可能带出敏感词
    out, masked = sensitive.mask(out.strip(), ent)
    for w in masked:
        log_sensitive_hit(ent, "output", w, None, user.get("username"))
    return ok({"text": out})


@router.post("/sessions/{sid}/clear-context", response_model=None)
def clear_context(sid: str, user: dict = Depends(get_current_user)):
    """清空该会话的多轮上下文：此后提问不再参考之前的对话。"""
    _require_session(sid, user)
    conn = get_conn()
    conn.execute("UPDATE session SET context_reset_at=CURRENT_TIMESTAMP WHERE session_id=?",
                 (sid,))
    conn.commit()
    conn.close()
    return ok(message="已清空上下文，后续提问不再参考之前的对话")
