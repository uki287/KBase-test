# -*- coding: utf-8 -*-
"""P0-1 回归：公开注册不能提权为 admin/cs，也不接受企业名。"""
from __future__ import annotations

import unittest
import uuid

from fastapi.testclient import TestClient

from backend.db import get_conn, init_db
from backend.main import app
from backend.schemas import RegisterIn


class RegisterRoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)

    def _register(self, role):
        """注册一个随机用户名；role=None 表示请求体不带 role。"""
        name = f"p0_1_{uuid.uuid4().hex[:8]}"
        payload = {"username": name, "password": "pw123456", "enterprise_name": "越权企业"}
        if role is not None:
            payload["role"] = role
        r = self.client.post("/api/auth/register", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        return name, r.json()

    def test_role_admin_is_downgraded(self):
        name, body = self._register("admin")
        self.assertEqual(body["data"]["user"]["role"], "customer")
        conn = get_conn()
        try:
            row = conn.execute("SELECT role, enterprise_id FROM user WHERE username=?",
                               (name,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["role"], "customer")
        self.assertEqual(row["enterprise_id"], "ENT_DEFAULT")

    def test_role_cs_is_downgraded(self):
        _, body = self._register("cs")
        self.assertEqual(body["data"]["user"]["role"], "customer")

    def test_no_role_defaults_customer(self):
        _, body = self._register(None)
        self.assertEqual(body["data"]["user"]["role"], "customer")

    def test_schema_rejects_privilege_fields(self):
        fields = RegisterIn.model_fields
        self.assertNotIn("role", fields)
        self.assertNotIn("enterprise_name", fields)


if __name__ == "__main__":
    unittest.main()
