"""Configuration-driven process assembly and startup order."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from control_store.api import ControlStore, RecoverResult
from gateway_local.api import LOOPBACK_HOST, GatewayLocal
from harness.api import FakeHarness, HarnessPort, HarnessUnavailable
from host_api.api import HostApi
from host_mcp.api import HostMcpServer
from provider_dsh.api import DshHarness, ensure_runtime
from runtime.children import identity_for_pid, record_child, unregister_child
from session_manager.api import SessionManager
from todo_store.api import TodoStore, store_path_for

HarnessName = Literal["dsh", "fake"]
DEFAULT_HARNESS: HarnessName = "dsh"
FakeScript = Literal[
    "reply",
    "stall",
    "cancel_latency",
    "fail",
    "crash_mid_turn",
    "complete_but_not_durable",
    "late_chunks_after_cancel",
    "persist_fail",
    "slow_reply",
]


@dataclass(frozen=True)
class RuntimeConfig:
    db_path: Path
    token: str
    host: str = LOOPBACK_HOST
    port: int = 0
    harness: HarnessName = DEFAULT_HARNESS
    fake_script: FakeScript = "reply"
    fake_reply_text: str = "hello from fake"
    fake_slow_delay_s: float = 0.12
    dsh_home: Path | None = None
    workspace: Path | None = None
    llm_base_url: str | None = None
    api_key: str = "dummy-dsh-key"
    static_dir: Path | None = None
    test_tools: bool = False
    enable_host_mcp: bool = True
    children_dir: Path | None = None


@dataclass
class Runtime:
    config: RuntimeConfig
    store: ControlStore
    harness: HarnessPort
    manager: SessionManager
    gateway: GatewayLocal
    host_mcp: HostMcpServer | None = None
    todo_store: TodoStore | None = None
    recovered: RecoverResult | None = None

    async def start(self) -> str:
        self.recovered = self.store.startup_recover()
        if self.host_mcp is not None:
            self.host_mcp.start()
        start_harness(self.harness, harness_name=self.config.harness)
        self._record_harness_child()
        return await self.gateway.start(recover=False)

    async def stop(self) -> None:
        await self.gateway.stop()
        stop = getattr(self.harness, "stop", None)
        if callable(stop):
            stop()
        self._unregister_harness_child()
        if self.host_mcp is not None:
            self.host_mcp.stop()
        if self.todo_store is not None:
            self.todo_store.close()
        self.store.close()

    def _record_harness_child(self) -> None:
        children_dir = self.config.children_dir
        if children_dir is None:
            return
        pid = getattr(self.harness, "pid", None)
        if not isinstance(pid, int):
            unregister_child(children_dir)
            return
        identity = identity_for_pid(pid)
        if identity is None:
            unregister_child(children_dir)
            return
        record_child(children_dir, identity, kind="dsh", key="dsh")

    def _unregister_harness_child(self) -> None:
        children_dir = self.config.children_dir
        if children_dir is None:
            return
        unregister_child(children_dir, "dsh")


def assemble(
    config: RuntimeConfig,
    *,
    before_commit: Callable[[object], None] | None = None,
) -> Runtime:
    if config.host != LOOPBACK_HOST:
        raise HarnessUnavailable("gateway_local 只能绑定 127.0.0.1")
    store: ControlStore | None = None
    todo_store: TodoStore | None = None
    host_mcp: HostMcpServer | None = None
    try:
        store = ControlStore(config.db_path)
        todo_store = TodoStore(store_path_for(config.db_path.parent))
        if config.enable_host_mcp:
            host_mcp = HostMcpServer(
                store,
                HostApi(todo_store, config.db_path.parent),
                test_tools=config.test_tools,
            )
        harness = _build_harness(config, host_mcp)
        manager = SessionManager(store, harness, before_commit=before_commit, host_mcp=host_mcp)
        gateway = GatewayLocal(
            manager,
            token=config.token,
            host=config.host,
            port=config.port,
            static_dir=config.static_dir,
            todos=todo_store,
        )
        return Runtime(
            config=config,
            store=store,
            harness=harness,
            manager=manager,
            gateway=gateway,
            host_mcp=host_mcp,
            todo_store=todo_store,
        )
    except Exception:
        if host_mcp is not None:
            host_mcp.stop()
        if todo_store is not None:
            todo_store.close()
        if store is not None:
            store.close()
        raise


def start_harness(harness: HarnessPort, *, harness_name: HarnessName = "fake") -> None:
    if harness_name == "dsh":
        ensure_runtime()
    start = getattr(harness, "start", None)
    if callable(start):
        start()


def _build_harness(config: RuntimeConfig, host_mcp: HostMcpServer | None) -> HarnessPort:
    if config.harness == "fake":
        return FakeHarness(
            config.fake_script,
            reply_text=config.fake_reply_text,
            slow_delay_s=config.fake_slow_delay_s,
        )
    if config.dsh_home is None or config.workspace is None or not config.llm_base_url:
        raise HarnessUnavailable("dsh harness requires dsh_home, workspace, and llm_base_url")
    mcp_servers_for = None if host_mcp is None else host_mcp.mcp_servers_for
    on_session_end = None if host_mcp is None else host_mcp.revoke_session
    return DshHarness(
        dsh_home=config.dsh_home,
        workspace=config.workspace,
        llm_base_url=config.llm_base_url,
        api_key=config.api_key,
        mcp_servers_for=mcp_servers_for,
        on_session_end=on_session_end,
    )
