"""厂商预设（F1）。

D18：**只支持 OpenAI 兼容协议**，厂商只是 UI 上的填充模板，不是代码分支。
D27：V1 默认厂商是 DeepSeek（`https://api.deepseek.com`、`deepseek-flash`）。
D24：纯 BYOK —— 这里没有平台默认密钥，只是把 `base_url` 和候选模型名填好。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from wenmo.core.enums import Protocol


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    base_url: str
    protocol: Protocol
    default_model: str
    models: list[str] = field(default_factory=list)
    note: str = ""


PRESETS: list[ProviderPreset] = [
    ProviderPreset(
        id="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com",
        protocol=Protocol.openai,
        default_model="deepseek-flash",
        models=["deepseek-flash", "deepseek-reasoner"],
        note="V1 默认厂商（D27）",
    ),
    ProviderPreset(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        protocol=Protocol.openai,
        default_model="gpt-4o-mini",
        models=["gpt-4o-mini", "gpt-4o"],
    ),
    ProviderPreset(
        id="local",
        label="本地 / 局域网（Ollama、vLLM 等）",
        base_url="http://127.0.0.1:11434/v1",
        protocol=Protocol.local,
        default_model="qwen2.5:7b",
        models=[],
        note="数据不出境；填本地 OpenAI 兼容端点",
    ),
    ProviderPreset(
        id="custom",
        label="自定义（OpenAI 兼容）",
        base_url="",
        protocol=Protocol.openai,
        default_model="",
        models=[],
        note="自己填 base_url 与模型名",
    ),
]


def list_presets() -> list[ProviderPreset]:
    return list(PRESETS)


def get_preset(preset_id: str) -> ProviderPreset | None:
    return next((preset for preset in PRESETS if preset.id == preset_id), None)


__all__ = ["PRESETS", "ProviderPreset", "get_preset", "list_presets"]
