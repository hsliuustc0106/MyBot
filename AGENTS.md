# 代理工作约定

本文件不超过一页。细节见 `docs/protocols/` 与对应 issue。

## 切片

- 跟踪 issue 把工作拆成切片（S0、S1、…）。一次只做一个切片里的一个 PR。
- 先读跟踪 issue 与当前切片 issue，它们是规格。未列入本 PR 范围的目录与实现不要提前创建。
- 一次只做当前切片 PR 的范围。S2 PR 1 创建 `components/harness` 与 `components/control_store`。仓库级测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`。契约测试放在 `testing/`。闸门脚本放在 `tools/ci/`。

## pstack

- 开工前从 [pstack](https://github.com/cursor/plugins/tree/main/pstack) 加载技能。本仓库只保留链接，不复制技能正文或文件。
- 开工加载 `poteto-mode` / `pstack-house-rules`。写代码前加载 `architect`。宣称完成前加载 `principle-prove-it-works`。高风险 diff 加载 `blast-radius` 与 `interrogate`。多阶段运行加载 `show-me-your-work`。文档、ADR 与 PR 说明加载 `technical-writing`。

## 门禁

- 门禁必须硬失败。目前仅 AG-09（降级检测）为警告级。
- 本机至少跑：`uv run python -m tools.ci.check`。分步命令见 `docs/protocols/testing.md`。
- AG-01…AG-08 由 archgate 硬失败执行。AG-09 为警告级。注册表校验与 L0 用例必须通过。
- 故意违规的样例必须被拒绝；不得为了让检查变绿而削弱规则。

## 禁止入库

不得提交密钥、令牌、口令、私钥、`.env`、`DSH_HOME`、运行时安装树或任何日志。补丁只入库 diff。发现疑似密钥：立即停止，先轮换密钥，再把它从提交中剔除。

## 合入方式

- 只通过拉取请求进入 `main`，禁止直接推送、force-push 与删除 `main`。
- 不要求人类 approval。MyBot 代理仅在 PR 最新 head SHA 同时满足以下条件时 squash merge：必过 GitHub Actions 全绿、独立评审代理无阻塞、独立 QA 代理 PASS。三项必须属于同一 head SHA；新推送后旧结果全部作废并须重跑。详见 [ADR-0007](docs/adr/0007-automated-merge-policy.md)。
- 该规则适用于每一个 PR，包括改动闸门自身的 PR（工作流、archgate、分支保护、ADR-0007）。改门禁的 PR 在评审给出无阻塞之前，须按 AG-09 清单逐项核对。任一条件失败则阻止合并，并在新提交中修复后重跑闸门。
- 合并由 MyBot 代理执行。评审与 QA 在开发频道发布带完整 40 位 head SHA 的裁决。合并前核对 CI 与两项裁决的 SHA，发一条 PR 审计评论，再以钉住的 expected head SHA squash merge。SHA 缺失或不一致则不合并。
- 防篡改见 ADR-0007：`repo-guard` 用 `main` 上的闸门检查 PR 代码。削弱门禁的变更不自动合并。fork PR 上 `repo-guard` 失败关闭。`repo-guard` 进入 `main` 之前，触及保护路径的 PR 由所有者手动合并。
