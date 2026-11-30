"""OpenAI 兼容的 Chat Completions 客户端（D18）。

只做一件事：把 `ResolvedModel` + 消息 + 工具清单，换成一次 `POST {base_url}/chat/completions`。
安全与配置沿用已有的两处设施：

- `validate_base_url(..., resolve=True)`：连接前再验一次 SSRF（防 DNS rebinding）
- `ResolvedModel.api_key`：已验证过的明文 key（只在内存里，绝不写日志）
- D28：对 DeepSeek 显式 `thinking={"type":"disabled"}`，避免 `reasoning_content` 回传导致 400

失败分两类：网络/超时 → `MODEL_REQUEST_FAILED`；响应不是 OpenAI 形状 → `MODEL_RESPONSE_INVALID`。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from wenmo.agent.tools.spec import ToolSpec
from wenmo.core.errors import ApiError
from wenmo.models.credentials import ResolvedModel
from wenmo.models.ssrf import validate_base_url
from wenmo.models.usage import TokenUsage, parse_usage, record_usage

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 60.0

# D28：这些厂商的模型在思考模式下会回传 reasoning_content，工具循环里必须关掉
THINKING_DISABLED_HOSTS = ("api.deepseek.com",)


@dataclass(frozen=True)
class ToolCallRequest:
    """模型请求调用某个工具。`arguments` 已解析成 dict（解析失败会抛 502）。"""

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChatReply:
    content: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    finish_reason: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)


def tool_payload(spec: ToolSpec) -> dict[str, Any]:
    """`ToolSpec` → OpenAI `tools[]` 的一项。"""
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.parameters,
        },
    }


def chat_completion(
    *,
    model: ResolvedModel,
    messages: list[dict[str, Any]],
    tools: list[ToolSpec] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_tokens: int | None = None,
) -> ChatReply:
    base_url = validate_base_url(model.base_url, protocol=model.protocol, resolve=True)
    url = f"{base_url}/chat/completions"

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if model.api_key:
        headers["Authorization"] = f"Bearer {model.api_key}"

    body: dict[str, Any] = {"model": model.model_name, "messages": messages}
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if tools:
        body["tools"] = [tool_payload(tool) for tool in tools]
        body["tool_choice"] = "auto"
    if thinking_should_be_disabled(base_url):
        body["thinking"] = {"type": "disabled"}

    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=body)
    except httpx.TimeoutException as exc:
        record_usage(model.model_name, TokenUsage())
        raise ApiError(
            502,
            "MODEL_REQUEST_FAILED",
            "模型请求超时",
            context={"error_code": "timeout", "model": model.model_name},
        ) from exc
    except httpx.HTTPError as exc:
        record_usage(model.model_name, TokenUsage())
        raise ApiError(
            502,
            "MODEL_REQUEST_FAILED",
            f"模型请求失败（{type(exc).__name__}）",
            context={"error_code": "network_error", "model": model.model_name},
        ) from exc

    try:
        payload: Any = response.json()
        valid_json = True
    except ValueError:
        payload = None
        valid_json = False
    record_usage(model.model_name, parse_usage(payload))

    if response.status_code in (401, 403):
        raise _failure("unauthorized", f"模型鉴权失败（HTTP {response.status_code}）", model)
    if response.status_code == 429:
        raise _failure("rate_limited", "模型被限流（HTTP 429）", model)
    if response.status_code >= 500:
        raise _failure("server_error", f"模型服务端错误（HTTP {response.status_code}）", model)
    if response.status_code in (400, 413, 422):
        raise _request_rejection(response, model)
    if response.status_code >= 400:
        raise _failure("http_error", f"模型返回 HTTP {response.status_code}", model)

    if not valid_json:
        raise ApiError(
            502,
            "MODEL_RESPONSE_INVALID",
            "模型响应不是合法 JSON",
            context={"model": model.model_name},
        )
    reply = parse_chat_response(payload, model_name=model.model_name)
    if reply.finish_reason == "content_filter":
        raise _failure("content_filtered", "模型服务商的内容审核拒绝了本次请求", model)
    return reply


def parse_chat_response(payload: Any, *, model_name: str = "") -> ChatReply:
    """解析 `chat.completions` 响应。形状不对一律 502，不猜。"""
    if not isinstance(payload, dict):
        raise _invalid(model_name, "响应不是对象")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise _invalid(model_name, "响应缺少 choices")

    choice = choices[0]
    if not isinstance(choice, dict):
        raise _invalid(model_name, "choice 不是对象")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise _invalid(model_name, "choice.message 缺失")

    content = message.get("content")
    text = content if isinstance(content, str) else ""
    finish_reason = choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None

    tool_calls: list[ToolCallRequest] = []
    raw_calls = message.get("tool_calls")
    if isinstance(raw_calls, list):
        for index, raw in enumerate(raw_calls):
            if not isinstance(raw, dict):
                raise _invalid(model_name, "tool_calls 项不是对象")
            function = raw.get("function")
            if not isinstance(function, dict):
                raise _invalid(model_name, "tool_call.function 缺失")
            name = function.get("name")
            if not isinstance(name, str) or not name:
                raise _invalid(model_name, "tool_call 缺少函数名")
            call_id = raw.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"call_{index}"
            tool_calls.append(
                ToolCallRequest(
                    call_id=call_id,
                    name=name,
                    arguments=_parse_arguments(function.get("arguments"), model_name=model_name),
                )
            )

    return ChatReply(content=text, tool_calls=tool_calls, finish_reason=finish_reason, usage=parse_usage(payload))


def _parse_arguments(raw: Any, *, model_name: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise _invalid(model_name, "tool_call.arguments 类型不对")
    if not raw.strip():
        return {}
    try:
        parsed: Any = json.loads(raw)
    except ValueError as exc:
        raise ApiError(
            502,
            "MODEL_RESPONSE_INVALID",
            "工具参数不是合法 JSON",
            context={"model": model_name},
        ) from exc
    if not isinstance(parsed, dict):
        raise _invalid(model_name, "工具参数必须是 JSON 对象")
    return parsed


def thinking_should_be_disabled(base_url: str) -> bool:
    return any(host in base_url for host in THINKING_DISABLED_HOSTS)


def _request_rejection(response: httpx.Response, model: ResolvedModel) -> ApiError:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    error = error if isinstance(error, dict) else {}
    # Provider messages can echo request data. Classify known phrases without storing the raw response.
    code = str(error.get("code") or "").lower()
    message = str(error.get("message") or "").lower()
    status = response.status_code
    if code in {"content_filter", "content_policy_violation", "content_exists_risk"} or "content exists risk" in message:
        return _failure("content_filtered", f"模型服务商的内容审核拒绝了本次请求（HTTP {status}）", model)
    if status == 413 or code == "context_length_exceeded" or any(
        phrase in message for phrase in ("maximum context length", "context length exceeded", "context window exceeded")
    ):
        return _failure("context_length_exceeded", f"模型输入超过服务商长度限制（HTTP {status}）", model)
    if code in {"model_not_found", "invalid_model"}:
        return _failure("model_unavailable", f"模型服务商拒绝了所选模型（HTTP {status}）", model)
    return _failure("request_rejected", f"模型服务商拒绝了本次请求（HTTP {status}），未识别到具体原因", model)


def _failure(error_code: str, message: str, model: ResolvedModel) -> ApiError:
    return ApiError(
        502,
        "MODEL_REQUEST_FAILED",
        message,
        context={"error_code": error_code, "model": model.model_name},
    )


def _invalid(model_name: str, reason: str) -> ApiError:
    return ApiError(
        502,
        "MODEL_RESPONSE_INVALID",
        f"模型响应格式不符合 OpenAI 兼容协议：{reason}",
        context={"model": model_name},
    )


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "ChatReply",
    "ToolCallRequest",
    "chat_completion",
    "parse_chat_response",
    "thinking_should_be_disabled",
    "tool_payload",
]
