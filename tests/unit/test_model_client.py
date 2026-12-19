"""模型客户端对本地 mock provider 的集成测试（不出网、不需要数据库）。

被测的是"OpenAI 兼容协议"这一层：请求形状、工具清单、错误分类、响应解析。
真实厂商（DeepSeek）连通性由用户手工验；自动化一律走 mock provider。
"""

from __future__ import annotations

import uuid

import pytest

from wenmo.agent.tools.registry import assemble_registry
from wenmo.core.enums import Protocol
from wenmo.core.errors import ApiError
from wenmo.models.client import (
    chat_completion,
    parse_chat_response,
    thinking_should_be_disabled,
    tool_payload,
)
from wenmo.models.credentials import ResolvedModel
from wenmo.models.usage import TokenUsage, parse_usage
from wenmo.testing.fake_model import DEFAULT_API_KEY, FakeModel, unused_port


def _model(base_url: str, *, api_key: str | None = DEFAULT_API_KEY, model_name: str = "mock-model") -> ResolvedModel:
    return ResolvedModel(
        credential_id=uuid.uuid4(),
        credential_label="mock",
        base_url=base_url,
        protocol=Protocol.local,
        model_name=model_name,
        api_key=api_key,
    )


def test_chat_completion_reads_plain_text() -> None:
    with FakeModel(script=[{"text": "雨夜的开场可以更冷一点。"}]) as provider:
        reply = chat_completion(model=_model(provider.base_url), messages=[{"role": "user", "content": "你好"}])

        assert reply.content == "雨夜的开场可以更冷一点。"
        assert reply.tool_calls == []
        assert reply.usage == TokenUsage(input_tokens=1, output_tokens=1, total_tokens=2)
        assert provider.state["paths"] == ["/v1/chat/completions"]
        assert provider.state["auth"] == [f"Bearer {DEFAULT_API_KEY}"]


@pytest.mark.parametrize(("raw", "expected"), [
    (None, TokenUsage()),
    ({"input_tokens": 12, "output_tokens": 3, "input_tokens_details": {"cached_tokens": 0}}, TokenUsage(12, 3, 15, 0)),
    ({"prompt_cache_hit_tokens": 2, "prompt_cache_miss_tokens": 6, "completion_tokens": 1}, TokenUsage(8, 1, 9, 2)),
    ({"prompt_tokens": 10, "prompt_cache_miss_tokens": 7}, TokenUsage(10, None, None, 3)),
    ({"prompt_tokens": 10, "prompt_cache_hit_tokens": 11, "completion_tokens": True}, TokenUsage(10)),
])
def test_usage_normalization(raw, expected):
    assert parse_usage({"usage": raw}) == expected


def test_chat_completion_parses_tool_calls_and_sends_tools() -> None:
    with FakeModel(
        script=[{"tool_calls": [{"name": "chapter_read", "arguments": {"chapter_id": "abc", "max_chars": 50}}]}]
    ) as provider:
        tools = assemble_registry().all()
        reply = chat_completion(
            model=_model(provider.base_url),
            messages=[{"role": "user", "content": "读一下第二章"}],
            tools=tools,
        )

        assert [call.name for call in reply.tool_calls] == ["chapter_read"]
        assert reply.tool_calls[0].arguments == {"chapter_id": "abc", "max_chars": 50}
        assert reply.finish_reason == "tool_calls"

        body = provider.chat_requests[0]
        assert body["model"] == "mock-model"
        assert body["tool_choice"] == "auto"
        assert [item["function"]["name"] for item in body["tools"]] == [
            "novel_get_context",
            "chapter_read",
            "asset_search",
            "reference_search",
            "web_search",
            "candidate_list",
            "chapter_propose",
            "candidate_apply",
            "book_analysis_submit",
            "book_analysis_status",
            "book_analysis_results",
            "selection_read", "document_read", "document_propose",
        ]
        # 本地端点不塞 thinking（只有 D28 指定的厂商才塞）
        assert "thinking" not in body


def test_tool_payload_is_openai_shape() -> None:
    spec = assemble_registry().get("chapter_read")
    assert spec is not None
    payload = tool_payload(spec)
    assert payload["type"] == "function"
    assert payload["function"]["name"] == "chapter_read"
    assert payload["function"]["parameters"]["type"] == "object"


def test_thinking_disabled_only_for_deepseek() -> None:
    assert thinking_should_be_disabled("https://api.deepseek.com") is True
    assert thinking_should_be_disabled("https://api.deepseek.com/v1") is True
    assert thinking_should_be_disabled("http://127.0.0.1:11434/v1") is False
    assert thinking_should_be_disabled("https://api.openai.com/v1") is False


def test_unauthorized_is_classified() -> None:
    with FakeModel() as provider, pytest.raises(ApiError) as excinfo:
        chat_completion(
            model=_model(provider.base_url, api_key="sk-wrong-key-0000"),
            messages=[{"role": "user", "content": "x"}],
        )
    assert excinfo.value.code == "MODEL_REQUEST_FAILED"
    assert excinfo.value.status_code == 502
    assert excinfo.value.context["error_code"] == "unauthorized"


def test_network_failure_is_classified() -> None:
    with pytest.raises(ApiError) as excinfo:
        chat_completion(
            model=_model(f"http://127.0.0.1:{unused_port()}/v1"),
            messages=[{"role": "user", "content": "x"}],
        )
    assert excinfo.value.context["error_code"] in {"network_error", "timeout"}


@pytest.mark.parametrize(
    ("status", "provider_message", "error_code"),
    [
        (400, "Content Exists Risk", "content_filtered"),
        (400, "Context length exceeded", "context_length_exceeded"),
        (400, "Rejected input", "request_rejected"),
    ],
)
def test_request_rejection_is_classified_without_echoing_provider_data(status, provider_message, error_code):
    private_text = "测试原文"
    with (
        FakeModel(script=[{"error": status, "message": f"{provider_message} {private_text}"}]) as provider,
        pytest.raises(ApiError) as excinfo,
    ):
        chat_completion(model=_model(provider.base_url), messages=[{"role": "user", "content": private_text}])
    assert excinfo.value.context["error_code"] == error_code
    assert private_text not in str(excinfo.value)
    assert private_text not in str(excinfo.value.context)


@pytest.mark.parametrize(
    "payload",
    [
        {"choices": []},
        {"choices": [{"message": "不是对象"}]},
        {"choices": [{"message": {"tool_calls": [{"function": {"name": "t", "arguments": "{不是 JSON"}}]}}]},
        {"choices": [{"message": {"tool_calls": [{"function": {"arguments": "{}"}}]}}]},
        ["not", "a", "dict"],
    ],
)
def test_bad_response_shapes_are_rejected(payload: object) -> None:
    with pytest.raises(ApiError) as excinfo:
        parse_chat_response(payload)
    assert excinfo.value.code == "MODEL_RESPONSE_INVALID"


def test_null_arguments_mean_empty_object() -> None:
    reply = parse_chat_response(
        {"choices": [{"message": {"tool_calls": [{"id": "c1", "function": {"name": "t", "arguments": None}}]}}]}
    )
    assert reply.tool_calls[0].arguments == {}
    assert reply.tool_calls[0].call_id == "c1"
