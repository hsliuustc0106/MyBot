# 工作规则

## 切片与范围

- 工作按跟踪 issue 的切片推进。依赖顺序：S0 → S1 → (S2 ∥ S3) → S4 → (S5 ∥ S6) → S7。
- 一个 PR 只做当前切片 issue 列出的任务。S0 在出现第一个调用者之前不创建 `components/*`。
- 公开仓库：分析与设计以 ADR 和本目录协议入库。

## 合入

- 变更只通过拉取请求进入 `main`，禁止直接推送、force-push 与删除 `main`。
- 不要求人类 approval。合并条件见 [ADR-0007](../adr/0007-automated-merge-policy.md)：同一最新 head SHA 上必过检查全绿、独立评审无阻塞、独立 QA 为 PASS，然后由 MyBot 代理 squash merge。新推送会使旧结果全部失效。改门禁的 PR 须先按 AG-09 清单逐项评审；QA 须用 `main` 上的测试检查 PR。评审与 QA 在开发频道发布带完整 40 位 head SHA 的裁决；合并前核对 SHA，并在 PR 上留下一条审计评论。SHA 缺失或不一致则不合并。
- 防篡改：保护路径与 `repo-guard` 规则见 ADR-0007。`repo-guard` 从 `main` 取闸门脚本。`main` 的 pytest 从 `trusted/` 运行并用 `MYBOT_REPO_ROOT` 指向 PR 树。收集测试 node id 只做静态 AST 解析，不执行 PR 的 `conftest.py` 或测试模块。同仓 PR 跑只读检查；fork PR 失败关闭，交所有者处理。加强门禁可自动合并；削弱门禁不自动合并。`repo-guard` 进入 `main` 之前，触及保护路径的 PR 由所有者手动合并。
- 门禁是硬失败。AG-01…AG-08 由 `uv run python -m tools.archgate` 执行。AG-09 在定义收紧之前保持警告级。本机可用 `uv run python -m tools.ci.check` 一次跑完 L0。
- 分支保护与仓库合并设置见 [`CONTRIBUTING.md`](../../CONTRIBUTING.md) 与 ADR-0007。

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
