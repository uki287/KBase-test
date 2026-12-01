# -*- coding: utf-8 -*-
"""测试包：在导入 backend 前注入临时数据目录，避免污染真实 data/。

运行方式（无需安装 pytest）：
    python -m unittest discover -s tests -v
装了 pytest 后也可直接：
    pytest -q
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="kbase_test_"))
os.environ["SQLITE_PATH"] = str(_TMP / "app.db")
os.environ["KB_DB_PATH"] = str(_TMP / "kb_store.db")
os.environ["FAISS_PATH"] = str(_TMP / "faiss.index")
os.environ["APP_ENV"] = "test"
