# -*- coding: utf-8 -*-
"""P1-1/P1-2 回归：阈值唯一真源、配置不回退、enable_hybrid 生效。"""
from __future__ import annotations

import inspect
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.config import settings
from backend.core import rag_service
from backend.core.constants import (DEFAULT_REJECT_RERANK_THRESHOLD,
                                    DEFAULT_SIMILARITY_THRESHOLD,
                                    FALLBACK_VEC_THRESHOLD)
from backend.db import get_conn, init_db
from backend.main import app
from backend.schemas import RetrievalConfigIn


class ConfigDefaultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={
            "username": settings.DEFAULT_ADMIN_USER,
            "password": settings.DEFAULT_ADMIN_PASS})
        assert r.status_code == 200, r.text
        cls.token = r.json()["data"]["token"]

    @property
    def auth(self):
        return {"Authorization": f"Bearer {self.token}"}

    def test_constants_are_single_source(self):
        self.assertEqual(DEFAULT_SIMILARITY_THRESHOLD, 0.475)
        self.assertEqual(DEFAULT_REJECT_RERANK_THRESHOLD, 0.505)
        self.assertEqual(FALLBACK_VEC_THRESHOLD, 0.35)

    def test_schema_defaults_use_constants(self):
        cfg = RetrievalConfigIn()
        self.assertEqual(cfg.similarity_threshold, DEFAULT_SIMILARITY_THRESHOLD)
        self.assertEqual(cfg.reject_rerank_threshold, DEFAULT_REJECT_RERANK_THRESHOLD)

    def test_retriever_should_reject_default_matches_constant(self):
        from scripts.rag.retriever import HybridRetriever
        default = inspect.signature(HybridRetriever.should_reject).parameters["threshold"].default
        self.assertEqual(default, DEFAULT_SIMILARITY_THRESHOLD)

    def test_partial_put_does_not_fall_back_to_old_defaults(self):
        # 只传 top_k，其余字段应由常量补齐为 0.475 / 0.505，而不是旧的 0.35 / 0.515
        r = self.client.put("/api/config/retrieval", json={"top_k": 6}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual(data["similarity_threshold"], DEFAULT_SIMILARITY_THRESHOLD)
        self.assertEqual(data["reject_rerank_threshold"], DEFAULT_REJECT_RERANK_THRESHOLD)
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT similarity_threshold,reject_rerank_threshold FROM config_retrieval "
                "WHERE enterprise_id=?", (settings.ENTERPRISE_ID,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["similarity_threshold"], DEFAULT_SIMILARITY_THRESHOLD)
        self.assertEqual(row["reject_rerank_threshold"], DEFAULT_REJECT_RERANK_THRESHOLD)

    def test_put_persists_new_field(self):
        r = self.client.put("/api/config/retrieval", json={
            "top_k": 5, "reject_rerank_threshold": 0.52, "enable_hybrid": False},
            headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual(data["reject_rerank_threshold"], 0.52)
        self.assertFalse(data["enable_hybrid"])
        got = self.client.get("/api/config/retrieval", headers=self.auth).json()["data"]
        self.assertEqual(got["reject_rerank_threshold"], 0.52)
        self.assertFalse(got["enable_hybrid"])

    def test_retrieve_forwards_enable_hybrid(self):
        captured = {}

        class FakeRetriever:
            chunks = [1]

            def retrieve(self, *args, **kwargs):
                captured.update(kwargs)
                return {"hits": [], "top1_vec": 0.9, "lex_top1": 0.0,
                        "rerank_top": 0.9, "elapsed": 0.0}

            def should_reject(self, *args, **kwargs):
                return False

        cfg = {"similarity_threshold": DEFAULT_SIMILARITY_THRESHOLD,
               "reject_rerank_threshold": DEFAULT_REJECT_RERANK_THRESHOLD,
               "enable_hybrid": 0, "enable_rerank": True, "rerank_top_k": 20}
        with mock.patch.object(rag_service, "get_retriever", return_value=FakeRetriever()), \
                mock.patch.object(rag_service, "_cfg", return_value=cfg):
            rag_service.retrieve("测试", 5, settings.ENTERPRISE_ID)
        self.assertIs(captured["enable_hybrid"], False)
        self.assertEqual(captured["reject_threshold"], DEFAULT_SIMILARITY_THRESHOLD)
        self.assertEqual(captured["reject_rerank_threshold"], DEFAULT_REJECT_RERANK_THRESHOLD)


if __name__ == "__main__":
    unittest.main()
