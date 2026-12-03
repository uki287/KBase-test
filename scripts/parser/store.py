"""
store.py —— sqlite 元数据落库（任务 3 步骤 5：写入 sqlite 元数据表）。

表结构对齐《开发技术文档》§3 / §6.2：
    document  上传文档（含 file_hash 去重）
    chunk     知识块（parent_id 父子关系 + 溯源四要素 + vector_id）
    vector_index  chunk <-> FAISS 向量 ID 映射
    chunk_fts  FTS5 虚拟表（中文 jieba 预处理后入库，本阶段用 unicode61 兜底）
"""
from __future__ import annotations

import os
import sqlite3
from typing import List, Optional, Tuple


class SQLiteStore:
    def __init__(self, db_path: str, enterprise_id: str = "ENT_DEFAULT"):
        self.db_path = db_path
        self.enterprise_id = enterprise_id
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._ensure_schema()
        self._ensure_extra_columns()

    def _ensure_schema(self):
        c = self.conn
        c.executescript("""
        CREATE TABLE IF NOT EXISTS document (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            enterprise_id TEXT NOT NULL,
            file_name     TEXT NOT NULL,
            file_type     TEXT,
            file_size     INTEGER,
            file_hash     TEXT NOT NULL,
            storage_path  TEXT,
            status        TEXT DEFAULT 'ready',
            chunk_count   INTEGER DEFAULT 0,
            created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS chunk (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id        INTEGER NOT NULL,
            enterprise_id TEXT NOT NULL,
            parent_id     INTEGER,
            content       TEXT,
            chunk_index   INTEGER,
            doc_name      TEXT,
            section_path  TEXT,
            char_start    INTEGER,
            char_end      INTEGER,
            vector_id     INTEGER,
            status        TEXT DEFAULT 'ready',
            FOREIGN KEY (doc_id) REFERENCES document(id) ON DELETE CASCADE,
            FOREIGN KEY (parent_id) REFERENCES chunk(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS vector_index (
            vector_id   INTEGER PRIMARY KEY,
            chunk_id    INTEGER NOT NULL,
            doc_id      INTEGER NOT NULL,
            enterprise_id TEXT NOT NULL,
            FOREIGN KEY (chunk_id) REFERENCES chunk(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_chunk_doc ON chunk(doc_id);
        CREATE INDEX IF NOT EXISTS idx_chunk_parent ON chunk(parent_id);
        CREATE INDEX IF NOT EXISTS idx_doc_hash ON document(file_hash);
        """)
        # FTS5（如不支持则跳过，仅影响全文检索，不影响分块溯源）
        try:
            c.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
                content, chunk_id UNINDEXED, doc_id UNINDEXED, enterprise_id UNINDEXED,
                tokenize='unicode61'
            );
            """)
        except Exception:
            pass
        c.commit()

    def _ensure_extra_columns(self):
        """幂等扩展列（老库 ALTER 升级；新库建表不含，同样经此补齐）。"""
        for ddl in ("ALTER TABLE document ADD COLUMN created_by TEXT",
                    "ALTER TABLE document ADD COLUMN error_msg TEXT",
                    "ALTER TABLE document ADD COLUMN params TEXT",
                    "ALTER TABLE chunk ADD COLUMN level TEXT DEFAULT 'clause'",
                    "ALTER TABLE chunk ADD COLUMN clause_no TEXT"):
            try:
                self.conn.execute(ddl)
            except Exception:
                pass
        self.conn.commit()

    # ---------- 状态 / 运行时（kb 上传模块用）----------

    def set_doc_status(self, doc_id: int, status: str, error_msg: Optional[str] = None):
        self.conn.execute("UPDATE document SET status=?, error_msg=? WHERE id=?",
                          (status, error_msg, doc_id))
        self.conn.commit()

    def set_doc_created_by(self, doc_id: int, username: str):
        self.conn.execute("UPDATE document SET created_by=? WHERE id=?", (username, doc_id))
        self.conn.commit()

    def get_document(self, doc_id: int) -> Optional[Tuple]:
        return self.conn.execute(
            "SELECT id,file_name,file_type,file_size,file_hash,storage_path,status,chunk_count,"
            "created_at,created_by,error_msg FROM document WHERE id=?", (doc_id,)).fetchone()

    def delete_chunk(self, chunk_id: int):
        """删除单个 chunk（若为父块则连同其子块）：清理 fts/向量行后再删 chunk 行。"""
        row = self.conn.execute("SELECT parent_id FROM chunk WHERE id=?", (chunk_id,)).fetchone()
        if row is None:
            return
        children = ([c[0] for c in self.conn.execute("SELECT id FROM chunk WHERE parent_id=?",
                                                     (chunk_id,)).fetchall()]
                    if row[0] is None else [])
        ids = [chunk_id] + children
        ph = ",".join("?" * len(ids))
        self.conn.execute(f"DELETE FROM vector_index WHERE chunk_id IN ({ph})", ids)
        self.conn.execute(f"DELETE FROM chunk_fts WHERE chunk_id IN ({ph})", ids)
        self.conn.execute(f"DELETE FROM chunk WHERE id IN ({ph})", ids)
        self.conn.commit()

    def update_chunk(self, chunk_id: int, content: str, status: str = "ready"):
        self.conn.execute("UPDATE chunk SET content=?, status=? WHERE id=?",
                          (content, status, chunk_id))
        self.conn.commit()

    def ready_child_rows(self) -> List[Tuple[int, str]]:
        """可检索块：条款级 clause + 章节级 section（父块仅作上下文，不参与检索）。

        只含本企业。**重建共享 faiss.index 请用 all_ready_child_rows()** ——
        用本方法取块再全量写盘，会把别企业向量清空（P1-3 修复的破坏点）。
        """
        return self.conn.execute(
            "SELECT id, content FROM chunk WHERE enterprise_id=? AND status='ready' "
            "AND COALESCE(level,'clause') IN ('clause','section') ORDER BY id",
            (self.enterprise_id,)).fetchall()

    def reset_vector_meta(self):
        """清空【本企业】向量映射（chunk.vector_id + vector_index）。

        已废弃（勿用于全量重建）：共享索引重建后必须整体重写映射，否则别企业
        映射会与新的 vector_id 错位；改用 rewrite_vector_meta()。
        """
        self.conn.execute("DELETE FROM vector_index WHERE enterprise_id=?", (self.enterprise_id,))
        self.conn.execute(
            "UPDATE chunk SET vector_id=NULL WHERE enterprise_id=? AND parent_id IS NOT NULL",
            (self.enterprise_id,))
        self.conn.commit()

    def all_ready_child_rows(self) -> List[Tuple[int, str, str, int]]:
        """跨企业可检索块（id, content, enterprise_id, doc_id）。

        共享 faiss.index 是全库一份，重建必须覆盖所有企业的块；按单企业取块
        等于用局部数据覆盖全量索引（旧 rebuild_index 的破坏点）。
        """
        return self.conn.execute(
            "SELECT id, content, enterprise_id, doc_id FROM chunk WHERE status='ready' "
            "AND COALESCE(level,'clause') IN ('clause','section') ORDER BY id").fetchall()

    def rewrite_vector_meta(self, mapping: List[Tuple[int, int, str, int]]):
        """全量重写向量映射（跨企业）：mapping = [(chunk_id, vector_id, enterprise_id, doc_id)]。

        单事务「清空 → 回填」，中途失败整体回滚，不会留下半截映射。
        """
        c = self.conn
        try:
            c.execute("DELETE FROM vector_index")
            c.execute("UPDATE chunk SET vector_id=NULL WHERE parent_id IS NOT NULL")
            c.executemany("UPDATE chunk SET vector_id=? WHERE id=?",
                          [(v, cid) for cid, v, _, _ in mapping])
            c.executemany(
                "INSERT INTO vector_index(vector_id,chunk_id,doc_id,enterprise_id) VALUES(?,?,?,?)",
                [(v, cid, did, ent) for cid, v, ent, did in mapping])
            c.commit()
        except Exception:
            c.rollback()
            raise

    # ---------- 去重（任务 3 步骤 6）----------

    def find_by_hash(self, file_hash: str) -> Optional[int]:
        row = self.conn.execute(
            "SELECT id FROM document WHERE enterprise_id=? AND file_hash=?",
            (self.enterprise_id, file_hash)).fetchone()
        return row[0] if row else None

    def delete_document(self, doc_id: int):
        """增量更新：删除旧文档及其 chunk / 向量映射 / FTS。"""
        self.conn.execute("DELETE FROM chunk_fts WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM vector_index WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM chunk WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM document WHERE id=?", (doc_id,))
        self.conn.commit()

    def delete_doc_chunks(self, doc_id: int):
        """删除单文档的全部知识块/向量映射/FTS（保留 document 行，用于按新参数重建）。"""
        self.conn.execute("DELETE FROM chunk_fts WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM vector_index WHERE doc_id=?", (doc_id,))
        self.conn.execute("DELETE FROM chunk WHERE doc_id=?", (doc_id,))
        self.conn.commit()

    # ---------- 写入 ----------

    def insert_document(self, file_name, file_type, file_size, file_hash, storage_path) -> int:
        cur = self.conn.execute(
            """INSERT INTO document(enterprise_id,file_name,file_type,file_size,file_hash,storage_path)
               VALUES(?,?,?,?,?,?)""",
            (self.enterprise_id, file_name, file_type, file_size, file_hash, storage_path))
        self.conn.commit()
        return cur.lastrowid

    def insert_chunk(self, doc_id, parent_id, content, chunk_index,
                     section_path, char_start, char_end, is_parent,
                     level: str = "clause", clause_no: str = "") -> int:
        cur = self.conn.execute(
            """INSERT INTO chunk(doc_id,enterprise_id,parent_id,content,chunk_index,
               doc_name,section_path,char_start,char_end,status,level,clause_no)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, self.enterprise_id, parent_id, content, chunk_index,
             None, section_path, char_start, char_end,
             "parent" if is_parent else "ready", level, clause_no))
        cid = cur.lastrowid
        # FTS
        try:
            self.conn.execute("INSERT INTO chunk_fts(content,chunk_id,doc_id,enterprise_id) VALUES(?,?,?,?)",
                              (content, cid, doc_id, self.enterprise_id))
        except Exception:
            pass
        self.conn.commit()
        return cid

    def set_parent(self, chunk_id, parent_id):
        self.conn.execute("UPDATE chunk SET parent_id=? WHERE id=?", (parent_id, chunk_id))
        self.conn.commit()

    def set_doc_name(self, doc_id, doc_name):
        self.conn.execute("UPDATE chunk SET doc_name=? WHERE doc_id=?", (doc_name, doc_id))
        self.conn.commit()

    def set_vectorized(self, chunk_id, vector_id):
        self.conn.execute("UPDATE chunk SET vector_id=? WHERE id=?", (vector_id, chunk_id))
        self.conn.execute("INSERT INTO vector_index(vector_id,chunk_id,doc_id,enterprise_id) VALUES(?,?,?,?)",
                          (vector_id, chunk_id,
                           self.conn.execute("SELECT doc_id FROM chunk WHERE id=?", (chunk_id,)).fetchone()[0],
                           self.enterprise_id))
        self.conn.commit()

    def count_chunks(self, doc_id) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM chunk WHERE doc_id=?", (doc_id,)).fetchone()[0]

    def set_chunk_count(self, doc_id, n):
        self.conn.execute("UPDATE document SET chunk_count=? WHERE id=?", (n, doc_id))
        self.conn.commit()

    # 待向量化子块（向量化阶段用）
    def unvectorized_chunks(self) -> List[Tuple[int, str]]:
        rows = self.conn.execute(
            "SELECT id, content FROM chunk WHERE enterprise_id=? AND status='ready' "
            "AND COALESCE(level,'clause') IN ('clause','section') AND vector_id IS NULL",
            (self.enterprise_id,)).fetchall()
        return [(r[0], r[1]) for r in rows]

    def close(self):
        self.conn.close()
