# 架构决策记录

| ADR | 标题 | 状态 |
| --- | --- | --- |
| [0001](0001-monorepo-component-boundaries.md) | 单仓与组件边界 | 已接受 |
| [0002](0002-dsh-acp-pinned-patches.md) | 经 ACP 接入固定版本的 DSH，并用校验和保护补丁 | 已接受 |
| [0003](0003-control-store-authority.md) | `control_store` 是可见历史的权威 | 已接受 |
| [0004](0004-draft-final-stop-visibility.md) | 草稿、Final 与 Stop 之后的可见性 | 已接受 |
| [0005](0005-macos-local-web-ui.md) | 阶段一先做 macOS 本机与浏览器 Web UI | 已接受 |
| [0006](0006-pyright-strict.md) | 类型检查使用 pyright，并对新代码启用 strict | 已接受 |
| [0007](0007-automated-merge-policy.md) | 自动合并策略（单一维护者） | 已接受 |
| [0008](0008-dsh-session-multiplex.md) | P2-2 采用单进程按 sessionId 多路复用 DSH | 已接受 |
| [0009](0009-todo-store-single-writer.md) | 自管待办由 `todo_store` 单独落盘 | 已接受 |

新决策先复制 [template.md](template.md)。
