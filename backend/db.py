# -*- coding: utf-8 -*-
"""db.py —— SQLite 元数据库（app.db）：连接、建表、种子、查询助手、LLM 多模型 profile。

与知识库向量库（data/kb_store.db）分离；本库存结构化元数据：
enterprise / user / config_llm(多行=多模型,is_active 唯一激活) / config_retrieval /
session / message / feedback / task_status / audit_log。
config_llm 语义（V6.1 起）：每企业多行，一行 = 一个模型配置（name/api_base/key/model/temperature）；
is_active=1 的行 = 当前激活模型（chat 使用）。旧单行库自动迁移为 name='默认模型' + 激活。
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import settings
from .core.constants import (DEFAULT_REJECT_RERANK_THRESHOLD,
                             DEFAULT_SIMILARITY_THRESHOLD)
from .core.security import hash_password

_lock = threading.Lock()


def get_conn() -> sqlite3.Connection:
    Path(settings.SQLITE_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    """建表 + 默认企业/管理员/配置 + LLM 迁移与激活保证（幂等）。"""
    with _lock:
        conn = get_conn()
        try:
            conn.executescript(f"""
            CREATE TABLE IF NOT EXISTS enterprise (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS user (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS config_llm (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                user_id INTEGER DEFAULT NULL,
                name TEXT DEFAULT '默认模型',
                api_base TEXT, api_key_enc TEXT, model_name TEXT,
                temperature REAL DEFAULT 0.3,
                is_active INTEGER DEFAULT 0,
                last_applied_at TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT
            );
            CREATE TABLE IF NOT EXISTS config_retrieval (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                chunk_size INTEGER DEFAULT 512, chunk_overlap INTEGER DEFAULT 64,
                parent_chunk_size INTEGER DEFAULT 1536,
                top_k INTEGER DEFAULT 5,
                similarity_threshold REAL DEFAULT {DEFAULT_SIMILARITY_THRESHOLD},
                reject_rerank_threshold REAL DEFAULT {DEFAULT_REJECT_RERANK_THRESHOLD},
                enable_hybrid INTEGER DEFAULT 1, enable_rerank INTEGER DEFAULT 1,
                rerank_top_k INTEGER DEFAULT 20,
                last_applied_at TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT
            );
            CREATE TABLE IF NOT EXISTS config_support (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                support_hotline TEXT DEFAULT '',   -- 空 = 回落 settings.SUPPORT_HOTLINE
                reject_title TEXT DEFAULT '',      -- 空 = 回落内置默认文案
                reject_hint TEXT DEFAULT '',
                show_human INTEGER DEFAULT 1,      -- 拒答卡是否展示「转人工客服」入口
                last_applied_at TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_by TEXT
            );
            CREATE TABLE IF NOT EXISTS session (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT UNIQUE NOT NULL,
                enterprise_id TEXT NOT NULL, user_id INTEGER NOT NULL,
                title TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS message (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT UNIQUE NOT NULL,
                session_id TEXT NOT NULL, role TEXT NOT NULL,
                content TEXT, citations TEXT, retrieved_chunk_ids TEXT,
                latency_ms INTEGER, is_ai INTEGER DEFAULT 0,
                is_refused INTEGER DEFAULT 0, refused_reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id TEXT NOT NULL, user_id INTEGER,
                rating INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS task_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT UNIQUE NOT NULL,
                enterprise_id TEXT NOT NULL,
                doc_id INTEGER,
                stage TEXT DEFAULT 'pending',
                progress INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                retry_count INTEGER DEFAULT 0,
                error_msg TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT, actor TEXT, table_name TEXT,
                record_id TEXT, action TEXT, before_val TEXT, after_val TEXT,
                ip TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            -- 敏感词：企业自定义词表（基线词库为只读文件，不入库）
            CREATE TABLE IF NOT EXISTS sensitive_word (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                word TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                allow_short INTEGER NOT NULL DEFAULT 0,
                note TEXT DEFAULT '',
                created_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE UNIQUE INDEX IF NOT EXISTS ux_sensitive_word ON sensitive_word(enterprise_id, word);
            -- 敏感词命中记录（PRD 要求"记录命中日志持续调优"）
            CREATE TABLE IF NOT EXISTS sensitive_hit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enterprise_id TEXT NOT NULL,
                direction TEXT NOT NULL,
                word TEXT NOT NULL,
                session_id TEXT,
                actor TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            _ensure_extra_columns(conn)      # 老库补 name/is_active（config_llm）
            _seed(conn)
            _ensure_active_llm(conn)         # 迁移旧单行 & 保证恰好一个激活
            conn.commit()
        finally:
            conn.close()


def _ensure_extra_columns(conn: sqlite3.Connection) -> None:
    for ddl in ("ALTER TABLE config_llm ADD COLUMN user_id INTEGER DEFAULT NULL",
                "ALTER TABLE config_llm ADD COLUMN name TEXT DEFAULT '默认模型'",
                "ALTER TABLE config_llm ADD COLUMN is_active INTEGER DEFAULT 0",
                "ALTER TABLE message ADD COLUMN answer_mode TEXT",
                "ALTER TABLE message ADD COLUMN model_name TEXT",
                "ALTER TABLE session ADD COLUMN context_reset_at TIMESTAMP",
                # 操作审计补 IP（批次 B：PRD 验收要求审计记录含 IP）
                "ALTER TABLE audit_log ADD COLUMN ip TEXT DEFAULT ''",
                # 拒答闸门第二判据（2026-09-10 全量 108 条校准：vec<0.475 且 rerank<0.505）
                f"ALTER TABLE config_retrieval ADD COLUMN reject_rerank_threshold "
                f"REAL DEFAULT {DEFAULT_REJECT_RERANK_THRESHOLD}"):
        try:
            conn.execute(ddl)
        except Exception:
            pass


def _seed(conn: sqlite3.Connection) -> None:
    if not conn.execute("SELECT 1 FROM enterprise WHERE enterprise_id=?",
                        (settings.ENTERPRISE_ID,)).fetchone():
        conn.execute("INSERT INTO enterprise(enterprise_id,name) VALUES(?,?)",
                     (settings.ENTERPRISE_ID, settings.DEFAULT_ENTERPRISE))
    if not conn.execute("SELECT 1 FROM user WHERE username=?",
                        (settings.DEFAULT_ADMIN_USER,)).fetchone():
        conn.execute("INSERT INTO user(enterprise_id,username,password_hash,role) VALUES(?,?,?,?)",
                     (settings.ENTERPRISE_ID, settings.DEFAULT_ADMIN_USER,
                      hash_password(settings.DEFAULT_ADMIN_PASS), "admin"))
    if not conn.execute("SELECT 1 FROM config_retrieval WHERE enterprise_id=?",
                        (settings.ENTERPRISE_ID,)).fetchone():
        conn.execute("INSERT INTO config_retrieval(enterprise_id) VALUES(?)",
                     (settings.ENTERPRISE_ID,))
    if not conn.execute("SELECT 1 FROM config_support WHERE enterprise_id=?",
                        (settings.ENTERPRISE_ID,)).fetchone():
        conn.execute("INSERT INTO config_support(enterprise_id) VALUES(?)",
                     (settings.ENTERPRISE_ID,))


def _ensure_active_llm(conn: sqlite3.Connection) -> None:
    """共享池激活保证（V6.6c 起 LLM 配置收敛为企业共享池，user_id IS NULL 由客服/管理员维护）：
    1) 历史遗留私有行(user_id IS NOT NULL)一律取消激活（不再作为生效模型）；
    2) 保证共享池恰好一行 is_active=1（无行则插入默认模型并激活）。"""
    conn.execute("UPDATE config_llm SET is_active=0 "
                 "WHERE enterprise_id=? AND user_id IS NOT NULL",
                 (settings.ENTERPRISE_ID,))
    rows = conn.execute("SELECT id, is_active FROM config_llm "
                        "WHERE enterprise_id=? AND user_id IS NULL ORDER BY id",
                        (settings.ENTERPRISE_ID,)).fetchall()
    if not rows:                              # 共享池空 → 插入默认模型并激活
        conn.execute("INSERT INTO config_llm(enterprise_id,name,model_name,temperature,is_active) "
                     "VALUES(?,?,?,?,1)",
                     (settings.ENTERPRISE_ID, "默认模型", "gpt-3.5-turbo", 0.3))
        return
    if not any(r["is_active"] for r in rows):
        conn.execute("UPDATE config_llm SET is_active=1 WHERE id=?",
                     (rows[0]["id"],))
    conn.execute("UPDATE config_llm SET name=COALESCE(NULLIF(name,''),'默认模型') "
                 "WHERE enterprise_id=? AND user_id IS NULL AND (name IS NULL OR name='')",
                 (settings.ENTERPRISE_ID,))


# ---------------- 通用查询 ----------------
def q(conn: sqlite3.Connection, sql: str, params: Tuple = ()) -> List[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


def fetch_one(conn: sqlite3.Connection, sql: str, params: Tuple = ()) -> Optional[sqlite3.Row]:
    return conn.execute(sql, params).fetchone()


def upsert_config(conn: sqlite3.Connection, table: str, enterprise_id: str,
                  fields: Dict, actor: str) -> Dict:
    """通用配置 upsert（每企业一行；config_retrieval 用）。返回更新后整行（dict）。"""
    row = fetch_one(conn, f"SELECT * FROM {table} WHERE enterprise_id=?", (enterprise_id,))
    if row is None:
        cols = list(fields.keys()) + ["enterprise_id"]
        vals = list(fields.values()) + [enterprise_id]
        conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(vals))})", vals)
    else:
        set_clause = ",".join(f"{c}=?" for c in fields)
        conn.execute(f"UPDATE {table} SET {set_clause} WHERE enterprise_id=?",
                     list(fields.values()) + [enterprise_id])
    conn.execute(f"UPDATE {table} SET updated_at=CURRENT_TIMESTAMP, updated_by=? "
                 f"WHERE enterprise_id=?", (actor, enterprise_id))
    conn.commit()
    return dict(fetch_one(conn, f"SELECT * FROM {table} WHERE enterprise_id=?",
                          (enterprise_id,)))


# ---------------- 客服与转人工配置（每企业一行，单行 upsert）----------------
# 空值语义：库内为空 → 回落默认（热线回落环境变量 settings.SUPPORT_HOTLINE）。
SUPPORT_DEFAULTS: Dict = {
    "support_hotline": "",   # 空 = 回落 settings.SUPPORT_HOTLINE
    "reject_title": "知识库中未找到可靠依据",
    "reject_hint": "该问题超出当前知识库覆盖范围，建议补充相关资料，或换一种问法再试。",
    "show_human": 1,         # 拒答卡是否展示「转人工客服」入口
}


def get_support(ent: str = settings.ENTERPRISE_ID) -> Dict:
    """取企业「客服与转人工」配置。同时给出【后台原始值】与【生效值】——
    表单回显用原始值（避免把兜底值写回库），渲染用生效值。供 config / chat 路由共用。

    返回键：
      support_hotline    后台配置的原始值（可能为空字符串）
      reject_title/hint  生效文案（空则回落 SUPPORT_DEFAULTS）
      show_human         0/1
      effective_hotline  实际展示热线（库值优先，空则回落 settings.SUPPORT_HOTLINE）
      hotline_from_env   热线是否来自环境变量兜底
    """
    conn = get_conn()
    try:
        row = fetch_one(conn, "SELECT * FROM config_support WHERE enterprise_id=?", (ent,))
    finally:
        conn.close()
    raw: Dict = {"support_hotline": "", "reject_title": "", "reject_hint": "", "show_human": 1}
    if row:
        keys = set(row.keys())
        for k in raw:
            if k in keys and row[k] is not None:
                raw[k] = row[k]
    db_hotline = str(raw.get("support_hotline") or "").strip()
    db_title = str(raw.get("reject_title") or "").strip()
    db_hint = str(raw.get("reject_hint") or "").strip()
    return {
        # ---- 原始值：表单回显用（避免把兜底值写回库，破坏"留空=用默认"语义）----
        "support_hotline": db_hotline,
        "reject_title": db_title,
        "reject_hint": db_hint,
        "show_human": 1 if raw.get("show_human") else 0,
        # ---- 生效值：页面渲染用 ----
        "effective_hotline": db_hotline or settings.SUPPORT_HOTLINE,
        "hotline_from_env": not bool(db_hotline),
        "effective_reject_title": db_title or SUPPORT_DEFAULTS["reject_title"],
        "effective_reject_hint": db_hint or SUPPORT_DEFAULTS["reject_hint"],
    }


def audit(conn: sqlite3.Connection, enterprise_id: str, actor: str, table: str,
          record_id: str, action: str, before: str = "", after: str = "",
          ip: str = ""):
    """写操作审计（批次 B：新增 ip；PRD 验收要求「人、时间、动作、对象、IP」）。

    注意：本函数不做企业隔离过滤，调用方必须先用 current_ent(user) 拿到所属企业，
    并确保对方有权限执行该操作（同 store 里按主键改行的方法）。
    """
    conn.execute("INSERT INTO audit_log(enterprise_id,actor,table_name,record_id,action,"
                 "before_val,after_val,ip) VALUES(?,?,?,?,?,?,?,?)",
                 (enterprise_id, actor, table, record_id, action, before, after, ip))
    conn.commit()


# ---------------- LLM 多模型 profile ----------------
LLM_COLS = ("id", "enterprise_id", "user_id", "name", "api_base", "api_key_enc",
            "model_name", "temperature", "is_active", "last_applied_at", "updated_at",
            "updated_by")


def list_llm(ent: str = settings.ENTERPRISE_ID,
             user_id: Optional[int] = None) -> List[sqlite3.Row]:
    """列出企业模型配置；给定 user_id 时只返回该用户的（user_id IS NULL=企业默认需单独取）。"""
    conn = get_conn()
    try:
        if user_id is None:
            return conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                                f"WHERE enterprise_id=? ORDER BY id", (ent,)).fetchall()
        return conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                            f"WHERE enterprise_id=? AND user_id=? ORDER BY id",
                            (ent, user_id)).fetchall()
    finally:
        conn.close()


def active_llm(ent: str = settings.ENTERPRISE_ID) -> Optional[sqlite3.Row]:
    """取企业共享配置池激活模型（user_id IS NULL，客服/管理员维护，全员共用）。"""
    conn = get_conn()
    try:
        row = conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                           f"WHERE enterprise_id=? AND user_id IS NULL AND is_active=1 "
                           f"ORDER BY id LIMIT 1", (ent,)).fetchone()
        return row or conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                                   f"WHERE enterprise_id=? AND user_id IS NULL "
                                   f"ORDER BY id LIMIT 1", (ent,)).fetchone()
    finally:
        conn.close()


