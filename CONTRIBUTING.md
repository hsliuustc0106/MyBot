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
uv run python -m tools.archgate
uv run python -m tools.ci.lane validate
```

4. 打开指向 `main` 的拉取请求，说明做了什么、如何验证、有何偏离与未决问题。
5. 等待该 PR 最新 head 上的闸门全部满足后再合并，规则见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。在 `repo-guard` 进入 `main` 之前，触及保护路径的 PR 由所有者手动合并。fork 拉取请求上 `repo-guard` 失败关闭，交所有者处理。

禁止向 `main` 直接推送。禁止把密钥、令牌、`DSH_HOME` 或日志加入提交。

## 合并

仓库目前只有一名人类维护者，不要求人类 approval。MyBot 代理仅在 PR **最新 head SHA** 同时满足以下条件时做 squash merge：

1. 全部必过的 GitHub Actions 检查为绿色；
2. 独立评审代理报告无阻塞问题；
3. 独立 QA 代理报告 PASS。

这三项必须指向同一个 head SHA。任何新推送都会使此前全部结果失效，三道闸必须在新 head 上重跑。该规则适用于每一个 PR，包括改动工作流、archgate 规则、分支保护或 ADR-0007 自身的 PR。对这类改门禁的 PR，评审在报告无阻塞之前，必须按 AG-09 降级/削弱清单逐项核对。任一条件失败则阻止合并，并在新提交中修复；新提交会重新跑全部闸门。

合并由 MyBot 代理执行，不由工作流执行。评审代理与 QA 代理各自在 MyBot 开发频道发布裁决，并写明完整的 40 位 head SHA。合并前，MyBot 代理确认 CI、评审裁决与 QA 裁决都指向当前完整 head SHA，然后在 PR 上发布一条审计评论（SHA、CI 运行链接、无阻塞 / PASS），再以钉住的 expected head SHA 做 squash merge。裁决缺失或 SHA 不一致则不合并。

评审关注：是否越出切片范围、是否削弱门禁、是否引入密钥或日志、文档是否与决策一致。触及门禁的 PR，评审必须按 AG-09 清单逐项核对；QA 必须用 `main` 上的测试检查 PR。门禁失败必须先修复，不能靠跳过检查合并。

防篡改细节见 ADR-0007。`repo-guard` 由 `pull_request_target` 触发，`trusted/` 检出当前 `main`（`base.ref`）上的闸门脚本，权限只读且无密钥，并关闭缓存。同仓 PR 检出 head 时不保留凭据。`main` 的 pytest 从 `trusted/` 运行，`MYBOT_REPO_ROOT` 指向 PR 树，当前用于核对仓库结构。削弱检测收集 PR 树的 pytest node id 时会 import PR 的 `conftest.py` 与测试模块，因此会执行 PR 代码。fork PR 不检出、不执行 fork 代码，检查失败关闭，交所有者处理。加强门禁的变更可按三项条件自动合并；被判定为削弱的变更不自动合并，交所有者处理。

## 分支保护与仓库设置

以下设置与 [ADR-0007](docs/adr/0007-automated-merge-policy.md) 一致。

对 `main`：

| 项 | 预期值 |
| --- | --- |
| Require a pull request before merging | 开启 |
| Required approvals | 0 |
| Require status checks to pass | 开启；必过检查名包括 `ruff, pyright, pytest` 与 `repo-guard` |
| Require branches to be up to date | 开启 |
| Require linear history | 开启 |
| Do not allow bypassing the above settings | 开启 |
| Allow force pushes | 关闭 |
| Allow deletions | 关闭 |
| 直接推送 | 禁止 |

仓库合并设置：

| 项 | 预期值 |
| --- | --- |
| Allow squash merge | 开启（只允许 squash merge） |
| Allow merge commits | 关闭 |
| Allow rebase merge | 关闭 |
| Allow auto-merge | 未使用（合并由 MyBot 代理执行，不由 GitHub auto-merge 执行） |
| Automatically delete head branches | 开启 |

在分支保护生效前，仍须按上表自律：只通过 PR 合入，且仅在三道闸都通过后合并。所有者合并时一律 squash merge。在 `repo-guard` 合并进 `main` 之前，触及保护路径的 PR 须由所有者手动合并。

## 文档

- 架构决策写入 `docs/adr/`，先复制 [`docs/adr/template.md`](docs/adr/template.md)。索引见 [`docs/adr/README.md`](docs/adr/README.md)。
- 功能说明复制 [`docs/features/_template/`](docs/features/_template/)。
- 协议类约束放在 `docs/protocols/`，保持精简，避免与 ADR 重复长篇叙述。
