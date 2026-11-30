"""向量化：可插拔的 embedding 端口（W4-2）。

三个后端：

| backend | 用途 | 说明 |
|---|---|---|
| `openai` | 生产（默认） | 任意 OpenAI 兼容的 `/embeddings` 端点（本地 vLLM/Ollama 也行） |
| `local` | 生产（可选） | `sentence-transformers` + `bge-small-zh-v1.5`；缺依赖时给出明确提示 |
| `fake` | **仅测试** | 字符 bigram 哈希到 512 维并归一化；确定性、免模型，让检索用例能跑 |

为什么 `fake` 也要"有语义"：它按字符 bigram 落桶，所以含有相同词的两段文本余弦更高。
这样 `test_search_finds_relevant_chunk` 验的是**检索链路**（过滤 → 排序 → RRF → 限流），
而不是"假模型恰好返回了我要的"。

维度固定 512（`bge-small-zh-v1.5`），与数据库里的 `vector(512)` 对齐。
"""

from __future__ import annotations

import hashlib
import math
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx

from wenmo.core.config import settings
from wenmo.models.usage import TokenUsage, parse_usage, record_usage
from wenmo.storage.vector import EMBEDDING_DIM


class EmbeddingUnavailable(Exception):
    """当前后端不可用（缺依赖 / 没配端点）：消息要能直接给人看。"""


@dataclass(frozen=True)
class EmbeddingStatus:
    """当前向量化配置的摘要（界面显示与"仅本地"判断都用它）。"""

    backend: str
    model: str
    signature: str
    dim: int
    local_only: bool
    available: bool
    hint: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "backend": self.backend,
            "model": self.model,
            "signature": self.signature,
            "dim": self.dim,
            "local_only": self.local_only,
            "available": self.available,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    dim: int
    backend: str


# 观测计数：验收要证明"重复上传没有重新向量化"（不是靠猜）
_CALLS: dict[str, int] = {"calls": 0, "texts": 0}


def call_stats() -> dict[str, int]:
    return dict(_CALLS)


def reset_call_stats() -> None:
    _CALLS["calls"] = 0
    _CALLS["texts"] = 0


def embed_texts(texts: list[str], *, backend: str | None = None) -> EmbeddingResult:
    """把一批文本变成向量。空输入返回空结果（不调用任何后端）。"""
    if not texts:
        return EmbeddingResult(vectors=[], model=_model_name(backend), dim=EMBEDDING_DIM, backend=_backend(backend))
    chosen = _backend(backend)
    _CALLS["calls"] += 1
    _CALLS["texts"] += len(texts)
    if chosen == "fake":
        return EmbeddingResult(
            vectors=[_fake_vector(text) for text in texts],
            model="fake-bigram-512",
            dim=EMBEDDING_DIM,
            backend=chosen,
        )
    if chosen == "local":
        return EmbeddingResult(
            vectors=_local_vectors(texts), model=_model_name(backend), dim=EMBEDDING_DIM, backend=chosen
        )
    return EmbeddingResult(
        vectors=_openai_vectors(texts), model=_model_name(backend), dim=EMBEDDING_DIM, backend=chosen
    )


def embed_query(text: str, *, backend: str | None = None) -> list[float]:
    return embed_texts([text], backend=backend).vectors[0]


def active_backend() -> str:
    """当前生效的后端名（不触发模型加载，检索阈值判断用它）。"""
    return _backend(None)


def model_signature(backend: str | None = None) -> str:
    """向量模型的唯一标识，写进库里用于"这批向量是谁生的"。"""
    chosen = _backend(backend)
    if chosen == "fake":
        return f"fake:bigram-{EMBEDDING_DIM}"
    return f"{chosen}:{settings.embedding_model}"


def sends_data_offsite(backend: str | None = None) -> bool:
    """这个后端会不会把文本发到**本机之外**。

    - local / fake：不会
    - openai：取决于端点。指向环回/私网就不算外发（本地 vLLM/Ollama 也算"本地部署"）
    """
    chosen = _backend(backend)
    if chosen in {"local", "fake"}:
        return False
    base_url = (settings.embedding_base_url or "").strip()
    if not base_url:
        return True  # 没配端点时按"会外发"处理，宁可拦住
    return not endpoint_is_local(base_url)


