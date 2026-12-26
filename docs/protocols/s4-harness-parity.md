# S4 假 harness 与真实 DSH 差异

对照 Issue #14。CHAT-C1 的 8 条契约在 `harness_fake` 与打过补丁的 `provider_dsh`（`llm_mock`）上各跑一遍。下面只记录两边仍然不同、或已经对齐的行为。

## 已对齐

- 正常一轮：流式草稿，Final 后进入可见历史。
- 同一 `operation_id` 重发返回第一次结果。同一键不同文本返回 `CONFLICT`。
- 进行中再次发送返回 `BUSY`。`control_store` 与 Session Manager 按会话互斥。`FakeHarness` 按 `session_id` 隔离进行中的 Run。阶段一的 `DshHarness` 仍用单实例字段 `_active_run`、`_chunks`、`_prompt_done`，同一 DSH 进程同时只跑一轮。
- Stop 之后部分回复不展示，终态 `cancelled`。
- 断线后 `state.sync` 能读到会话状态。
- 服务端 `SIGKILL` 后重启，进行中的 Run 为 `unknown`，同一 `operation_id` 不自动重放。
- `history.clear` 清空可见历史。真实 DSH 路径额外执行 `session/close`、`flock` 删除会话目录，随后用旧 binding resume 失败。
- 取消后的下一轮 prompt 含 `上一轮已被用户取消，其部分输出未向用户展示`。
- 崩溃恢复后的下一轮 prompt 前补 `上一轮运行结果未知，上下文可能不完整`。
- 文本已流出后 prompt 失败，控制面记 `unknown`，不自动重试。假 harness 用 `persist_fail` 脚本对齐这一条。

## 有意保留的差异

- 假 harness 不启动 DSH 进程，也不读写 `DSH_HOME`。契约夹具用 `--harness fake` 保持原有 L1 用例的速度。
- 假 harness 的 `fail` 脚本在流出一个 chunk 后返回明确的 `TurnFailed`。这是脚本化的已知失败，不是落盘屏障失败。落盘失败走 `persist_fail` / DSH flush 失败，终态是 `unknown`。
- 假 harness 的 stall 在 `cancel` 后立刻结束。真实 DSH 要等 ACP `session/cancel` 返回 `cancelled`。
- 真实 DSH 的会话记忆在 `DSH_HOME`。假 harness 不保存跨轮模型上下文。可见历史仍以 `control_store` 为准。
- 生产默认 `--harness dsh`。现有 L1 契约用例继续显式使用假 harness，避免把无界面回归绑到 Node 运行时。
