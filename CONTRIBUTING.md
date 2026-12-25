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
uv run ruff check
uv run pyright
uv run pytest
```

4. 打开指向 `main` 的拉取请求，说明做了什么、如何验证、有何偏离与未决问题。
5. 等待 CI 通过，并获得另一名成员的批准后再合并。

禁止向 `main` 直接推送。禁止把密钥、令牌、`DSH_HOME` 或日志加入提交。

## 评审

- 两人团队：合并需要 **1 个 approval**，且批准人不能是 PR 作者（禁止自审自合）。
- 门禁失败必须先修复，不能靠跳过检查合并。
- 评审关注：是否越出切片范围、是否削弱门禁、是否引入密钥或日志、文档是否与决策一致。

## 分支保护（仓库所有者手动设置）

以下为**预期设置**，由仓库管理员在 GitHub 设置中手动应用。本仓库的自动化与文档**不会**改这些设置。

对 `main`：

| 项 | 预期值 |
| --- | --- |
| Require a pull request before merging | 开启 |
| Required approvals | 1 |
| Dismiss stale approvals | 建议开启 |
| Require review from Code Owners | 不要求（两人团队用 1 个 approval 即可） |
| Restrict who can push | 开启；禁止直接推送 |
| Require status checks to pass | 开启；至少包含本仓库 PR 工作流中的检查 |
| Require branches to be up to date | 建议开启 |
| Do not allow bypassing the above settings | 开启 |
| Allow force pushes | 关闭 |
| Allow deletions | 关闭 |
| 自审自合 | 禁止：作者不能批准自己的 PR；管理员同样遵守 |

在分支保护生效前，协作者仍须按上表自律：只通过 PR 合入，且不合并自己的 PR。

## 文档

- 架构决策写入 `docs/adr/`，先复制 [`docs/adr/template.md`](docs/adr/template.md)。
- 功能说明复制 [`docs/features/_template/`](docs/features/_template/)。
- 协议类约束放在 `docs/protocols/`，保持精简，避免与 ADR 重复长篇叙述。
