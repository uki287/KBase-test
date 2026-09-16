# -*- coding: utf-8 -*-
"""config.py（api/v1）—— 配置模块：LLM(BYOK 多模型) + 检索/分块参数。

LLM 多模型：config_llm 每企业多行（一行=一个模型），is_active 唯一激活。
- GET 列表全量脱敏返回；OPTIONS 登录可见（对话页切换用，不含 Key/端点）；activate 限 admin/cs
- Key 加密存储、GET 脱敏、编辑留空=保留；chat 读激活模型；删除激活项自动提升剩余第一条
检索参数即时生效；分块参数（chunk_size/overlap/parent_chunk_size）仅下次建库生效。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends

from ...config import settings
from ...db import (active_llm, audit, create_llm, delete_llm, get_conn,
                   get_llm, list_llm, set_active_llm, update_llm, upsert_config,
                   add_sensitive_word, list_sensitive_words, update_sensitive_word,
                   delete_sensitive_word)
from ...core import sensitive
from ...core.deps import get_current_user, require_role, current_ent
from ...core.llm_service import test_connection
from ...core.security import decrypt_secret, encrypt_secret, mask_secret
from ...response import AppError, ok
from ...schemas import (LLMProfileIn, RetrievalConfigIn, RetrievalConfigOut,
                        SensitiveWordIn, SensitiveWordUpdateIn)

router = APIRouter(prefix="/config", tags=["config"])
_ADMIN = Depends(require_role("admin"))
_OP = Depends(require_role("admin", "cs"))    # LLM 共享配置：客服(cs)/管理员维护，全员使用
_LOGIN = Depends(get_current_user)


def _pub(row) -> dict:
    """库行 → 对外字段（Key 脱敏，configured 标记是否已配 Key）。"""
    configured = bool(row["api_key_enc"])
    masked = ""
    if configured:
        try:
            masked = mask_secret(decrypt_secret(row["api_key_enc"]))
        except Exception:
            masked = ""
    return {"id": row["id"], "name": row["name"], "api_base": row["api_base"] or "",
            "api_key": masked, "model_name": row["model_name"] or "",
            "temperature": row["temperature"] or 0.3,
            "is_active": bool(row["is_active"]), "configured": configured}


def _shared_rows():
    """共享配置池行（user_id IS NULL，客服/管理员维护）。"""
    return [r for r in list_llm(settings.ENTERPRISE_ID) if r["user_id"] is None]


def _shared_row(cid: int):
    """仅允许操作共享配置行；历史私有行已废弃、不可操作。返回目标行。"""
    row = get_llm(cid)
    if row is None:
        raise AppError(1006, "模型配置不存在")
    if row["user_id"] is not None:
        raise AppError(1002, "该配置为已停用的历史私有配置，请新建共享配置")
    return row


def _need_key(row) -> str:
    if not row or not row["api_key_enc"]:
        raise AppError(3003, "该模型未配置 API Key")
    try:
        return decrypt_secret(row["api_key_enc"])
    except Exception:
        raise AppError(3003, "API Key 解密失败（可能已轮换密钥）")


# ---------------- LLM 共享配置（客服端维护，全员共用） ----------------
@router.get("/llm/options", response_model=None)
def llm_options(_: dict = _LOGIN):
    """对话页模型信息：返回共享池精简字段（customer 只读展示生效模型，不提供切换）。"""
    rows = _shared_rows()
    return ok([{"id": r["id"], "name": r["name"], "model_name": r["model_name"],
                "is_active": bool(r["is_active"])} for r in rows])


@router.get("/llm", response_model=None)
def list_llm_profiles(_: dict = _OP):
    """共享配置列表（客服/管理员维护视角）：不含任何私有配置。"""
    rows = _shared_rows()
    act = active_llm(settings.ENTERPRISE_ID)
    return ok({"items": [_pub(r) for r in rows], "active_id": act["id"] if act else None})


@router.post("/llm", response_model=None)
def create_profile(body: LLMProfileIn, user: dict = _OP):
    """新增共享模型（客服/管理员维护，供客服与终端用户共用）；共享池首个自动激活。"""
    key_enc = encrypt_secret(body.api_key) if body.api_key else ""
    pid = create_llm(settings.ENTERPRISE_ID, body.name, body.api_base, key_enc,
                     body.model_name, body.temperature, user["username"], user_id=None)
    audit(get_conn(), settings.ENTERPRISE_ID, user["username"], "config_llm", str(pid), "create")
    return ok(_pub(get_llm(pid)))


@router.put("/llm/{cid}", response_model=None)
def update_profile(cid: int, body: LLMProfileIn, user: dict = _OP):
    row = _shared_row(cid)
    fields = {"name": body.name or row["name"], "api_base": body.api_base,
              "model_name": body.model_name, "temperature": body.temperature}
    if body.clear_key:                            # 显式清空（忽略 api_key）
        fields["api_key_enc"] = ""
    elif body.api_key:                            # 传了新 Key 才覆盖，留空=保留
        fields["api_key_enc"] = encrypt_secret(body.api_key)
    update_llm(cid, settings.ENTERPRISE_ID, fields, user["username"])
    audit(get_conn(), settings.ENTERPRISE_ID, user["username"], "config_llm", str(cid), "update",
          before=str({k: row[k] for k in ("name", "api_base", "model_name", "temperature") if k in row.keys()}),
          after=str({k: fields.get(k) for k in fields}))
    return ok(_pub(get_llm(cid)))


@router.delete("/llm/{cid}", response_model=None)
def delete_profile(cid: int, user: dict = _OP):
    _shared_row(cid)
    if not delete_llm(cid):
        raise AppError(1006, "模型配置不存在")
    audit(get_conn(), settings.ENTERPRISE_ID, user["username"], "config_llm", str(cid), "delete")
    return ok(message="已删除")


@router.post("/llm/{cid}/activate", response_model=None)
def activate_profile(cid: int, user: dict = _OP):
    """激活共享模型（共享池内唯一生效，客服与终端用户随之使用）。"""
    _shared_row(cid)
    set_active_llm(cid, settings.ENTERPRISE_ID, actor=user["username"], user_id=None)
    return ok({"active_id": cid})


@router.post("/llm/{cid}/test", response_model=None)
def test_profile(cid: int, user: dict = _OP):
    row = _shared_row(cid)
    key = _need_key(row)
    ok_flag, latency, code, msg = test_connection(
        row["api_base"] or "", key, row["model_name"] or "gpt-3.5-turbo")
    if not ok_flag:
        raise AppError(code, msg)
    return ok({"ok": True, "latency_ms": latency, "profile_id": cid})


@router.post("/llm/test", response_model=None)
def test_active_llm(user: dict = _OP):
    """测试当前生效的共享模型。"""
    row = active_llm(settings.ENTERPRISE_ID)
    if row is None:
        raise AppError(3003, "尚未配置任何模型")
    key = _need_key(row)
    ok_flag, latency, code, msg = test_connection(
        row["api_base"] or "", key, row["model_name"] or "gpt-3.5-turbo")
    if not ok_flag:
        raise AppError(code, msg)
    return ok({"ok": True, "latency_ms": latency, "profile_id": row["id"]})


# ---------------- 检索 / 分块（保持每企业单行）----------------
@router.get("/retrieval", response_model=None)
def get_retrieval(_: dict = _ADMIN):
    conn = get_conn()
    row = conn.execute("SELECT * FROM config_retrieval WHERE enterprise_id=?",
                       (settings.ENTERPRISE_ID,)).fetchone()
    conn.close()
    return ok(RetrievalConfigOut(
        chunk_size=row["chunk_size"], chunk_overlap=row["chunk_overlap"],
        parent_chunk_size=row["parent_chunk_size"], top_k=row["top_k"],
        similarity_threshold=row["similarity_threshold"],
        enable_hybrid=bool(row["enable_hybrid"]), enable_rerank=bool(row["enable_rerank"]),
        rerank_top_k=row["rerank_top_k"]).model_dump())


@router.put("/retrieval", response_model=None)
def put_retrieval(body: RetrievalConfigIn, user: dict = _ADMIN):
    conn = get_conn()
    try:
        old = conn.execute("SELECT * FROM config_retrieval WHERE enterprise_id=?",
                           (settings.ENTERPRISE_ID,)).fetchone()
        fields = body.model_dump()
        new = upsert_config(conn, "config_retrieval", settings.ENTERPRISE_ID,
                            fields, user["username"])
        audit(conn, settings.ENTERPRISE_ID, user["username"], "config_retrieval", "1", "update",
              before=str({k: old[k] for k in fields}),
              after=str({k: new[k] for k in fields}))
    finally:
        conn.close()
    return ok(RetrievalConfigOut(**fields).model_dump())


# ---------------- 敏感词库（企业自定义词表，基线词库为只读文件）----------------
# 读：admin + cs；写（增删改）：仅 admin。词表变更后 invalidate 使缓存秒级生效。
@router.get("/sensitive/stats", response_model=None)
def sensitive_stats(_: dict = _OP):
    """词表概况：当前生效词数、被短词守卫跳过的词数、基线文件是否就绪。"""
    ent = current_ent(_)
    return ok(sensitive.stats(ent))


@router.get("/sensitive", response_model=None)
def list_sensitive(_: dict = _OP):
    """敏感词列表（企业自定义；基线词库为只读文件不在此列出）。"""
    ent = current_ent(_)
    rows = list_sensitive_words(ent)
    items = [{"id": r["id"], "word": r["word"], "enabled": bool(r["enabled"]),
              "allow_short": bool(r["allow_short"]), "note": r["note"] or "",
              "created_by": r["created_by"] or "", "created_at": r["created_at"]}
             for r in rows]
    return ok({"items": items, "stats": sensitive.stats(ent)})


@router.post("/sensitive", response_model=None)
def add_sensitive(body: SensitiveWordIn, user: dict = _ADMIN):
    """新增企业自定义敏感词（同企业唯一）。短词（≤2字）需显式 allow_short 才生效。"""
    ent = current_ent(user)
    word = (body.word or "").strip()
    if not word:
        raise AppError(1000, "敏感词不能为空")
    try:
        wid = add_sensitive_word(ent, word, body.allow_short, body.note, user["username"])
    except Exception as e:
        # UNIQUE 冲突
        if "UNIQUE" in str(e):
            raise AppError(1000, f"敏感词「{word}」已存在")
        raise
    sensitive.invalidate(ent)          # 秒级生效
    return ok({"id": wid, "word": word, "enabled": True,
               "allow_short": bool(body.allow_short), "note": body.note})


@router.put("/sensitive/{wid}", response_model=None)
def update_sensitive(wid: int, body: SensitiveWordUpdateIn, user: dict = _ADMIN):
    """更新某个敏感词（仅同企业）：启用/停用、短词豁免、备注。"""
    ent = current_ent(user)
    fields = {}
    if body.enabled is not None:
        fields["enabled"] = 1 if body.enabled else 0
    if body.allow_short is not None:
        fields["allow_short"] = 1 if body.allow_short else 0
    if body.note is not None:
        fields["note"] = body.note
    if not fields:
        raise AppError(1000, "无变更内容")
    if not update_sensitive_word(wid, ent, fields):
        raise AppError(1006, "敏感词不存在")
    sensitive.invalidate(ent)          # 秒级生效
    return ok(message="已更新")


@router.delete("/sensitive/{wid}", response_model=None)
def remove_sensitive(wid: int, user: dict = _ADMIN):
    """删除企业自定义敏感词（仅同企业）。"""
    ent = current_ent(user)
    if not delete_sensitive_word(wid, ent):
        raise AppError(1006, "敏感词不存在")
    sensitive.invalidate(ent)          # 秒级生效
    return ok(message="已删除")
