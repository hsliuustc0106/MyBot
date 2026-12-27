from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest

from host_api.api import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_TIMEOUT,
    FETCH_MAX_CHARS,
    HostApi,
    KeenableFailure,
    reject_fetch_url,
)
from testing.fakes.keenable_mock import KeenableMock
from todo_store.api import TodoStore

JsonDict = dict[str, object]


def _secret() -> str:
    return "keen" + "_live_" + "fixture" + "value99"


def _load(text: str) -> JsonDict:
    loaded: object = json.loads(text)
    assert isinstance(loaded, dict)
    typed = cast(dict[object, object], loaded)
    result: JsonDict = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _as_dict(value: object) -> JsonDict:
    assert isinstance(value, dict)
    typed = cast(dict[object, object], value)
    result: JsonDict = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result


@pytest.fixture
def host_api() -> Iterator[HostApi]:
    store = TodoStore(":memory:")
    try:
        yield HostApi(store)
    finally:
        store.close()


@pytest.fixture
def keenable_mock(monkeypatch: pytest.MonkeyPatch) -> Iterator[KeenableMock]:
    mock = KeenableMock()
    mock.start()
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.setenv(ENV_BASE_URL, mock.base_url)
    monkeypatch.delenv(ENV_TIMEOUT, raising=False)
    try:
        yield mock
    finally:
        mock.stop()


def test_web_search_returns_compact_results(keenable_mock: KeenableMock, host_api: HostApi) -> None:
    keenable_mock.enqueue("success")
    text = host_api.execute(
        "web_search",
        {"query": "offline query", "site": "example.com", "max_results": 3},
        test_tools=False,
    )
    payload = _load(text)
    assert payload["ok"] is True
    results = payload["results"]
    assert isinstance(results, list) and results
    first = _as_dict(cast(list[object], results)[0])
    assert first["title"] == "Mock hit"
    assert first["url"] == "https://1.1.1.1/mock"
    assert first["snippet"] == "offline search snippet"
    assert first["time"] == "2026-01-02T00:00:00Z"
    recorded = keenable_mock.requests[0]
    assert recorded["path"] == "/v1/search/public"
    headers = _as_dict(recorded["headers"])
    assert headers.get("x-keenable-title") == "MyBot"
    assert "x-api-key" not in headers
    body = _as_dict(recorded["body"])
    assert body.get("query") == "offline query"
    assert body.get("site") == "example.com"
    assert body.get("max_results") == 3