def endpoint_is_local(base_url: str) -> bool:
    """端点是否指向本机/私网（据此判断"仅本地"策略能不能放行）。"""
    from urllib.parse import urlparse

    host = (urlparse(base_url).hostname or "").strip().lower()
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return True
    if host.endswith(".local"):
        return True
    try:
        import ipaddress

        address = ipaddress.ip_address(host)
    except ValueError:
        return False  # 域名：无法断定是本机，按外发处理
    return address.is_loopback or address.is_private


_MISSING_DEPENDENCY_HINT = (
    "本地向量化需要 sentence-transformers + bge-small-zh-v1.5；本机没装。"
    "可以：① uv sync --extra embeddings（推荐）"
    "② 或把 EMBEDDING_BACKEND=openai 指向本地 vLLM/Ollama 的 /embeddings"
)


def dependency_installed() -> bool:
    """依赖装没装——用 `find_spec` 只查存在性，**不导入**（导入 torch 要十几秒）。"""
    import importlib.util

    return importlib.util.find_spec("sentence_transformers") is not None


def _ensure_dependency() -> None:
    if not dependency_installed():
        raise EmbeddingUnavailable(_MISSING_DEPENDENCY_HINT)


def status(*, deep: bool = False) -> EmbeddingStatus:
    """当前向量化是否可用 + 不可用时给什么可执行提示（界面直接显示）。

    `deep=False`（默认）**只做快速探测**：依赖能否导入 + 模型目录能否解析。
    真加载权重约 15s，只在 `deep=True`（显式自检）或首次真正向量化时发生。
    """
    chosen = _backend(None)
    signature = model_signature()
    hint = ""
    available = True
    if chosen == "local":
        try:
            _ensure_dependency()
            path = _resolve_local_model_path()
            hint = "" if not deep else hint
            _ = path
        except EmbeddingUnavailable as exc:
            available = False
            hint = str(exc)
        if deep and available:
            try:
                _load_local_model()
            except EmbeddingUnavailable as exc:
                available = False
                hint = str(exc)
    elif chosen == "openai" and not (settings.embedding_base_url or "").strip():
        available = False
        hint = (
            "没有配置 EMBEDDING_BASE_URL：要么改用本地模型（EMBEDDING_BACKEND=local 并安装 "
            "sentence-transformers），要么填一个 OpenAI 兼容的 /embeddings 端点"
        )
    return EmbeddingStatus(
        backend=chosen,
        model=settings.embedding_model if chosen != "fake" else "fake-bigram-512",
        signature=signature,
        dim=EMBEDDING_DIM,
        local_only=not sends_data_offsite(),
        available=available,
        hint=hint,
    )


def _backend(backend: str | None) -> str:
    chosen = (backend or settings.embedding_backend or "openai").lower()
    if chosen not in {"openai", "local", "fake"}:
        raise EmbeddingUnavailable(f"未知的 EMBEDDING_BACKEND：{chosen}（可选 openai / local / fake）")
    return chosen


def _model_name(backend: str | None) -> str:
    return settings.embedding_model


# ---------------------------------------------------------------- openai 兼容


