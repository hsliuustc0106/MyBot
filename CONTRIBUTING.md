# 贡献指南

## 开始之前

1. 阅读跟踪 issue 与当前切片 issue，确认本 PR 的范围。
2. 阅读 [`AGENTS.md`](AGENTS.md) 与 [`docs/protocols/`](docs/protocols/)。
3. 安装 Python ≥ 3.12、[uv](https://docs.astral.sh/uv/)，以及 Node ≥ 24.22.3。版本以 `.node-version` 为准。

```bash
uv sync --frozen --group dev
```

## 开发流程

1. 从最新的 `main` 拉出分支。
2. 只改本 PR 范围内的文件。文档与面向用户的文字用简体中文。代码标识符用英文。
3. 本机执行 `uv run python -m tools.ci.check`。分步命令与削弱检测见 [`docs/protocols/testing.md`](docs/protocols/testing.md)。
4. 打开指向 `main` 的拉取请求，说明做了什么、如何验证、有何偏离与未决问题。
5. 等待该 PR 最新 head 上的闸门全部满足后再合并。规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。

禁止向 `main` 直接推送。禁止入库的内容见 [`docs/protocols/working-rules.md`](docs/protocols/working-rules.md)。

## 文档

- 架构决策写入 `docs/adr/`，先复制 [`docs/adr/template.md`](docs/adr/template.md)。索引见 [`docs/adr/README.md`](docs/adr/README.md)。
- 功能说明复制 [`docs/features/_template/`](docs/features/_template/)。
- 协议类约束放在 `docs/protocols/`。
