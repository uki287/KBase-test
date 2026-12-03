# -*- coding: utf-8 -*-
"""P1-3 回归：共享索引跨企业重建、写盘原子替换、空库保留空索引、索引指纹变化触发重建。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import numpy as np

from backend.core import rag_service
from scripts.parser import pipeline
from scripts.parser.store import SQLiteStore


class _FakeModel:
    """假编码器：按文本长度造可复现向量，避免在单测里加载 BGE 权重。"""

    def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
        vecs = []
        for t in texts:
            v = np.zeros(8, dtype="float32")
            v[len(t) % 8] = 1.0
            if normalize_embeddings:
                v = v / (np.linalg.norm(v) or 1.0)
            vecs.append(v)
        return np.vstack(vecs)


def _seed(db_path: str, ent: str, n: int = 3) -> None:
    """建 1 篇文档 + n 个可检索子块。"""
    store = SQLiteStore(db_path, ent)
    try:
        doc_id = store.insert_document(f"{ent}.txt", "txt", 10, f"hash-{ent}", f"/tmp/{ent}.txt")
        for i in range(n):
            store.insert_chunk(doc_id, None, f"{ent} 第{i}段内容" * (i + 1), i, "s", 0, 10, False)
    finally:
        store.close()


def _tmp_files(folder: str):
    return [f for f in os.listdir(folder) if ".tmp" in f]


class IndexRebuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "kb.db")
        self.index = os.path.join(self.tmp.name, "faiss.index")
        _seed(self.db, "ENT_A", 3)
        _seed(self.db, "ENT_B", 2)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rebuild_covers_all_enterprises(self):
        """旧实现只取单企业块并只重置该企业映射 → 另一企业向量被清空。"""
        import faiss
        store = SQLiteStore(self.db, "ENT_A")
        try:
            res = pipeline.rebuild_index(store, _FakeModel(), self.index)
            self.assertEqual(res["encoded"], 5)
            self.assertEqual(faiss.read_index(self.index).ntotal, 5)
            rows = store.conn.execute(
                "SELECT enterprise_id, COUNT(*) FROM vector_index GROUP BY enterprise_id").fetchall()
            self.assertEqual(dict(rows), {"ENT_A": 3, "ENT_B": 2})
        finally:
            store.close()

    def test_rebuild_leaves_no_temp_file(self):
        store = SQLiteStore(self.db, "ENT_A")
        try:
            pipeline.rebuild_index(store, _FakeModel(), self.index)
            pipeline.rebuild_index(store, _FakeModel(), self.index)
            self.assertEqual(_tmp_files(self.tmp.name), [])
        finally:
            store.close()

    def test_vectorize_appends_and_leaves_no_temp_file(self):
        import faiss
        store = SQLiteStore(self.db, "ENT_A")
        try:
            res = pipeline.vectorize(store, _FakeModel(), self.index)
            self.assertEqual(res["encoded"], 3)
            self.assertEqual(faiss.read_index(self.index).ntotal, 3)
            self.assertEqual(_tmp_files(self.tmp.name), [])
        finally:
            store.close()

    def test_rebuild_with_no_chunks_keeps_empty_index(self):
        """清空后不再删索引文件：检索侧读得到 ntotal=0 的索引，走正常拒答。"""
        import faiss
        store = SQLiteStore(self.db, "ENT_A")
        try:
            pipeline.rebuild_index(store, _FakeModel(), self.index)
            store.conn.execute("DELETE FROM vector_index")
            store.conn.execute("DELETE FROM chunk")
            store.conn.commit()
            res = pipeline.rebuild_index(store, _FakeModel(), self.index)
            self.assertTrue(res["index_emptied"])
            self.assertTrue(os.path.exists(self.index))
            self.assertEqual(faiss.read_index(self.index).ntotal, 0)
            self.assertEqual(
                store.conn.execute("SELECT COUNT(*) FROM vector_index").fetchone()[0], 0)
            self.assertEqual(
                store.conn.execute(
                    "SELECT COUNT(*) FROM chunk WHERE vector_id IS NOT NULL").fetchone()[0], 0)
        finally:
            store.close()


class RetrieverGenerationTest(unittest.TestCase):
    """索引文件被替换（如脚本重建）后，单例必须重建，不能继续用旧实例。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "kb.db")
        self.index = os.path.join(self.tmp.name, "faiss.index")
        # get_retriever 的空库探针按 parent_id IS NOT NULL 计数 → 需一个父块 + 子块
        store = SQLiteStore(self.db, "ENT_DEFAULT")
        try:
            doc_id = store.insert_document("d.txt", "txt", 10, "hash-d", "/tmp/d.txt")
            pid = store.insert_chunk(doc_id, None, "父块内容", 0, "s", 0, 10, True)
            store.insert_chunk(doc_id, pid, "子块内容", 1, "s", 0, 10, False)
        finally:
            store.close()
        import faiss
        idx = faiss.IndexFlatIP(8)
        idx.add(np.ones((1, 8), dtype="float32"))
        faiss.write_index(idx, self.index)

    def tearDown(self):
        rag_service.invalidate()
        self.tmp.cleanup()

    def test_index_replacement_triggers_rebuild(self):
        built = []

        class _Dummy:
            model = None

        def _factory(*args, **kwargs):
            built.append(args)
            return _Dummy()

        with mock.patch.object(rag_service, "get_conn", return_value=None), \
             mock.patch.object(rag_service, "fetch_one", return_value=None), \
             mock.patch.object(rag_service.settings, "KB_DB_PATH", self.db), \
             mock.patch.object(rag_service.settings, "FAISS_PATH", self.index), \
             mock.patch.object(rag_service.settings, "BGE_MODEL_PATH", "stub"), \
             mock.patch("scripts.rag.retriever.HybridRetriever", side_effect=_factory):
            rag_service.invalidate()
            r1 = rag_service.get_retriever()
            self.assertEqual(len(built), 1)
            self.assertIs(rag_service.get_retriever(), r1)     # 指纹未变 → 复用
            self.assertEqual(len(built), 1)

            st = os.stat(self.index)                            # 模拟外部重建
            os.utime(self.index, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
            r2 = rag_service.get_retriever()
            self.assertEqual(len(built), 2)
            self.assertIsNot(r2, r1)


if __name__ == "__main__":
    unittest.main()
