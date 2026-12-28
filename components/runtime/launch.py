"""One-command local launch: data dir, lock, token, servers, and shutdown."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import signal
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from gateway_local.api import LOOPBACK_HOST
from runtime.assemble import FakeScript, HarnessName, Runtime, RuntimeConfig, assemble
from runtime.children import (
    clear_registry,
    reap_recorded_children,
)
from runtime.instance_lock import InstanceLock
from runtime.trust import require_trusted_dir, require_trusted_file

LOGGER = logging.getLogger("mybot")
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/anthropic"
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class LaunchOptions:
    host: str = LOOPBACK_HOST
    port: int = 0
    data_dir: Path | None = None
    open_browser: bool = True
    harness: HarnessName = "dsh"


@dataclass
class LaunchedServer:
    options: LaunchOptions
    data_dir: Path
    token: str
    runtime: Runtime
    lock: InstanceLock
    http_url: str
    launch_url: str


def default_data_dir() -> Path:
    override = os.environ.get("MYBOT_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MyBot"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg).expanduser() / "mybot"
    return Path.home() / ".local" / "share" / "mybot"


def resolve_data_dir(explicit: Path | None) -> Path:
    raw = explicit.expanduser() if explicit is not None else default_data_dir().expanduser()
    if raw.exists() or raw.is_symlink():
        require_trusted_dir(raw)
    return raw.resolve()


def browser_disabled(flag: bool) -> bool:
    if flag:
        return True
    value = os.environ.get("MYBOT_NO_OPEN", "")
    return value.strip() in {"1", "true", "TRUE", "yes", "YES"}


def resolve_harness() -> HarnessName:
    raw = os.environ.get("MYBOT_HARNESS", "dsh").strip().lower()
    if raw == "fake":
        return "fake"
    return "dsh"


async def start_local(options: LaunchOptions) -> LaunchedServer:
    if options.host != LOOPBACK_HOST:
        raise ValueError("只能绑定 127.0.0.1")
    data_dir = resolve_data_dir(options.data_dir)
    _prepare_data_dir(data_dir)
    _configure_logging(data_dir)
    lock = InstanceLock(data_dir / "instance.lock")
    lock.acquire()
    runtime: Runtime | None = None
    try:
        reap_recorded_children(data_dir)
        token = secrets.token_urlsafe(32)
        config = _runtime_config(options, data_dir, token)
        runtime = assemble(config)
        await runtime.start()
        http_url = runtime.gateway.http_url
        launch_url = f"{http_url}/?token={token}"
        LOGGER.info("listening on %s:%s", LOOPBACK_HOST, _port_of(http_url))
        if options.open_browser:
            webbrowser.open(launch_url)
        return LaunchedServer(
            options=options,
            data_dir=data_dir,
            token=token,
            runtime=runtime,
            lock=lock,
            http_url=http_url,
            launch_url=launch_url,
        )
    except Exception:
        if runtime is not None:
            await runtime.stop()
        lock.release()
        raise


async def stop_local(server: LaunchedServer) -> None:
    try:
        await server.runtime.stop()
    finally:
        clear_registry(server.data_dir)
        server.lock.release()
        LOGGER.info("stopped")


async def serve_until_stopped(options: LaunchOptions) -> None:
    server = await start_local(options)
    print("MyBot 已启动", flush=True)
    print(f"UI: {server.launch_url}", flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
        await stop_local(server)


def _prepare_data_dir(data_dir: Path) -> None:
    if data_dir.exists() or data_dir.is_symlink():
        require_trusted_dir(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    require_trusted_dir(data_dir)
    os.chmod(data_dir, 0o700)
    dsh_home = data_dir / "dsh-home"
    if dsh_home.exists() or dsh_home.is_symlink():
        require_trusted_dir(dsh_home)
    dsh_home.mkdir(parents=True, exist_ok=True)
    require_trusted_dir(dsh_home)
    os.chmod(dsh_home, 0o700)
    (data_dir / "workspace").mkdir(parents=True, exist_ok=True)
    (data_dir / "notes").mkdir(parents=True, exist_ok=True)
    (data_dir / "docs").mkdir(parents=True, exist_ok=True)
    require_trusted_file(data_dir / "children.json")


def _configure_logging(data_dir: Path) -> None:
    LOGGER.handlers.clear()
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    handler = logging.FileHandler(data_dir / "mybot.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)


def _runtime_config(options: LaunchOptions, data_dir: Path, token: str) -> RuntimeConfig:
    harness = options.harness
    llm_base_url = (
        os.environ.get("MYBOT_LLM_BASE_URL")
        or os.environ.get("DEEPSEEK_BASE_URL")
        or DEFAULT_DEEPSEEK_BASE_URL
    )
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if harness == "dsh" and api_key == "":
        raise RuntimeError("缺少 DEEPSEEK_API_KEY")
    return RuntimeConfig(
        db_path=data_dir / "control.sqlite",
        token=token,
        host=options.host,
        port=options.port,
        harness=harness,
        fake_script=_fake_script(),
        dsh_home=data_dir / "dsh-home",
        workspace=data_dir / "workspace",
        llm_base_url=llm_base_url,
        api_key=api_key or "dummy-dsh-key",
        static_dir=_static_dir(),
        children_dir=data_dir,
    )


def _fake_script() -> FakeScript:
    raw = os.environ.get("MYBOT_FAKE_SCRIPT", "reply")
    allowed: dict[str, FakeScript] = {
        "reply": "reply",
        "stall": "stall",
        "cancel_latency": "cancel_latency",
        "fail": "fail",
        "crash_mid_turn": "crash_mid_turn",
        "complete_but_not_durable": "complete_but_not_durable",
        "late_chunks_after_cancel": "late_chunks_after_cancel",
        "persist_fail": "persist_fail",
        "slow_reply": "slow_reply",
    }
    return allowed.get(raw, "reply")


def _static_dir() -> Path:
    override = os.environ.get("MYBOT_WEB_UI_DIR")
    if override:
        return Path(override)
    built = REPO_ROOT / "tmp" / "web-ui"
    if (built / "index.html").is_file():
        return built
    _build_web_ui()
    if (built / "index.html").is_file():
        return built
    raise RuntimeError(
        "未找到 Web UI 构建产物，请先在 components/web_ui 运行 npm ci && npm run build"
    )


def _build_web_ui() -> None:
    ui_dir = REPO_ROOT / "components" / "web_ui"
    if not (ui_dir / "package.json").is_file():
        return
    npm = "npm"
    if not (ui_dir / "node_modules").is_dir():
        subprocess.run([npm, "ci"], cwd=ui_dir, check=False)
    subprocess.run([npm, "run", "build"], cwd=ui_dir, check=False)


def _port_of(http_url: str) -> str:
    return http_url.rsplit(":", maxsplit=1)[-1]