def active_llm_for_user(user_id: int, ent: str = settings.ENTERPRISE_ID) -> Optional[sqlite3.Row]:
    """取用户生效的激活模型：优先用户自己的激活项，其次企业默认(user_id IS NULL)。"""
    conn = get_conn()
    try:
        row = conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                           f"WHERE enterprise_id=? AND user_id=? AND is_active=1",
                           (ent, user_id)).fetchone()
        if row:
            return row
        return conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                            f"WHERE enterprise_id=? AND user_id IS NULL AND is_active=1 "
                            f"ORDER BY id LIMIT 1", (ent,)).fetchone()
    finally:
        conn.close()


def active_llm_own(user_id: int, ent: str = settings.ENTERPRISE_ID) -> Optional[sqlite3.Row]:
    """仅取用户【自己作用域】的激活模型（不包含企业默认回退）。非管理员必配自配时用。"""
    conn = get_conn()
    try:
        return conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                            f"WHERE enterprise_id=? AND user_id=? AND is_active=1 "
                            f"ORDER BY id LIMIT 1", (ent, user_id)).fetchone()
    finally:
        conn.close()


def get_llm(profile_id: int, ent: str = settings.ENTERPRISE_ID) -> Optional[sqlite3.Row]:
    conn = get_conn()
    try:
        return conn.execute(f"SELECT {','.join(LLM_COLS)} FROM config_llm "
                            f"WHERE id=? AND enterprise_id=?", (profile_id, ent)).fetchone()
    finally:
        conn.close()


