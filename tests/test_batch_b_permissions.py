# -*- coding: utf-8 -*-
"""批次 B 回归：客服(cs)越权收回 + 审计补 IP 与覆盖（登录/用户/敏感词）。

权限口径以 PRD §2.2 角色权限矩阵为准：
  LLM 模型配置 / 知识库配置 / 知识条目查看 / 对话记录查看 = 客服 ✗
  客服仅保留只读统计（/stats/*）与问答（/chat/*）。
"""
from __future__ import annotations

import unittest
import uuid

from fastapi.testclient import TestClient

from backend.config import settings
from backend.core.security import hash_password
from backend.db import get_conn, init_db
from backend.main import app

ENT = settings.ENTERPRISE_ID


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)
        cls.admin = cls._login(settings.DEFAULT_ADMIN_USER, settings.DEFAULT_ADMIN_PASS)
        cls.cs_name = f"b_cs_{uuid.uuid4().hex[:6]}"
        cls.cust_name = f"b_cu_{uuid.uuid4().hex[:6]}"
        cls._seed_user(cls.cs_name, "cs")
        cls._seed_user(cls.cust_name, "customer")
        cls.cs = cls._login(cls.cs_name, "pw123456")
        cls.cust = cls._login(cls.cust_name, "pw123456")

    @staticmethod
    def _seed_user(name: str, role: str):
        conn = get_conn()
        try:
            conn.execute("INSERT OR IGNORE INTO user(enterprise_id,username,password_hash,role) "
                         "VALUES(?,?,?,?)", (ENT, name, hash_password("pw123456"), role))
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def _login(cls, username: str, password: str) -> str:
        r = cls.client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["data"]["token"]

    @staticmethod
    def _h(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}


class CsPermissionTest(_Base):
    """客服不该拿到的能力，接口层必须 403。"""

    def test_cs_cannot_write_llm_config(self):
        r = self.client.post("/api/config/llm", headers=self._h(self.cs),
                             json={"name": "越权模型", "api_base": "http://evil.local/v1",
                                   "api_key": "sk-test", "model_name": "gpt-3.5-turbo",
                                   "temperature": 0.3})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], 1002)

    def test_cs_cannot_read_llm_config_list(self):
        r = self.client.get("/api/config/llm", headers=self._h(self.cs))
        self.assertEqual(r.status_code, 403, r.text)

    def test_cs_cannot_activate_model(self):
        r = self.client.post("/api/config/llm/1/activate", headers=self._h(self.cs))
        self.assertEqual(r.status_code, 403, r.text)

    def test_cs_cannot_list_documents(self):
        r = self.client.get("/api/kb", headers=self._h(self.cs))
        self.assertEqual(r.status_code, 403, r.text)

    def test_cs_cannot_read_document_detail_or_chunks(self):
        for path in ("/api/kb/1", "/api/kb/1/chunks"):
            r = self.client.get(path, headers=self._h(self.cs))
            self.assertEqual(r.status_code, 403, f"{path} -> {r.status_code}")

    def test_cs_cannot_read_qa_logs(self):
        for path in ("/api/logs/qa", "/api/logs/qa/export"):
            r = self.client.get(path, headers=self._h(self.cs))
            self.assertEqual(r.status_code, 403, f"{path} -> {r.status_code}")

    def test_cs_cannot_read_audit_log(self):
        r = self.client.get("/api/logs/audit", headers=self._h(self.cs))
        self.assertEqual(r.status_code, 403, r.text)

    def test_cs_can_still_read_stats(self):
        """客服「仅看统计」：只读统计必须保留。"""
        for path in ("/api/stats/overview", "/api/stats/ops"):
            r = self.client.get(path, headers=self._h(self.cs))
            self.assertEqual(r.status_code, 200, f"{path} -> {r.status_code}")

    def test_customer_cannot_call_rewrite_but_cs_can(self):
        r = self.client.post("/api/chat/rewrite", headers=self._h(self.cust),
                             json={"text": "保修期为一年。"})
        self.assertEqual(r.status_code, 403, r.text)
        r = self.client.post("/api/chat/rewrite", headers=self._h(self.cs),
                             json={"text": "保修期为一年。"})
        # 未配置模型时业务失败（3003/3005），但不应是权限拒绝
        self.assertNotEqual(r.status_code, 403, r.text)

    def test_customer_keeps_chat_and_support_config(self):
        r = self.client.get("/api/config/support", headers=self._h(self.cust))
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.get("/api/chat/sessions", headers=self._h(self.cust))
        self.assertEqual(r.status_code, 200, r.text)


