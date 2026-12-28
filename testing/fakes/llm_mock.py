"""Minimal Messages-compatible LLM mock bound to 127.0.0.1."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal, cast
from urllib.parse import urlparse

ScriptName = Literal["success", "stall", "slow_success", "tool_call"]
JsonDict = dict[str, Any]


class LlmMock:
    """Scriptable Anthropic/Messages mock that records every request body."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 0) -> None:
        if host != "127.0.0.1":
            raise ValueError("llm mock must bind to 127.0.0.1")
        self.host = host
        self._scripts: list[JsonDict] = []
        self._lock = threading.Lock()
        self.requests: list[JsonDict] = []
        self._stall_release = threading.Event()
        self._stall_entered = threading.Event()
        handler = _make_handler(self)
        self._server = ThreadingHTTPServer((host, port), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stall_release.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)

    def enqueue(self, script: ScriptName, **kwargs: Any) -> None:
        item: JsonDict = {"script": script, **kwargs}
        with self._lock:
            self._scripts.append(item)

    def release_stall(self) -> None:
        self._stall_release.set()

    def reset_stall(self) -> None:
        self._stall_release.clear()
        self._stall_entered.clear()

    def clear_scripts(self) -> None:
        with self._lock:
            self._scripts.clear()

    def next_script(self) -> JsonDict:
        with self._lock:
            if not self._scripts:
                return {"script": "success", "text": "ok"}
            return self._scripts.pop(0)

    def record(self, body: JsonDict) -> None:
        with self._lock:
            self.requests.append(body)

    def wait_for_request(self, count: int = 1, timeout_s: float = 10.0) -> JsonDict:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            with self._lock:
                if len(self.requests) >= count:
                    return self.requests[count - 1]
            time.sleep(0.01)
        raise TimeoutError("llm mock did not receive the expected request")

    def stall_released(self) -> bool:
        return self._stall_release.is_set()

    def wait_for_stall_release(self) -> None:
        self._stall_release.wait()

    def note_stall_entered(self) -> None:
        self._stall_entered.set()

    def wait_until_stall(self, timeout_s: float = 10.0) -> None:
        if not self._stall_entered.wait(timeout_s):
            raise TimeoutError("llm mock did not enter stall")


def _make_handler(mock: LlmMock) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path not in {"/v1/messages", "/messages"}:
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_error(400)
                return
            if not isinstance(body, dict):
                self.send_error(400)
                return
            typed_raw = cast(dict[object, object], body)
            typed_body: JsonDict = {}
            for key, value in typed_raw.items():
                if isinstance(key, str):
                    typed_body[key] = value
            mock.record(typed_body)
            script = mock.next_script()
            name = script.get("script")
            if name == "stall":
                mock.note_stall_entered()
                mock.wait_for_stall_release()
                if mock.stall_released() and script.get("after_stall") == "success":
                    _write_success(self, str(script.get("text", "ok")))
                    return
                try:
                    self.send_error(499)
                except BrokenPipeError:
                    return
                return
            if name == "slow_success":
                time.sleep(float(script.get("delay_s", 0.2)))
                _write_success(self, str(script.get("text", "ok")))
                return
            if name == "tool_call":
                calls = script.get("calls")
                if not isinstance(calls, list):
                    calls = [
                        {
                            "id": str(script.get("id", "call_1")),
                            "name": str(script.get("name", "bash")),
                            "input": script.get("input", {}),
                        }
                    ]
                typed_calls: list[dict[str, Any]] = []
                for call in cast(list[object], calls):
                    typed_call = (
                        cast(dict[object, object], call) if isinstance(call, dict) else None
                    )
                    if typed_call is None:
                        continue
                    converted: dict[str, Any] = {}
                    for key, value in typed_call.items():
                        if isinstance(key, str):
                            converted[key] = value
                    typed_calls.append(converted)
                _write_tool_calls(self, typed_calls)
                return
            _write_success(self, str(script.get("text", "ok")))

        def do_GET(self) -> None:
            self.send_error(404)

    return Handler


def _write_success(handler: BaseHTTPRequestHandler, text: str) -> None:
    events: list[JsonDict] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_mock",
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": "deepseek-v4-flash",
                "stop_reason": None,
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": text},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 1},
        },
        {"type": "message_stop"},
    ]
    _write_sse(handler, events)


def _write_tool_calls(handler: BaseHTTPRequestHandler, calls: Sequence[Mapping[str, Any]]) -> None:
    events: list[JsonDict] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_mock",
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": "deepseek-v4-flash",
                "stop_reason": None,
                "usage": {"input_tokens": 1, "output_tokens": 0},
            },
        }
    ]
    for index, call in enumerate(calls):
        call_id = str(call.get("id", f"call_{index + 1}"))
        name = str(call.get("name", "bash"))
        payload = call.get("input", {})
        encoded = json.dumps(payload if isinstance(payload, dict) else {})
        events.extend(
            [
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {
                        "type": "tool_use",
                        "id": call_id,
                        "name": name,
                        "input": {},
                    },
                },
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": encoded},
                },
                {"type": "content_block_stop", "index": index},
            ]
        )
    events.extend(
        [
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 1},
            },
            {"type": "message_stop"},
        ]
    )
    _write_sse(handler, events)


def _write_sse(handler: BaseHTTPRequestHandler, events: Sequence[Mapping[str, Any]]) -> None:
    body = "".join(f"data: {json.dumps(event, separators=(',', ':'))}\n\n" for event in events)
    encoded = body.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)