def create_llm(ent: str, name: str, api_base: str, key_enc: str, model_name: str,
               temperature: float, actor: str, user_id: Optional[int] = None) -> int:
    """创建模型配置（user_id=None=企业默认域）。该作用域首个创建自动激活。"""
    conn = get_conn()
    try:
        any_active = conn.execute("SELECT 1 FROM config_llm WHERE enterprise_id=? "
                                  "AND COALESCE(user_id, '')=COALESCE(?, '')",
                                  (ent, user_id)).fetchone()
        cur = conn.execute("INSERT INTO config_llm(enterprise_id,user_id,name,api_base,"
                           "api_key_enc,model_name,temperature,is_active,updated_by) "
                           "VALUES(?,?,?,?,?,?,?,?,?)",
                           (ent, user_id, name or "未命名模型", api_base, key_enc,
                            model_name, temperature, 0 if any_active else 1, actor))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_llm(profile_id: int, ent: str, fields: Dict, actor: str) -> None:
    conn = get_conn()
    try:
        if not fields:
            return
        set_clause = ",".join(f"{c}=?" for c in fields)
        conn.execute(f"UPDATE config_llm SET {set_clause}, updated_at=CURRENT_TIMESTAMP, "
                     f"updated_by=? WHERE id=? AND enterprise_id=?",
                     list(fields.values()) + [actor, profile_id, ent])
        conn.commit()
    finally:
        conn.close()


