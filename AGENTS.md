# 代理工作约定

先读跟踪 issue 与当前切片 issue。它们是规格。一次只做一个切片里的一个 PR。未列入本 PR 范围的目录与实现不要提前创建。

## 必读

- 工作规则：[`docs/protocols/working-rules.md`](docs/protocols/working-rules.md)
- 测试与门禁：[`docs/protocols/testing.md`](docs/protocols/testing.md)
- 组件边界：[`docs/protocols/archgate.md`](docs/protocols/archgate.md)
- 合并政策：[`ADR-0007`](docs/adr/0007-automated-merge-policy.md)
- 贡献流程：[`CONTRIBUTING.md`](CONTRIBUTING.md)

## pstack

开工前从 [pstack](https://github.com/cursor/plugins/tree/main/pstack) 加载技能。本仓库只保留链接，不复制技能正文或文件。

## 门禁

本机至少跑：`uv run python -m tools.ci.check`。分步命令见测试协议。不得为了让检查变绿而削弱规则。

## 禁止入库

见工作规则。发现疑似密钥：立即停止，先轮换密钥，再把它从提交中剔除。

## 合入

只通过拉取请求进入 `main`。合并条件以 ADR-0007 为唯一来源。