def _openai_vectors(texts: list[str]) -> list[list[float]]:
    base_url = (settings.embedding_base_url or "").strip()
    if not base_url:
        raise EmbeddingUnavailable(
            "没有配置 EMBEDDING_BASE_URL：向量化需要一个 OpenAI 兼容的 /embeddings 端点"
            "（可以指向本地 vLLM/Ollama，或把 EMBEDDING_BACKEND 设成 local）"
        )
    url = base_url.rstrip("/") + "/embeddings"
    headers = {"Content-Type": "application/json"}
    if settings.embedding_api_key:
        headers["Authorization"] = f"Bearer {settings.embedding_api_key}"
    payload = {"model": settings.embedding_model, "input": texts}
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=60.0, trust_env=False)
    except httpx.HTTPError as exc:
        record_usage(settings.embedding_model, TokenUsage())
        raise EmbeddingUnavailable(f"连不上 embedding 端点（{type(exc).__name__}）") from exc
    if response.status_code >= 400:
        record_usage(settings.embedding_model, TokenUsage())
        raise EmbeddingUnavailable(f"embedding 端点返回 {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        record_usage(settings.embedding_model, TokenUsage())
        raise EmbeddingUnavailable("embedding 响应格式不符合 OpenAI 兼容约定") from exc
    record_usage(settings.embedding_model, parse_usage(body))
    try:
        data = sorted(body["data"], key=lambda item: item.get("index", 0))
        vectors = [[float(value) for value in item["embedding"]] for item in data]
    except (KeyError, TypeError, ValueError) as exc:
        raise EmbeddingUnavailable("embedding 响应格式不符合 OpenAI 兼容约定") from exc
    if len(vectors) != len(texts):
        raise EmbeddingUnavailable(f"embedding 返回条数不一致：期望 {len(texts)}，得到 {len(vectors)}")
    for vector in vectors:
        if len(vector) != EMBEDDING_DIM:
            raise EmbeddingUnavailable(
                f"向量维度是 {len(vector)}，与库里的 vector({EMBEDDING_DIM}) 不一致；"
                "请换 512 维模型（bge-small-zh-v1.5）或改迁移"
            )
    return vectors


# ---------------------------------------------------------------- 本地 bge-small


_LOCAL_LOCK = threading.Lock()
_LOCAL_MODEL: object | None = None


def _local_vectors(texts: list[str]) -> list[list[float]]:
    model = _load_local_model()
    try:
        raw = model.encode(texts, normalize_embeddings=True)  # type: ignore[attr-defined]
    except Exception as exc:  # pragma: no cover - 依赖外部模型
        raise EmbeddingUnavailable(f"本地向量化失败：{type(exc).__name__}") from exc
    return [[float(value) for value in vector] for vector in raw]


def _load_local_model() -> object:
    global _LOCAL_MODEL
    with _LOCAL_LOCK:
        if _LOCAL_MODEL is not None:
            return _LOCAL_MODEL
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
        except ModuleNotFoundError as exc:
            raise EmbeddingUnavailable(
                "本地向量化需要 sentence-transformers + bge-small-zh-v1.5；本机没装。"
                "可以：① uv add sentence-transformers（并把模型放到 EMBEDDING_MODEL_DIR）"
                "② 或把 EMBEDDING_BACKEND=openai 指向本地 vLLM/Ollama 的 /embeddings"
            ) from exc
        path = _resolve_local_model_path()
        try:
            _LOCAL_MODEL = SentenceTransformer(path)
        except Exception as exc:  # 加载失败也要给可执行信息，而不是抛 HF 的原始报错
            raise EmbeddingUnavailable(
                f"加载本地向量模型失败（目录 {path}）：{type(exc).__name__}。"
                "请确认该目录里有 config.json / model.safetensors / tokenizer 文件"
            ) from exc
        return _LOCAL_MODEL


def _resolve_local_model_path() -> str:
    """本地模型路径：优先 EMBEDDING_MODEL_DIR，其次把 EMBEDDING_MODEL 当目录。

    两者都不是已存在的目录时**直接报错**——否则 sentence-transformers 会把模型名当成
    HuggingFace 仓库名去联网下载（离线环境会得到一个看不懂的 401）。
    """
    candidates = [settings.embedding_model_dir, settings.embedding_model]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if not path.is_dir():
            continue
        if (path / "config.json").is_file():
            return str(path.resolve())
        # HF 缓存式布局：<dir>/snapshots/<rev>/config.json（本机就是这种）
        snapshots = sorted((path / "snapshots").glob("*/config.json")) if (path / "snapshots").is_dir() else []
        if snapshots:
            return str(snapshots[0].parent.resolve())
    raise EmbeddingUnavailable(
        "本地向量化需要模型目录：请在 .env 里设置 "
        "EMBEDDING_MODEL_DIR=<bge-small-zh-v1.5 模型目录>（当前值为空或不是目录）。"
        f"已尝试：{[c for c in candidates if c]}"
    )


# ---------------------------------------------------------------- 测试替身


def _fake_vector(text: str) -> list[float]:
    """确定性、带一点词法语义的 512 维向量（仅测试用）。"""
    vector = [0.0] * EMBEDDING_DIM
    cleaned = "".join(char for char in text if not char.isspace())
    if not cleaned:
        return vector
    for index in range(len(cleaned)):
        bigram = cleaned[index : index + 2]
        bucket = int(hashlib.sha256(bigram.encode("utf-8")).hexdigest()[:8], 16) % EMBEDDING_DIM
        vector[bucket] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


__all__ = [
    "EMBEDDING_DIM",
    "EmbeddingResult",
    "EmbeddingStatus",
    "EmbeddingUnavailable",
    "active_backend",
    "call_stats",
    "dependency_installed",
    "embed_query",
    "embed_texts",
    "endpoint_is_local",
    "model_signature",
    "reset_call_stats",
    "sends_data_offsite",
    "status",
]