def set_active_llm(profile_id: int, ent: str = settings.ENTERPRISE_ID,
                   actor: str = "", user_id: Optional[int] = None) -> None:
    """激活模型：仅在同一作用域（user_id 相同；NULL 视作企业默认域）内唯一激活。"""
    conn = get_conn()
    try:
        conn.execute("UPDATE config_llm SET is_active=0 WHERE enterprise_id=? "
                     "AND COALESCE(user_id, '')=COALESCE(?, '')", (ent, user_id))
        conn.execute("UPDATE config_llm SET is_active=1, updated_at=CURRENT_TIMESTAMP, "
                     "updated_by=COALESCE(?,updated_by) WHERE id=? AND enterprise_id=?",
                     (actor or None, profile_id, ent))
        conn.commit()
    finally:
        conn.close()


# ---------------- 敏感词：企业自定义词表 + 命中日志 ----------------
def add_sensitive_word(ent: str, word: str, allow_short: bool, note: str, actor: str) -> int:
    """新增企业自定义敏感词（唯一约束 enterprise_id+word）；返回新行 id。"""
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO sensitive_word(enterprise_id,word,allow_short,note,created_by) "
            "VALUES(?,?,?,?,?)",
            (ent, word, 1 if allow_short else 0, note or "", actor))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_sensitive_words(ent: str) -> List[sqlite3.Row]:
    conn = get_conn()
    try:
        return conn.execute(
            "SELECT id,word,enabled,allow_short,note,created_by,created_at "
            "FROM sensitive_word WHERE enterprise_id=? ORDER BY id DESC", (ent,)).fetchall()
    finally:
        conn.close()


