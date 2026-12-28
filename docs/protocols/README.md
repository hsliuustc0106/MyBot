# 协议文档

本目录是工作规则、测试、持久化与 harness 约束的精简版。架构取舍见 [`docs/adr/`](../adr/)。

| 文档 | 内容 |
| --- | --- |
| [working-rules.md](working-rules.md) | 切片、评审、禁止入库、合入方式 |
| [testing.md](testing.md) | 测试分层、本机/CI 检查、注释门禁与 Markdown 门禁 |
| [persistence-and-harness.md](persistence-and-harness.md) | `control_store`、草稿/Final、DSH 接入与补丁 |
| [archgate.md](archgate.md) | AG-01…AG-09 与 `component.toml` 字段 |
| [chat-c1.md](chat-c1.md) | CHAT-C1 v0 对话入口契约 |
| [s6-host-mcp-approval.md](s6-host-mcp-approval.md) | S6 Host MCP 工具链路与非阻塞审批设计 |
| [p2-keenable-rest.md](p2-keenable-rest.md) | P2-4 Keenable REST 契约与 Host 网页工具 |
| [s4-harness-parity.md](s4-harness-parity.md) | S4 假 harness 与真实 DSH 的行为差异 |
| [web-ui-testid.md](web-ui-testid.md) | Web UI 的 `data-testid` 约定 |
| [s7-local-launch-lifecycle.md](../design/s7-local-launch-lifecycle.md) | S7 本机启动、进程生命周期与孤儿回收 |
| [p2-notes-and-docs.md](../design/p2-notes-and-docs.md) | P2-3 笔记库、文档按页阅读与记忆注入预算 |
