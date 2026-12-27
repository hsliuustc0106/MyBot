"""Newline-delimited JSON-RPC ACP client over a DSH stdio child process."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from harness.api import HarnessError, HarnessNotFound, HarnessSessionOwned, HarnessUnavailable
from provider_dsh.jsonutil import JsonDict, as_json_dict, load_json_dict
from provider_dsh.paths import DSH_BIN

UpdateHandler = Callable[[JsonDict], None]
ALLOWED_ENV_KEYS = (
    "PATH",
    "HOME",
    "DSH_HOME",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_API_KEY",
    "LANG",
    "LC_ALL",
)
STDERR_RING_BYTES = 8192
REDACTED = "[redacted]"


class AcpClient:
    def __init__(
        self,
        *,
        dsh_home: Path,
        workspace: Path,
        llm_base_url: str,
        api_key: str,
        node: Path,
        on_update: UpdateHandler,
        on_disconnect: Callable[[], None],
    ) -> None:
        self._on_update = on_update
        self._on_disconnect = on_disconnect
        self._next_id = 1
        self._pending: dict[int, threading.Event] = {}
        self._results: dict[int, JsonDict] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._closed = False
        self._api_key = api_key
        self._stderr_lock = threading.Lock()
        self._stderr_text = ""
        env = build_child_env(
            dsh_home=dsh_home,
            llm_base_url=llm_base_url,
            api_key=api_key,
            node=node,
        )
        self.proc = subprocess.Popen(
            [str(DSH_BIN), "--profile", "acp"],
            cwd=workspace,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._reader = threading.Thread(target=self._read_loop, name="dsh-acp-reader", daemon=True)
        self._reader.start()
        self._stderr = threading.Thread(
            target=self._drain_stderr, name="dsh-acp-stderr", daemon=True
        )
        self._stderr.start()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def initialize(self) -> JsonDict:
        return self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {"name": "mybot", "version": "0.1.0"},
            },
        )

    def new_session(self, cwd: Path, mcp_servers: list[JsonDict] | None = None) -> str:
        result = self.request(
            "session/new",
            {"cwd": str(cwd), "mcpServers": [] if mcp_servers is None else mcp_servers},
        )
        session_id = result.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            raise HarnessUnavailable("dsh session create failed")
        return session_id

    def resume_session(
        self,
        session_id: str,
        cwd: Path,
        mcp_servers: list[JsonDict] | None = None,
    ) -> None:
        self.request(
            "session/resume",
            {
                "sessionId": session_id,
                "cwd": str(cwd),
                "mcpServers": [] if mcp_servers is None else mcp_servers,
            },
        )

    def close_session(self, session_id: str) -> None:
        self.request("session/close", {"sessionId": session_id})

    def list_sessions(self) -> list[str]:
        result = self.request("session/list", {})
        raw = result.get("sessions")
        if not isinstance(raw, list):
            return []
        ids: list[str] = []
        items = cast(list[object], raw)
        for item in items:
            typed = as_json_dict(item)
            if typed is None:
                continue
            session_id = typed.get("sessionId")
            if isinstance(session_id, str):
                ids.append(session_id)
        return ids

    def prompt(self, session_id: str, text: str) -> JsonDict:
        return self.request(
            "session/prompt",
            {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
            timeout_s=120.0,
        )

    def cancel(self, session_id: str) -> None:
        self.notify("session/cancel", {"sessionId": session_id})

    def request(self, method: str, params: JsonDict, *, timeout_s: float = 30.0) -> JsonDict:
        with self._lock:
            request_id = self._next_id
            self._next_id += 1
            event = threading.Event()
            self._pending[request_id] = event
        self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        if not event.wait(timeout_s):
            with self._lock:
                self._pending.pop(request_id, None)
                self._results.pop(request_id, None)
            raise HarnessUnavailable("dsh request timed out")
        with self._lock:
            payload = self._results.pop(request_id, None)
            self._pending.pop(request_id, None)
        if payload is None:
            raise HarnessUnavailable("dsh disconnected")
        error = as_json_dict(payload.get("error"))
        if error is not None:
            raise map_rpc_error(error)
        result = as_json_dict(payload.get("result"))
        if result is not None:
            return result
        return {}

    def notify(self, method: str, params: JsonDict) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def terminate(self) -> None:
        self._closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)

    def kill(self) -> None:
        self._closed = True
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=2)

    def _write(self, message: JsonDict) -> None:
        stdin = self.proc.stdin
        if stdin is None or self.proc.poll() is not None:
            raise HarnessUnavailable("dsh disconnected")
        payload = json.dumps(message, separators=(",", ":")) + "\n"
        try:
            with self._write_lock:
                stdin.write(payload)
                stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise HarnessUnavailable("dsh disconnected") from exc

    def _read_loop(self) -> None:
        stdout = self.proc.stdout
        if stdout is None:
            self._fail_pending()
            return
        try:
            for line in stdout:
                raw = line.strip()
                if raw == "":
                    continue
                payload = load_json_dict(raw)
                if payload is None:
                    continue
                self._dispatch(payload)
        finally:
            self._fail_pending()
            if not self._closed:
                self._on_disconnect()

    def _dispatch(self, payload: JsonDict) -> None:
        if "id" in payload and ("result" in payload or "error" in payload):
            request_id = payload.get("id")
            if isinstance(request_id, int):
                with self._lock:
                    event = self._pending.get(request_id)
                    if event is not None:
                        self._results[request_id] = payload
                        event.set()
            return
        method = payload.get("method")
        params = as_json_dict(payload.get("params"))
        if method == "session/update" and params is not None:
            self._on_update(params)
            return
        if method == "session/request_permission" and "id" in payload:
            request_id = payload.get("id")
            self._write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"outcome": {"outcome": "selected", "optionId": "reject-once"}},
                }
            )

    def _fail_pending(self) -> None:
        with self._lock:
            pending = list(self._pending.items())
        for request_id, event in pending:
            with self._lock:
                self._results.setdefault(request_id, {"error": {"code": -32000, "message": "gone"}})
            event.set()

    def stderr_tail(self) -> str:
        with self._stderr_lock:
            return self._stderr_text

    def _drain_stderr(self) -> None:
        stderr = self.proc.stderr
        if stderr is None:
            return
        for line in stderr:
            self._append_stderr(line)

    def _append_stderr(self, line: str) -> None:
        redacted = redact_secrets(line, (self._api_key,))
        with self._stderr_lock:
            self._stderr_text = clip_stderr_ring(self._stderr_text + redacted)


def build_child_env(
    *,
    dsh_home: Path,
    llm_base_url: str,
    api_key: str,
    node: Path,
    source: Mapping[str, str] | None = None,
) -> dict[str, str]:
    host = os.environ if source is None else source
    env: dict[str, str] = {}
    for key in ALLOWED_ENV_KEYS:
        value = host.get(key)
        if value is not None:
            env[key] = value
    env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", os.defpath)
    env["DSH_HOME"] = str(dsh_home)
    env["HOME"] = str(dsh_home)
    env["DEEPSEEK_BASE_URL"] = llm_base_url
    env["DEEPSEEK_API_KEY"] = api_key
    return env


def redact_secrets(text: str, secrets: tuple[str, ...]) -> str:
    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, REDACTED)
    return redacted


def clip_stderr_ring(text: str, *, limit: int = STDERR_RING_BYTES) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    clipped = encoded[-limit:]
    while clipped:
        try:
            return clipped.decode("utf-8")
        except UnicodeDecodeError:
            clipped = clipped[1:]
    return ""


def map_rpc_error(error: JsonDict) -> HarnessError:
    data = as_json_dict(error.get("data"))
    if data is not None and data.get("code") == "SESSION_ALREADY_OWNED":
        return HarnessSessionOwned()
    if data is not None and data.get("code") in {"NOT_FOUND", "SESSION_NOT_FOUND"}:
        return HarnessNotFound()
    message = error.get("message")
    text = message.lower() if isinstance(message, str) else ""
    if "not resumable" in text or "unknown session" in text or "not found" in text:
        return HarnessNotFound()
    return HarnessUnavailable("dsh request failed")
