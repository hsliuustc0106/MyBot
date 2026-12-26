# MyBot

MyBot 是个人 Agent 产品的新代码库。阶段一目标：在一台 Mac 上用一条命令启动本机服务端和浏览器 UI，与基于 DSH（DeepSeek Harness）的主 Agent 对话；取消、崩溃、重连等故障时序有自动化测试。

本仓库从零按新架构搭建，不搬迁旧代码。当前切片进展见跟踪 issue [#1](https://github.com/hsliuustc0106/MyBot/issues/1)。本机启动与进程回收见 [#17](https://github.com/hsliuustc0106/MyBot/issues/17)。

## 快速开始

需要 Python ≥ 3.12、[uv](https://docs.astral.sh/uv/)，以及 Node ≥ 24.22.3（见 `.node-version`）。

```bash
uv sync --frozen --group dev
export DEEPSEEK_API_KEY=你的密钥
uv run mybot start
```

`mybot start` 会：

- 在用户应用数据目录准备 SQLite 与 `DSH_HOME`
- 只绑定 `127.0.0.1`，默认挑选空闲端口
- 生成一次性令牌并打开浏览器

常用选项：

```bash
uv run mybot start --port 0 --no-open
uv run mybot start --data-dir /path/to/mybot-data
```

`--host` 只接受 `127.0.0.1`。`--no-open` 或环境变量 `MYBOT_NO_OPEN=1` 跳过打开浏览器。stdout 会打印带令牌的 UI 地址。日志文件与数据库不含该令牌，也不含模型密钥。

### 模型配置

阶段一用环境变量提供模型凭证：

| 变量 | 含义 |
| --- | --- |
| `DEEPSEEK_API_KEY` | 必填。传给 DSH 进程，不入库、不进日志 |
| `DEEPSEEK_BASE_URL` | 可选。默认 `https://api.deepseek.com` |
| `MYBOT_LLM_BASE_URL` | 可选。覆盖模型 HTTP 入口，测试 mock 使用该变量 |

macOS Keychain 不在阶段一范围。密钥不要写进仓库或 `.env` 提交。

### 数据目录

未指定时：

- macOS：`~/Library/Application Support/MyBot`
- Linux：`${XDG_DATA_HOME:-~/.local/share}/mybot`

可用 `--data-dir` 或 `MYBOT_DATA_DIR` 覆盖。同一数据目录同时只允许一个实例。第二个实例会立即失败。

目录中有 `control.sqlite`、`dsh-home/`、`instance.lock` 与 `children.json`。不要把该目录提交进仓库。

### 故障排查

- 提示缺少 `DEEPSEEK_API_KEY`：先导出该变量再启动。
- 提示数据目录已被占用：关掉已在运行的 MyBot，或换一个 `--data-dir`。
- 提示未找到 Web UI：在 `components/web_ui` 执行 `npm ci && npm run build`。
- 浏览器打开后无法对话：确认地址栏曾带有启动时打印的 `token` 参数，且服务仍在运行。
- 强制结束后再次启动：服务会回收上次登记的 DSH 子进程，并把中断的 Run 标为 `unknown`。之后可以继续发送新消息。

停止服务：在启动它的终端按 Ctrl-C，或向该进程发送 `SIGTERM`。

## 工具链

- Python ≥ 3.12，依赖与虚拟环境由 [uv](https://docs.astral.sh/uv/) 管理
- Node ≥ 24.22.3（见 `.node-version`；DSH 的 `engines` 要求）
- 类型检查：pyright（对新代码 `strict`），见 ADR-0006

## 本机检查

```bash
uv sync --frozen --group dev
uv run python -m tools.ci.check
```

拉取请求上的 `.github/workflows/pr.yml` 会跑 ruff、pyright、pytest、archgate 与注册表校验。`.github/workflows/main.yml` 在 `main` 上运行同一条 L0 命令。`.github/workflows/repo-guard.yml` 用 `main` 上的闸门检查 PR 代码。注册表字段见 [`docs/protocols/testing.md`](docs/protocols/testing.md)。规则与字段见 [`docs/protocols/archgate.md`](docs/protocols/archgate.md)。

## 文档

- 代理协作：[`AGENTS.md`](AGENTS.md)
- 贡献与评审：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- 工作规则、测试、持久化与 harness 约束：[`docs/protocols/`](docs/protocols/)
- 架构决策：[`docs/adr/`](docs/adr/)（索引 [`docs/adr/README.md`](docs/adr/README.md)）
- S7 启动与回收设计：[`docs/design/s7-local-launch-lifecycle.md`](docs/design/s7-local-launch-lifecycle.md)
- 功能说明模板：[`docs/features/_template/`](docs/features/_template/)

## 公开仓库注意

不得提交任何密钥、令牌、`DSH_HOME` 或日志。变更只通过拉取请求进入 `main`，禁止直接推送。合并规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。

## 许可证

[Apache-2.0](LICENSE)。第三方与版权声明见 [`NOTICE`](NOTICE)。
