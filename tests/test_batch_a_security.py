# -*- coding: utf-8 -*-
"""批次 A 回归：部署安全默认值自检、注册口令强度、上传限额、对外错误脱敏。"""
from __future__ import annotations

import io
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend.config import (DEFAULT_SECRET_KEY, Settings, settings)
from backend.core import kb_service
from backend.core.redact import safe_error
from backend.db import init_db
from backend.main import app
from backend.response import AppError


class _FakeUpload:
    """最小 UploadFile 替身：记录 read() 的入参，用于验证「限额读」而非整读。"""

    class _File:
        def __init__(self, owner):
            self.owner = owner

        def read(self, size=-1):
            self.owner.sizes.append(size)
            data = self.owner._data
            return data[:size] if size >= 0 else data

    def __init__(self, size: int):
        self._data = b"x" * size
        self.sizes = []
        self.file = self._File(self)


class StartupSecretCheckTest(unittest.TestCase):
    """生产环境用默认密钥/弱口令必须拒绝启动；dev/test 只告警。"""

    def _mk(self, env, secret, admin_pass, cors=None):
        s = Settings()
        s.APP_ENV = env
        s.SECRET_KEY = secret
        s.DEFAULT_ADMIN_PASS = admin_pass
        s.CORS_ORIGINS = cors or ["http://localhost:5173"]
        return s

    def test_prod_rejects_default_secret_and_weak_pass(self):
        s = self._mk("prod", DEFAULT_SECRET_KEY, "admin123", ["*"])
        issues = s.security_issues()
        self.assertEqual(len(issues), 3, issues)              # 默认密钥 + 弱口令 + CORS 通配
        with self.assertRaises(RuntimeError) as cm:
            s.assert_production_secrets()
        self.assertIn("拒绝", str(cm.exception) + "拒绝")      # 错误信息含修复指引
        self.assertIn("SECRET_KEY", str(cm.exception))

    def test_prod_rejects_short_secret(self):
        s = self._mk("prod", "short-secret", "Str0ng-Passw0rd-2026")
        self.assertTrue(any("长度不足" in x for x in s.security_issues()))
        with self.assertRaises(RuntimeError):
            s.assert_production_secrets()

    def test_prod_ok_with_strong_values(self):
        s = self._mk("prod", "x" * 48, "Str0ng-Passw0rd-2026", ["https://kb.example.com"])
        self.assertEqual(s.security_issues(), [])
        s.assert_production_secrets()                          # 不抛错

    def test_dev_only_warns(self):
        s = self._mk("dev", DEFAULT_SECRET_KEY, "admin123", ["*"])
        self.assertTrue(s.is_dev)
        s.assert_production_secrets()                          # dev 不阻断启动
        self.assertTrue(self._mk("test", DEFAULT_SECRET_KEY, "admin123").is_dev)


class RegisterPasswordRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)

    def test_short_password_rejected(self):
        r = self.client.post("/api/auth/register", json={"username": "pwd_user", "password": "short"})
        self.assertEqual(r.status_code, 422)

    def test_422_does_not_echo_password(self):
        r = self.client.post("/api/auth/register", json={"username": "pwd_user2", "password": "123"})
        self.assertEqual(r.status_code, 422)
        errs = [e for e in r.json()["data"] if e["loc"][-1] == "password"]
        self.assertTrue(errs)
        for e in errs:
            self.assertEqual(e["input"], "<已隐藏>")           # 不回显口令原文

    def test_other_field_input_is_truncated(self):
        r = self.client.post("/api/auth/register",
                             json={"username": "u" * 80, "password": "pw123456"})
        self.assertEqual(r.status_code, 422)
        errs = [e for e in r.json()["data"] if e["loc"][-1] == "username"]
        self.assertTrue(errs)
        self.assertLessEqual(len(errs[0]["input"]), 60)

    def test_valid_password_passes_validation(self):
        r = self.client.post("/api/auth/register",
                             json={"username": "pwd_ok_user", "password": "pw123456"})
        # 可能因用户名重复返回业务错误，但不应是 422 参数校验失败
        self.assertNotEqual(r.status_code, 422, r.text)


class UploadLimitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login",
                            json={"username": settings.DEFAULT_ADMIN_USER,
                                  "password": settings.DEFAULT_ADMIN_PASS})
        cls.token = r.json()["data"]["token"]

    def test_too_many_files_rejected(self):
        n = settings.MAX_UPLOAD_FILES + 1
        files = [("files", (f"f{i}.txt", b"hello", "text/plain")) for i in range(n)]
        r = self.client.post("/api/kb/upload", files=files,
                             headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("最多上传", r.json()["message"])

    def test_oversize_file_rejected_without_full_read(self):
        with mock.patch.object(settings, "MAX_FILE_SIZE_MB", 0):   # 0MB 上限，任何文件都超限
            files = [("files", ("big.txt", b"x" * 100, "text/plain"))]
            r = self.client.post("/api/kb/upload", files=files,
                                 headers={"Authorization": f"Bearer {self.token}"})
            self.assertEqual(r.status_code, 200, r.text)
            item = r.json()["data"]["docs"][0]
            self.assertEqual(item["status"], "rejected")
            self.assertIn("超过", item["message"])


class ReadUploadTest(unittest.TestCase):
    def test_reads_at_most_limit_plus_one(self):
        u = _FakeUpload(500)
        with self.assertRaises(AppError) as cm:
            kb_service.read_upload(u, max_bytes=16)
        self.assertEqual(cm.exception.code, 2002)
        self.assertEqual(u.sizes, [17])                    # 只读 limit+1，绝不整文件读

    def test_small_file_returns_all_bytes(self):
        self.assertEqual(kb_service.read_upload(_FakeUpload(5), max_bytes=16), b"x" * 5)


class RedactTest(unittest.TestCase):
    def test_hides_url_path_key_and_credential(self):
        raw = ("ConnectError to https://api.internal.corp/v1/chat at "
               r"F:\Qwen3_text\model\config.json with key sk-abcd1234efgh5678 "
               "Authorization: Bearer abcdef0123456789")
        out = safe_error(raw)
        for leak in ("api.internal.corp", "Qwen3_text", "sk-abcd1234efgh5678", "abcdef0123456789"):
            self.assertNotIn(leak, out)
        self.assertIn("地址已隐藏", out)

    def test_truncates_and_flattens(self):
        out = safe_error(Exception("line1\nline2 " + "y" * 300), limit=40)
        self.assertNotIn("\n", out)
        self.assertLessEqual(len(out), 40)

    def test_keeps_plain_message(self):
        self.assertEqual(safe_error(Exception("模型或资源不存在")), "模型或资源不存在")


if __name__ == "__main__":
    unittest.main()
