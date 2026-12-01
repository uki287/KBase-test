# -*- coding: utf-8 -*-
"""P0-2 回归：跨企业读取/修改一律按不存在处理，feedback 越权静默丢弃。"""
from __future__ import annotations

import unittest
import uuid

from fastapi.testclient import TestClient

from backend.config import settings
from backend.core.security import hash_password
from backend.db import get_conn, init_db
from backend.main import app
from scripts.parser.store import SQLiteStore

ENT_B = "ENT_TEST_B"


class TenantIsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)
        cls.chunk_b = cls._seed_enterprise_b()
        cls.token = cls._login()

    @staticmethod
    def _scalar(sql, params=()):
        conn = get_conn()
        try:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    @classmethod
    def _seed_enterprise_b(cls):
        """建第二家企业及其会话/消息/任务/模型配置，返回 B 企业的知识块 id。"""
        conn = get_conn()
        try:
            conn.execute("INSERT OR IGNORE INTO enterprise(enterprise_id,name) VALUES(?,?)",
                         (ENT_B, "测试企业B"))
            conn.execute(
                "INSERT OR IGNORE INTO user(enterprise_id,username,password_hash,role) "
                "VALUES(?,?,?,?)", (ENT_B, "b_admin", hash_password("pw123456"), "admin"))
            conn.execute("INSERT OR IGNORE INTO config_retrieval(enterprise_id) VALUES(?)",
                         (ENT_B,))
            conn.execute("INSERT OR IGNORE INTO config_support(enterprise_id) VALUES(?)",
                         (ENT_B,))
            conn.execute(
                "INSERT INTO config_llm(enterprise_id,name,model_name,temperature,is_active) "
                "VALUES(?,?,?,?,1)", (ENT_B, "B模型", "gpt-3.5-turbo", 0.3))
            uid = conn.execute("SELECT id FROM user WHERE username='b_admin'").fetchone()[0]
            conn.execute(
                "INSERT INTO session(session_id,enterprise_id,user_id,title) VALUES(?,?,?,?)",
                ("s-b1", ENT_B, uid, "B会话"))
            conn.execute(
                "INSERT INTO message(message_id,session_id,role,content,is_ai) VALUES(?,?,?,?,?)",
                ("m-b1", "s-b1", "assistant", "B企业回答", 1))
            conn.execute(
                "INSERT INTO task_status(task_id,enterprise_id,doc_id,stage,status) "
                "VALUES(?,?,?,?,?)", ("t-b1", ENT_B, 1, "done", "success"))
            conn.commit()
        finally:
            conn.close()

        store = SQLiteStore(settings.KB_DB_PATH, ENT_B)
        try:
            cur = store.conn.execute(
                "INSERT INTO document(enterprise_id,file_name,file_hash,storage_path,status) "
                "VALUES(?,?,?,?,?)", (ENT_B, "b.docx", "hash-b", "/tmp/b.docx", "ready"))
            doc_id = cur.lastrowid
            cur = store.conn.execute(
                "INSERT INTO chunk(doc_id,enterprise_id,content,doc_name,section_path,level) "
                "VALUES(?,?,?,?,?,?)",
                (doc_id, ENT_B, "B企业机密原文", "b.docx", "第一章", "clause"))
            chunk_id = cur.lastrowid
            store.conn.execute("UPDATE document SET params=? WHERE id=?",
                               ('{"prompt": "B企业专属提示词"}', doc_id))
            store.conn.commit()
            return chunk_id
        finally:
            store.close()

    @classmethod
    def _login(cls):
        r = cls.client.post("/api/auth/login", json={
            "username": settings.DEFAULT_ADMIN_USER,
            "password": settings.DEFAULT_ADMIN_PASS})
        assert r.status_code == 200, r.text
        return r.json()["data"]["token"]

    @property
    def auth(self):
        return {"Authorization": f"Bearer {self.token}"}

    def test_citation_cross_tenant_404(self):
        r = self.client.get(f"/api/chat/citations/{self.chunk_b}", headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], 1006)

    def test_task_cross_tenant_404(self):
        r = self.client.get("/api/tasks/t-b1", headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)

    def test_task_list_excludes_other_tenant(self):
        r = self.client.get("/api/tasks", headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("t-b1", [x["task_id"] for x in r.json()["data"]])

    def test_feedback_cross_tenant_is_silently_ignored(self):
        before = self._scalar("SELECT COUNT(*) FROM feedback")
        r = self.client.post("/api/chat/feedback",
                             json={"message_id": "m-b1", "rating": 1}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM feedback"), before)

    def test_user_update_cross_tenant_404(self):
        uid = self._scalar("SELECT id FROM user WHERE username='b_admin'")
        r = self.client.put(f"/api/users/{uid}", json={"role": "customer"}, headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)

    def test_user_list_excludes_other_tenant(self):
        r = self.client.get("/api/users", params={"keyword": "b_admin"}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["total"], 0)

    def test_llm_profile_cross_tenant_404(self):
        cid = self._scalar("SELECT id FROM config_llm WHERE enterprise_id=? AND user_id IS NULL",
                           (ENT_B,))
        r = self.client.put(f"/api/config/llm/{cid}", json={"name": "x"}, headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)
        r = self.client.delete(f"/api/config/llm/{cid}", headers=self.auth)
        self.assertEqual(r.status_code, 404, r.text)

    def test_doc_params_map_excludes_other_tenant(self):
        from backend.api.v1.debug import _doc_params_map
        self.assertNotIn("b.docx", _doc_params_map(settings.ENTERPRISE_ID))
        self.assertIn("b.docx", _doc_params_map(ENT_B))

    def test_doc_prompts_excludes_other_tenant(self):
        from backend.core.rag_service import doc_prompts
        self.assertEqual(doc_prompts(["b.docx"], enterprise_id=settings.ENTERPRISE_ID), "")
        self.assertIn("B企业专属提示词", doc_prompts(["b.docx"], enterprise_id=ENT_B))

    def test_created_user_belongs_to_current_tenant(self):
        name = f"p0_2_{uuid.uuid4().hex[:8]}"
        r = self.client.post("/api/users", json={
            "username": name, "password": "pw123456", "role": "customer"}, headers=self.auth)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._scalar("SELECT enterprise_id FROM user WHERE username=?", (name,)),
                         settings.ENTERPRISE_ID)

    def test_created_llm_belongs_to_current_tenant(self):
        r = self.client.post("/api/auth/login", json={
            "username": "b_admin", "password": "pw123456"})
        self.assertEqual(r.status_code, 200, r.text)
        token_b = r.json()["data"]["token"]
        r = self.client.post("/api/config/llm", json={"name": "B新模型"}, headers={
            "Authorization": f"Bearer {token_b}"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._scalar(
            "SELECT enterprise_id FROM config_llm WHERE name='B新模型'"), ENT_B)


if __name__ == "__main__":
    unittest.main()