def update_sensitive_word(wid: int, ent: str, fields: Dict) -> bool:
    """更新某个敏感词（仅同企业）。fields 可含 enabled/allow_short/note。返回是否命中。"""
    conn = get_conn()
    try:
        row = conn.execute("SELECT id FROM sensitive_word WHERE id=? AND enterprise_id=?",
                           (wid, ent)).fetchone()
        if not row:
            return False
        set_clause = ",".join(f"{c}=?" for c in fields)
        conn.execute(f"UPDATE sensitive_word SET {set_clause} WHERE id=? AND enterprise_id=?",
                     list(fields.values()) + [wid, ent])
        conn.commit()
        return True
    finally:
        conn.close()


def delete_sensitive_word(wid: int, ent: str) -> bool:
    """删除企业自定义敏感词（仅同企业）。返回是否删除成功。"""
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM sensitive_word WHERE id=? AND enterprise_id=?",
                           (wid, ent))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def log_sensitive_hit(ent: str, direction: str, word: str,
                      session_id: Optional[str], actor: Optional[str]) -> None:
    """记录一次敏感词命中（输入拦截 / 输出脱敏），供运营调优与审计。"""
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO sensitive_hit(enterprise_id,direction,word,session_id,actor) "
            "VALUES(?,?,?,?,?)", (ent, direction, word, session_id, actor))
        conn.commit()
    finally:
        conn.close()


def delete_llm(profile_id: int, ent: str = settings.ENTERPRISE_ID) -> bool:
    """删除模型配置；若删除的是激活项，自动激活同作用域剩余第一条。返回是否删除成功。"""
    conn = get_conn()
    try:
        row = conn.execute("SELECT is_active, user_id FROM config_llm "
                           "WHERE id=? AND enterprise_id=?", (profile_id, ent)).fetchone()
        if row is None:
            return False
        scope_key = "" if row["user_id"] is None else str(row["user_id"])
        conn.execute("DELETE FROM config_llm WHERE id=? AND enterprise_id=?", (profile_id, ent))
        if row["is_active"]:
            rest = conn.execute("SELECT id FROM config_llm WHERE enterprise_id=? "
                                "AND COALESCE(user_id, '')=? ORDER BY id LIMIT 1",
                                (ent, scope_key)).fetchone()
            if rest:
                conn.execute("UPDATE config_llm SET is_active=1 WHERE id=?", (rest["id"],))
        conn.commit()
        return True
    finally:
        conn.close()
