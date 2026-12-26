# 工作规则

## 切片与范围

- 工作按跟踪 issue 的切片推进。依赖顺序：S0 → S1 → (S2 ∥ S3) → S4 → (S5 ∥ S6) → S7。
- 一个 PR 只做当前切片 issue 列出的任务。S0 在出现第一个调用者之前不创建 `components/*`。
- 公开仓库：分析与设计以 ADR 和本目录协议入库。

## 合入

- 变更只通过拉取请求进入 `main`，禁止直接推送、force-push 与删除 `main`。
- 合并条件、分支保护、审计评论与防篡改以 [ADR-0007](../adr/0007-automated-merge-policy.md) 为唯一来源。
- 门禁是硬失败。AG-01…AG-08 由 `uv run python -m tools.archgate` 执行。AG-09 在定义收紧之前保持警告级。本机可用 `uv run python -m tools.ci.check` 一次跑完 L0。

## 禁止入库

不得提交：

- 密钥、令牌、口令、私钥、会话 cookie、真实 `.env`
- `DSH_HOME` 及其内容
- 日志、崩溃转储、本机数据库文件
- 打补丁后的 DSH 运行时安装树（补丁只入库 diff）

`.gitignore` 覆盖常见路径；提交前仍须人工确认。密钥扫描（AG-07）是必过检查。

## 工具链

- Python ≥ 3.12，使用 uv 工作区。
- Node ≥ 24.22.3。
- 新 Python 代码使用 pyright `strict`，见 [ADR-0006](../adr/0006-pyright-strict.md)。
