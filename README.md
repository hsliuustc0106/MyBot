# MyBot

MyBot 是个人 Agent 产品的新代码库。阶段一目标：在一台 Mac 上用一条命令启动本机服务端和浏览器 UI，与基于 DSH（DeepSeek Harness）的主 Agent 对话；取消、崩溃、重连等故障时序有自动化测试。

本仓库从零按新架构搭建，不搬迁旧代码。当前处于切片 **S0（仓库骨架与门禁）**，跟踪见 [#1](https://github.com/hsliuustc0106/MyBot/issues/1)、[#2](https://github.com/hsliuustc0106/MyBot/issues/2)。

## 当前状态

当前已有根文件、文档骨架、`pr.yml`、按 ADR-0007 实现的可信检查 `repo-guard`、`component.toml` 规范与 archgate AG-01…AG-06，以及用例注册表与 `tools/ci/lane.py`。`components/*`、契约内容和完整 CI 由后续 PR 引入。

## 工具链

- Python ≥ 3.12，依赖与虚拟环境由 [uv](https://docs.astral.sh/uv/) 管理
- Node ≥ 24.22.3（见 `.node-version`；DSH 的 `engines` 要求，S3 起使用）
- 类型检查：pyright（对新代码 `strict`），见 ADR-0006

## 本机检查

```bash
uv sync --frozen --group dev
uv run ruff check
uv run pyright
uv run pytest
uv run python -m tools.archgate
uv run python -m tools.ci.lane validate
```

拉取请求上的 `.github/workflows/pr.yml` 会跑 ruff、pyright、pytest 与 archgate。`.github/workflows/repo-guard.yml` 用 `main` 上的闸门检查 PR 代码。注册表字段见 [`docs/protocols/testing.md`](docs/protocols/testing.md)。密钥扫描仍在 S0 的后续 PR 中补齐。规则与字段见 [`docs/protocols/archgate.md`](docs/protocols/archgate.md)。

## 文档

- 代理协作：[`AGENTS.md`](AGENTS.md)
- 贡献与评审：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- 工作规则、测试、持久化与 harness 约束：[`docs/protocols/`](docs/protocols/)
- 架构决策：[`docs/adr/`](docs/adr/)（索引 [`docs/adr/README.md`](docs/adr/README.md)）
- 功能说明模板：[`docs/features/_template/`](docs/features/_template/)

## 公开仓库注意

不得提交任何密钥、令牌、`DSH_HOME` 或日志。变更只通过拉取请求进入 `main`，禁止直接推送。合并规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。

## 许可证

[Apache-2.0](LICENSE)。第三方与版权声明见 [`NOTICE`](NOTICE)。
