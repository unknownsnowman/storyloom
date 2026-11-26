"""配置层测试：覆盖验收 V-06。"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from wenmo.core.config import AppEnv, Settings, settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GOOD_KEY = base64.b64encode(b"k" * 32).decode()
GOOD_URL = "postgresql+psycopg://u:p@localhost:5433/db"


def test_settings_loaded() -> None:
    assert settings.app_env is AppEnv.test
    assert settings.database_url.startswith("postgresql")


def test_rejects_non_postgres_url() -> None:
    with pytest.raises(ValidationError, match="postgresql"):
        Settings(_env_file=None, database_url="mysql://x", secret_encryption_key=GOOD_KEY)


def test_rejects_non_base64_key() -> None:
    with pytest.raises(ValidationError, match="base64"):
        Settings(_env_file=None, database_url=GOOD_URL, secret_encryption_key="not-a-base64!!!")


def test_rejects_wrong_key_length() -> None:
    short_key = base64.b64encode(b"short").decode()
    with pytest.raises(ValidationError, match="32 字节"):
        Settings(_env_file=None, database_url=GOOD_URL, secret_encryption_key=short_key)


def test_missing_secret_key_fails_at_startup() -> None:
    """V-06：缺少 SECRET_ENCRYPTION_KEY 时进程启动直接失败。

    子进程的 cwd 指向仓库内的一个空目录（而不是系统临时目录），
    这样既不会读到项目根目录下真实的 .env，也不依赖系统 TMP 的写权限。
    """
    scratch = PROJECT_ROOT / "tests" / "_scratch" / "no_env"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        env = {key: value for key, value in os.environ.items() if key.upper() != "SECRET_ENCRYPTION_KEY"}
        env["DATABASE_URL"] = GOOD_URL
        env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
        # 与 run_alembic 同理：显式统一父子进程的编码，避免 locale(GBK) 解码 UTF-8 输出
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", "import wenmo.api.app"],
            cwd=scratch,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    finally:
        scratch.rmdir()

    assert result.returncode != 0, "缺少 SECRET_ENCRYPTION_KEY 时不应启动成功"
    combined = result.stdout + result.stderr
    assert "secret_encryption_key" in combined.lower()