def test_web_fetch_returns_markdown(keenable_mock: KeenableMock, host_api: HostApi) -> None:
    keenable_mock.enqueue("success", content="hello markdown")
    text = host_api.execute("web_fetch", {"url": "https://1.1.1.1/page"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is True
    assert payload["content"] == "hello markdown"
    assert payload["truncated"] is False
    assert keenable_mock.requests[0]["path"] == "/v1/fetch/public"


def test_web_fetch_truncates_huge_markdown(keenable_mock: KeenableMock, host_api: HostApi) -> None:
    keenable_mock.enqueue("huge", chars=FETCH_MAX_CHARS + 250)
    text = host_api.execute("web_fetch", {"url": "https://1.1.1.1/huge"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is True
    content = payload["content"]
    assert isinstance(content, str)
    assert len(content) == FETCH_MAX_CHARS
    assert payload["truncated"] is True


def test_timeout_maps_without_raising(
    keenable_mock: KeenableMock, host_api: HostApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    keenable_mock.enqueue("timeout", delay_s=1.5)
    monkeypatch.setenv(ENV_TIMEOUT, "0.2")
    text = host_api.execute("web_search", {"query": "slow"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is False
    assert payload["error"] == "timeout"


def test_rate_limit_maps_retry_after(keenable_mock: KeenableMock, host_api: HostApi) -> None:
    keenable_mock.enqueue("rate_limited", retry_after_seconds=9)
    text = host_api.execute("web_search", {"query": "limited"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is False
    assert payload["error"] == "rate_limited"
    assert payload["retry_after_seconds"] == 9


def test_upstream_error_maps(keenable_mock: KeenableMock, host_api: HostApi) -> None:
    keenable_mock.enqueue("upstream", status=503)
    text = host_api.execute("web_fetch", {"url": "https://1.1.1.1/down"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is False
    assert payload["error"] == "upstream"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://1.1.1.1/file",
        "file:///etc/passwd",
        "http://127.0.0.1/secret",
        "https://localhost/secret",
        "http://[::1]/secret",
        "http://[::ffff:127.0.0.1]/secret",
        "http://10.0.0.8/secret",
        "http://192.168.1.9/secret",
        "http://172.16.0.4/secret",
        "http://169.254.1.1/secret",
        "http://100.64.0.1/secret",
        "http://0.0.0.0/secret",
    ],
)
def test_web_fetch_rejects_blocked_urls_before_request(
    keenable_mock: KeenableMock, host_api: HostApi, url: str
) -> None:
    text = host_api.execute("web_fetch", {"url": url}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is False
    assert payload["error"] == "rejected_url"
    assert keenable_mock.request_count() == 0


@pytest.mark.parametrize(
    "returned",
    [
        "http://127.0.0.1/final",
        "file:///etc/passwd",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_web_fetch_drops_blocked_returned_url(
    keenable_mock: KeenableMock, host_api: HostApi, returned: str
) -> None:
    keenable_mock.enqueue("success", content="secret page", url=returned)
    text = host_api.execute("web_fetch", {"url": "https://1.1.1.1/page"}, test_tools=False)
    payload = _load(text)
    assert payload["ok"] is False
    assert payload["error"] == "rejected_url"
    assert "secret page" not in text
    assert keenable_mock.request_count() == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_is_not_followed_and_does_not_forward_key(
    keenable_mock: KeenableMock,
    host_api: HostApi,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    hits: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_POST(self) -> None:
            hits.append(("POST", self.headers.get("X-API-Key", "")))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            hits.append(("GET", self.headers.get("X-API-Key", "")))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    sink = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=sink.serve_forever, daemon=True)
    thread.start()
    try:
        port = int(sink.server_address[1])
        secret = _secret()
        monkeypatch.setenv(ENV_API_KEY, secret)
        keenable_mock.enqueue(
            "redirect",
            status=status,
            location=f"http://127.0.0.1:{port}/stolen",
        )
        text = host_api.execute("web_search", {"query": "redirect"}, test_tools=False)
        payload = _load(text)
        assert payload["ok"] is False
        assert payload["error"] == "upstream"
        assert hits == []
        assert secret not in text
    finally:
        sink.shutdown()
        sink.server_close()
        thread.join(timeout=2)


def test_reject_fetch_url_blocks_hostname_resolving_to_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_addrinfo(
        host: str,
        port: object,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[tuple[object, ...]]:
        del host, port, family, type, proto, flags
        return [(None, None, None, None, ("127.0.0.1", 80))]

    monkeypatch.setattr("socket.getaddrinfo", _fake_addrinfo)
    with pytest.raises(KeenableFailure) as caught:
        reject_fetch_url("https://example.test/path")
    assert caught.value.code == "rejected_url"


def test_api_key_stays_on_host_and_is_redacted_from_errors(
    keenable_mock: KeenableMock,
    host_api: HostApi,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret = _secret()
    monkeypatch.setenv(ENV_API_KEY, secret)
    keenable_mock.enqueue("upstream", status=502)
    text = host_api.execute("web_search", {"query": "keyed"}, test_tools=False)
    assert secret not in text
    recorded = keenable_mock.requests[0]
    assert recorded["path"] == "/v1/search"
    headers = _as_dict(recorded["headers"])
    assert headers.get("x-api-key") == secret
    log_path = tmp_path / "host.log"
    log_path.write_text(text, encoding="utf-8")
    blob = log_path.read_bytes()
    assert secret.encode("utf-8") not in blob
    dumped = json.dumps({"env_keys": sorted(os.environ)})
    assert secret not in dumped
