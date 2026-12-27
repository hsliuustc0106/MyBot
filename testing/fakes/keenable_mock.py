from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Literal, cast
from urllib.parse import urlparse

ScriptName = Literal["success", "rate_limited", "timeout", "upstream", "huge", "redirect"]
JsonDict = dict[str, object]


class KeenableMock:
    def __init__(self, *, host: str = "127.0.0.1", port: int = 0) -> None:
        if host != "127.0.0.1":
            raise ValueError("keenable mock must bind to 127.0.0.1")
        self.host = host
        self._scripts: list[JsonDict] = []
        self._lock = threading.Lock()
        self.requests: list[JsonDict] = []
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
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)

    def enqueue(self, script: ScriptName, **kwargs: object) -> None:
        item: JsonDict = {"script": script, **kwargs}
        with self._lock:
            self._scripts.append(item)

    def next_script(self) -> JsonDict:
        with self._lock:
            if not self._scripts:
                return {"script": "success"}
            return self._scripts.pop(0)

    def record(self, item: JsonDict) -> None:
        with self._lock:
            self.requests.append(item)

    def request_count(self) -> int:
        with self._lock:
            return len(self.requests)


def _make_handler(mock: KeenableMock) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path not in {
                "/v1/search",
                "/v1/search/public",
                "/v1/fetch",
                "/v1/fetch/public",
            }:
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                loaded: object = json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_error(400)
                return
            body = _as_dict(loaded) or {}
            recorded: JsonDict = {
                "path": path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": body,
            }
            mock.record(recorded)
            script = mock.next_script()
            name = script.get("script")
            if name == "timeout":
                time.sleep(_as_float(script.get("delay_s"), 2.0))
                _write_json(self, 200, _success_body(path, body, script))
                return
            if name == "rate_limited":
                retry_after = _as_int(script.get("retry_after_seconds"), 7)
                payload: JsonDict = {
                    "code": _as_str(script.get("code"), "public_rate_limit_hourly"),
                    "retryable": True,
                    "retry_after_seconds": retry_after,
                    "error": "Rate limit exceeded",
                }
                _write_json(self, 429, payload, retry_after=retry_after)
                return
            if name == "upstream":
                _write_json(
                    self,
                    _as_int(script.get("status"), 502),
                    {"code": _as_str(script.get("code"), "upstream_error"), "retryable": True},
                )
                return
            if name == "redirect":
                location = _as_str(script.get("location"), "http://127.0.0.1:9/redirect")
                self.send_response(_as_int(script.get("status"), 302))
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            _write_json(self, 200, _success_body(path, body, script))

        def do_GET(self) -> None:
            self.send_error(404)

    return Handler


def _success_body(path: str, body: JsonDict, script: JsonDict) -> JsonDict:
    if path.endswith("/search") or path.endswith("/search/public"):
        query = body.get("query")
        raw_results = script.get("results")
        results: list[object]
        if isinstance(raw_results, list):
            results = cast(list[object], raw_results)
        else:
            results = [
                {
                    "title": "Mock hit",
                    "url": "https://1.1.1.1/mock",
                    "snippet": "offline search snippet",
                    "published_at": "2026-01-02T00:00:00Z",
                }
            ]
        return {
            "query": query if isinstance(query, str) else "",
            "mode": "pro",
            "results": results,
        }
    urls = body.get("urls")
    target = "https://1.1.1.1/mock"
    if isinstance(urls, list) and urls:
        first = cast(list[object], urls)[0]
        if isinstance(first, str) and first:
            target = first
    override = script.get("url")
    if isinstance(override, str) and override:
        target = override
    content = script.get("content")
    if script.get("script") == "huge":
        raw_chars = script.get("chars", 25000)
        size = raw_chars if isinstance(raw_chars, int) else 25000
        content = "M" * size
    if not isinstance(content, str):
        content = "offline fetch markdown"
    title = script.get("title")
    return {
        "results": [
            {
                "url": target,
                "title": title if isinstance(title, str) else "Mock page",
                "content": content,
                "truncated": False,
                "status": "ok",
            }
        ]
    }


def _write_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: JsonDict,
    *,
    retry_after: int | None = None,
) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(encoded)))
    if retry_after is not None:
        handler.send_header("Retry-After", str(retry_after))
    handler.end_headers()
    handler.wfile.write(encoded)


def _as_int(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value


def _as_float(value: object, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _as_str(value: object, default: str) -> str:
    if isinstance(value, str) and value:
        return value
    return default


def _as_dict(value: object) -> JsonDict | None:
    if not isinstance(value, dict):
        return None
    typed = cast(dict[object, object], value)
    result: JsonDict = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result