class AuditCoverageTest(_Base):
    """审计覆盖：登录/登出/用户管理/敏感词，且记录 IP。"""

    @staticmethod
    def _rows(table: str, action: str, record_id: str = "", actor: str = ""):
        conn = get_conn()
        try:
            sql = ("SELECT actor, action, table_name, record_id, ip FROM audit_log "
                   "WHERE enterprise_id=? AND table_name=? AND action=?")
            params = [ENT, table, action]
            if record_id:
                sql += " AND record_id=?"
                params.append(record_id)
            if actor:
                sql += " AND actor=?"
                params.append(actor)
            return conn.execute(sql + " ORDER BY id DESC", params).fetchall()
        finally:
            conn.close()

    def test_login_success_writes_audit_with_ip(self):
        name = f"b_login_{uuid.uuid4().hex[:6]}"
        self._seed_user(name, "customer")
        r = self.client.post("/api/auth/login", json={"username": name, "password": "pw123456"},
                             headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"})
        self.assertEqual(r.status_code, 200)
        rows = self._rows("user", "login", actor=name)
        self.assertTrue(rows, "登录成功未写审计")
        self.assertEqual(rows[0]["ip"], "203.0.113.9")     # 取 XFF 首个地址

    def test_login_failure_writes_audit(self):
        name = f"b_bad_{uuid.uuid4().hex[:6]}"
        self._seed_user(name, "customer")
        r = self.client.post("/api/auth/login", json={"username": name, "password": "wrong-pass"})
        self.assertEqual(r.status_code, 401)
        rows = self._rows("user", "login_failed", actor=name)
        self.assertTrue(rows, "登录失败未写审计")

    def test_logout_writes_audit(self):
        name = f"b_out_{uuid.uuid4().hex[:6]}"
        self._seed_user(name, "customer")
        tok = self._login(name, "pw123456")
        r = self.client.post("/api/auth/logout", headers=self._h(tok))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self._rows("user", "logout", actor=name))

    def test_user_create_update_delete_audited(self):
        name = f"b_um_{uuid.uuid4().hex[:6]}"
        r = self.client.post("/api/users", headers=self._h(self.admin),
                             json={"username": name, "password": "pw123456", "role": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        uid = str(r.json()["data"]["id"])
        create_rows = self._rows("user", "create", record_id=uid)
        self.assertTrue(create_rows, "建用户未写审计")
        self.assertEqual(create_rows[0]["actor"], settings.DEFAULT_ADMIN_USER)

        r = self.client.put(f"/api/users/{uid}", headers=self._h(self.admin),
                            json={"role": "cs"})
        self.assertEqual(r.status_code, 200, r.text)
        upd = self._rows("user", "update", record_id=uid)
        self.assertTrue(upd, "改角色未写审计")

        r = self.client.delete(f"/api/users/{uid}", headers=self._h(self.admin))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self._rows("user", "delete", record_id=uid), "删用户未写审计")

    def test_sensitive_word_crud_audited(self):
        word = f"审计词{uuid.uuid4().hex[:5]}"
        r = self.client.post("/api/config/sensitive", headers=self._h(self.admin),
                             json={"word": word, "allow_short": False, "note": "测试"})
        self.assertEqual(r.status_code, 200, r.text)
        wid = str(r.json()["data"]["id"])
        self.assertTrue(self._rows("sensitive_word", "create", record_id=wid))

        r = self.client.put(f"/api/config/sensitive/{wid}", headers=self._h(self.admin),
                            json={"enabled": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self._rows("sensitive_word", "update", record_id=wid))

        r = self.client.delete(f"/api/config/sensitive/{wid}", headers=self._h(self.admin))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self._rows("sensitive_word", "delete", record_id=wid))

    def test_audit_api_returns_ip_field(self):
        r = self.client.get("/api/logs/audit?size=5", headers=self._h(self.admin))
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["data"]["items"]
        self.assertTrue(items, "审计列表为空")
        self.assertIn("ip", items[0])

    def test_audit_options_include_new_objects(self):
        # 先制造一条登录失败记录，避免依赖用例执行顺序
        self.client.post("/api/auth/login",
                         json={"username": self.cs_name, "password": "definitely-wrong"})
        r = self.client.get("/api/logs/audit/options", headers=self._h(self.admin))
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()["data"]
        self.assertIn("user", d["tables"])
        self.assertIn("login", d["actions"])
        self.assertIn("login_failed", d["actions"])


class AuditMigrationTest(unittest.TestCase):
    """老库升级：audit_log 缺 ip 列时必须由 _ensure_extra_columns 自动补上。"""

    def test_ip_column_added(self):
        init_db()
        conn = get_conn()
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(audit_log)").fetchall()]
        finally:
            conn.close()
        self.assertIn("ip", cols)


if __name__ == "__main__":
    unittest.main()
