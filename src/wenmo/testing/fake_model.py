"""本地 OpenAI 兼容假模型（W0「准备假模型」）。

只在 `127.0.0.1:0`（随机端口）监听，不出网、不读真实密钥。

行为由**脚本**控制，每来一次 `chat/completions` 消费一条：

```python
{"text": "第二章讲的是……"}                       # 纯文本回复
{"tool_calls": [{"name": "chapter_propose",      # 调工具（可以故意越权）
                 "arguments": {...}}]}
{"error": 429, "message": "rate limited"}        # 注入 HTTP 错误
{"delay": 0.5, "text": "慢一点"}                  # 拖时间（测停止/停止中的状态）
```

脚本用完则回固定文本。同时记录每个请求的路径、鉴权头与请求体，
供测试断言"给模型的 tools 里有没有某个工具"。
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any

DEFAULT_API_KEY = "sk-mock-only-1234abcd"
DEFAULT_REPLY = "（假模型的固定回复）"

# 进程内用过的端口不再复用。
# 原因：用例结束、模型关闭后，刚释放的端口可能立刻被下一个用例的假模型拿到；
# 此时上一个用例残留的运行线程会把新用例的脚本"吃掉"，导致断言随机失败（实测踩到）。
_USED_PORTS: set[int] = set()

ScriptItem = dict[str, Any]


def _build_handler(
    *,
    expected_key: str,
    models: list[str],
    state: dict[str, Any],
    script: list[ScriptItem],
    lock: threading.Lock,
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            state["paths"].append(self.path)
            state["auth"].append(self.headers.get("Authorization"))
            if self.path.rstrip("/") != "/v1/models":
                self._send_json(404, {"error": {"code": "not_found"}})
                return
            if expected_key and self.headers.get("Authorization") != f"Bearer {expected_key}":
                self._send_json(401, {"error": {"code": "invalid_api_key"}})
                return
            self._send_json(200, {"object": "list", "data": [{"id": name, "object": "model"} for name in models]})

        def do_POST(self) -> None:
            state["paths"].append(self.path)
            state["auth"].append(self.headers.get("Authorization"))
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = self._decode(raw)
            state["bodies"].append(body)

            if self.path.rstrip("/") != "/v1/chat/completions":
                self._send_json(404, {"error": {"code": "not_found"}})
                return
            if expected_key and self.headers.get("Authorization") != f"Bearer {expected_key}":
                self._send_json(401, {"error": {"code": "invalid_api_key"}})
                return

            item = self._next_script_item()
            delay = item.get("delay")
            if isinstance(delay, (int, float)) and delay > 0:
                time.sleep(float(delay))
            if "error" in item:
                self._send_json(int(item["error"]), {"error": {"message": item.get("message", "mock error")}})
                return
            self._send_json(200, self._completion(item))

        # ------------------------------------------------------------ 内部

        def _decode(self, raw: bytes) -> dict[str, Any]:
            if not raw:
                return {}
            try:
                payload: Any = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return {"_raw": raw.decode("utf-8", "replace")}
            return payload if isinstance(payload, dict) else {"_raw": payload}

        def _next_script_item(self) -> ScriptItem:
            with lock:
                if script:
                    return script.pop(0)
            return {}

        def _completion(self, item: ScriptItem) -> dict[str, Any]:
            calls = item.get("tool_calls") or []
            tool_calls = [
                {
                    "id": str(call.get("id") or f"call_{index}"),
                    "type": "function",
                    "function": {
                        "name": str(call.get("name")),
                        "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                    },
                }
                for index, call in enumerate(calls)
            ]
            message: dict[str, Any] = {
                "role": "assistant",
                "content": item.get("text", "" if tool_calls else DEFAULT_REPLY),
            }
            if tool_calls:
                message["tool_calls"] = tool_calls
            return {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "model": models[0] if models else "mock-model",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if tool_calls else "stop",
                    }
                ],
                "usage": item.get("usage", {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}),
            }

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            """静音：不把每个请求打到 stderr，免得污染 pytest 输出。"""

    return Handler


class FakeModel:
    """上下文管理器：进入时开始监听，退出时关停。"""

    def __init__(
        self,
        *,
        expected_key: str = DEFAULT_API_KEY,
        models: list[str] | None = None,
        script: list[ScriptItem] | None = None,
    ) -> None:
        self.expected_key = expected_key
        self.models = models or ["mock-model-small", "mock-model-large"]
        self.script: list[ScriptItem] = list(script or [])
        self.state: dict[str, Any] = {"auth": [], "paths": [], "bodies": []}
        self._lock = threading.Lock()
        handler = _build_handler(
            expected_key=self.expected_key,
            models=self.models,
            state=self.state,
            script=self.script,
            lock=self._lock,
        )
        self._server = _bind_unused_port(handler)
        self._thread = threading.Thread(target=self._server.serve_forever, name="fake-model", daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def push(self, *items: ScriptItem) -> None:
        """测试中途追加脚本（例如等界面把一句话说完之后再决定下一步）。"""
        with self._lock:
            self.script.extend(items)

    @property
    def chat_requests(self) -> list[dict[str, Any]]:
        return list(self.state["bodies"])

    def tool_names_sent(self, index: int = 0) -> list[str]:
        """第 N 次 chat 请求里给模型的工具名（断言授权过滤用）。"""
        bodies = self.state["bodies"]
        if index >= len(bodies):
            return []
        tools = bodies[index].get("tools") or []
        return [
            str(item.get("function", {}).get("name"))
            for item in tools
            if isinstance(item, dict) and isinstance(item.get("function"), dict)
        ]

    def __enter__(self) -> FakeModel:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _bind_unused_port(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    """绑一个进程内没用过的随机端口（最多试 50 次）。"""
    for _ in range(50):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = int(server.server_address[1])
        if port not in _USED_PORTS:
            _USED_PORTS.add(port)
            return server
        server.server_close()
    raise RuntimeError("拿不到未使用过的端口：上一个用例的假模型端口还没释放")


def unused_port() -> int:
    """拿一个当前没人监听的端口（"连不上"的网络错误用例）。"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


__all__ = ["DEFAULT_API_KEY", "DEFAULT_REPLY", "FakeModel", "unused_port"]
