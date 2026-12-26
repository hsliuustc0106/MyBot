# 贡献指南

## 开始之前

1. 阅读跟踪 issue 与当前切片 issue，确认本 PR 的范围。
2. 阅读 [`AGENTS.md`](AGENTS.md) 与 [`docs/protocols/`](docs/protocols/)。
3. 安装 Python ≥ 3.12 与 uv。Node ≥ 24.22.3 在接入 DSH 之前不是本机 Python 检查的前置条件，但版本以 `.node-version` 为准。

```bash
uv sync --frozen --group dev
```

## 开发流程

1. 从最新的 `main` 拉出分支。
2. 只改本 PR 范围内的文件。文档与面向用户的文字用简体中文；代码标识符用英文。
3. 本机执行：

```bash
uv run python -m tools.ci.check
```

分步命令见 [`docs/protocols/testing.md`](docs/protocols/testing.md)。

本机核对削弱检测与结构测试：

```bash
uv run python -m tools.ci.repo_guard --base origin/main --head .
```

`--base` 可以是本地目录，也可以是 git 引用。引用会导出到临时目录，结束后删除。

4. 打开指向 `main` 的拉取请求，说明做了什么、如何验证、有何偏离与未决问题。
5. 等待该 PR 最新 head 上的闸门全部满足后再合并。规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。

禁止向 `main` 直接推送。禁止把密钥、令牌、`DSH_HOME` 或日志加入提交。

## 合并

合并政策的唯一来源是 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。分支保护与仓库合并设置以该 ADR 为准。

评审关注：是否越出切片范围、是否削弱门禁、是否引入密钥或日志、文档是否与决策一致。触及门禁的 PR，评审必须按 AG-09 清单逐项核对；QA 必须用 `main` 上的测试检查 PR。门禁失败必须先修复，不能靠跳过检查合并。

## 文档

- 架构决策写入 `docs/adr/`，先复制 [`docs/adr/template.md`](docs/adr/template.md)。索引见 [`docs/adr/README.md`](docs/adr/README.md)。
- 功能说明复制 [`docs/features/_template/`](docs/features/_template/)。
- 协议类约束放在 `docs/protocols/`，保持精简，避免与 ADR 重复长篇叙述。
