"""应用配置。

设计要点（对应验收 V-06）：模块导入时即实例化 `settings`，
因此缺少 `SECRET_ENCRYPTION_KEY` 或在格式非法时，**进程启动阶段就会失败**，
不会拖到第一次写凭据才暴露。
"""

from __future__ import annotations

import base64
import binascii
from enum import StrEnum

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnv(StrEnum):
    development = "development"
    test = "test"
    production = "production"


class Settings(BaseSettings):
    """从环境变量 / .env 读取的运行时配置。

    `.env` 按**当前工作目录**找（pydantic 的常规约定）——所以要在项目根启动：

        cd /d D:\文墨\wenmo
        set PYTHONPATH=src
        .venv\Scripts\python.exe -m wenmo.api

    或者直接用 `start-api.cmd` / `start-desktop.cmd`（它们会 cd 到项目根并设好 PYTHONPATH）。

    为什么不改成"永远读项目根的 .env"：那会让"缺主密钥必须启动失败"的保护失效
    （空目录里启动也会读到项目根的密钥），而这条保护是安全底线。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: AppEnv = AppEnv.development
    log_level: str = "INFO"
    # 后台任务 worker 是否随服务启动。测试里关掉：否则它会在用例中途抢走任务
    # （同一任务被跑两遍既浪费模型调用，也让断言随机失败）
    jobs_autostart: bool = True
    tavily_api_key: SecretStr = SecretStr("")
    analysis_service_url: str = ""
    analysis_service_token: SecretStr = SecretStr("")

    # --- 向量化（W4 资料库）---
    # 默认走**本地**：资料原文与查询都不出机器（NEXT-WORK §2）。
    #   local  = sentence-transformers + bge-small-zh-v1.5（512 维）
    #   openai = OpenAI 兼容 /embeddings 端点（本地 vLLM/Ollama 也可，但配套"仅本地"策略时会拦远程）
    #   fake   = 仅测试用的确定性替身
    embedding_backend: str = "local"
    embedding_model: str = "bge-small-zh-v1.5"
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model_dir: str = ""

    # 上传文件的落盘目录（后台任务重试时要能重新解析原始字节）
    uploads_dir: str = "scratch/uploads"

    database_url: str = Field(..., min_length=1)
    secret_encryption_key: str = Field(..., min_length=1)

    @field_validator("embedding_backend")
    @classmethod
    def _check_embedding_backend(cls, value: str) -> str:
        # 空串按默认处理：环境变量写成 `EMBEDDING_BACKEND=` 时不该静默变成远程端点
        text = (value or "").strip().lower()
        if not text:
            return "local"
        if text not in {"local", "openai", "fake"}:
            raise ValueError("EMBEDDING_BACKEND 只能是 local / openai / fake")
        return text

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: str) -> str:
        if not value.startswith(("postgresql+psycopg://", "postgresql://")):
            raise ValueError("DATABASE_URL 必须以 postgresql+psycopg:// 开头（SQLAlchemy 2 + psycopg3）")
        return value

    @field_validator("secret_encryption_key")
    @classmethod
    def _check_secret_key(cls, value: str) -> str:
        raw_text = value.strip()
        try:
            raw = base64.b64decode(raw_text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("SECRET_ENCRYPTION_KEY 必须是合法的 base64 字符串") from exc
        if len(raw) != 32:
            raise ValueError(f"SECRET_ENCRYPTION_KEY 解码后必须是 32 字节，当前为 {len(raw)} 字节")
        return raw_text


# 模块级单例：导入即校验（V-06）
settings = Settings()

__all__ = ["AppEnv", "Settings", "settings"]
