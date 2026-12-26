# MyBot

MyBot 是个人 Agent 产品的新代码库。阶段一目标：在一台 Mac 上用一条命令启动本机服务端和浏览器 UI，与基于 DSH（DeepSeek Harness）的主 Agent 对话。取消、崩溃、重连等故障时序有自动化测试。

本仓库从零按新架构搭建，不搬迁旧代码。当前切片进展见跟踪 issue [#1](https://github.com/hsliuustc0106/MyBot/issues/1)。

## 快速开始

需要 Python ≥ 3.12、[uv](https://docs.astral.sh/uv/)，以及 Node ≥ 24.22.3（见 `.node-version`）。

```bash
uv sync --frozen --group dev
export DEEPSEEK_API_KEY=你的密钥
uv run mybot start
```

`mybot start` 只绑定 `127.0.0.1`，生成一次性令牌并打开浏览器。选项、数据目录、模型环境变量、故障排查与进程回收见 [`docs/design/s7-local-launch-lifecycle.md`](docs/design/s7-local-launch-lifecycle.md)。

## 本机检查

```bash
uv sync --frozen --group dev
uv run python -m tools.ci.check
```

测试分层、注册表与 CI 见 [`docs/protocols/testing.md`](docs/protocols/testing.md)。组件边界见 [`docs/protocols/archgate.md`](docs/protocols/archgate.md)。

## 文档

- 代理协作：[`AGENTS.md`](AGENTS.md)
- 贡献与评审：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- 工作规则、测试、持久化与 harness 约束：[`docs/protocols/`](docs/protocols/)
- 架构决策：[`docs/adr/`](docs/adr/)（索引 [`docs/adr/README.md`](docs/adr/README.md)）
- S7 启动与回收设计：[`docs/design/s7-local-launch-lifecycle.md`](docs/design/s7-local-launch-lifecycle.md)
- 功能说明模板：[`docs/features/_template/`](docs/features/_template/)

## 公开仓库注意

禁止入库的内容见 [`docs/protocols/working-rules.md`](docs/protocols/working-rules.md)。变更只通过拉取请求进入 `main`。合并规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。

## 许可证

[Apache-2.0](LICENSE)。第三方与版权声明见 [`NOTICE`](NOTICE)。
