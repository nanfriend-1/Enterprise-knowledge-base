"""测试前置：使用临时数据库与离线 Mock 模型，避免污染演示数据。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP_DIR = Path(tempfile.mkdtemp())
os.environ["DB_PATH"] = str(TMP_DIR / "test_hr_kb.sqlite3")
os.environ["UPLOAD_DIR"] = str(TMP_DIR / "uploads")
os.environ["LLM_PROVIDER"] = "mock"
os.environ["EMBEDDING_ENABLED"] = "off"
