# S6 Host MCP 工具链路与非阻塞审批

对照 [Issue #16](https://github.com/hsliuustc0106/MyBot/issues/16)。本页只定设计，实现另开 PR。基线是 `main` 上 S3/S4 已落地的真实 DSH ACP：`AcpClient` 目前对 `session/new|resume` 传入 `mcpServers: []`；S3 契约已证明未挂 Host MCP 时发给模型的工具列表为空。

## 架构与边界

Host 在 `127.0.0.1` 上提供唯一的 Streamable HTTP MCP 服务器，实现 PR 新建 `components/host_mcp`。授权点只有这一处。`runtime.assemble` 启动该服务器后，把 URL 交给 `DshHarness`。`session/new` 与 `session/resume` 都传入同一份 `mcpServers`（resume 缺省会被 DSH 当成 `[]`，工具面会丢）。删除该服务器后，模型工具列表回到空集。

每会话一枚不透明令牌，由 Host 在打开或恢复绑定时生成，经 ACP `mcpServers[].headers` 以 `Authorization: Bearer <token>` 传入。`session/close`、`history.clear` 触发的 `delete_session`、以及进程退出时吊销。恢复会话时签发新令牌。令牌只存在于 Host 进程内存与 ACP 请求参数，禁止写入 `DSH_HOME`、SQLite、`control_store` 事件与任何日志。DSH resume 会按当次请求重新挂载 MCP，不会从会话目录恢复 headers。

`current_datetime`（可选 IANA 时区）只通过新建组件 `host_api` 的公开接口取时，`host_mcp` 不另写时钟。P2-4 起生产工具还包括 `web_search` 与 `web_fetch`，见 [`p2-keenable-rest.md`](p2-keenable-rest.md)。DSH 把 MCP 工具登记为 `mcp__<serverName>__<rawName>`。ACP 服务器名固定为 `host`，因此模型看到的生产工具名形如 `mcp__host__current_datetime`。测试工具 `needs_approval` 与 `slow_tool` 仅当 `RuntimeConfig.test_tools=True` 时注册，禁止用环境变量打开生产后门。

S3 已用 profile patch 禁用内置工具。`dsh --profile acp` 仍加载 `dsh-base` 的 `agent-instructions`。它向提示词注入 `AGENTS.md` 链，模型工具列表保持不变。S6 把它留在锁定清单之外，工具列表用例继续锁工具名。

`AcpClient` 现在对 `session/request_permission` 一律 `reject-once`。S6 的审批走 Host MCP，不改这条 DSH 权限应答。

## 非阻塞审批

DSH `dsh-mcp-client@0.4.0-alpha.1` 的 `toolCallTimeoutMs` 默认 60000。ACP 挂载 MCP 时不改该字段。需要审批的调用若阻塞等待人工决定，会撞上这 60 秒。因此 MCP 调用必须立刻返回。

状态机（每个 `invocation_id` 一条）：

1. DSH 发出 `tools/call`。Host 校验令牌与会话后分配 Host 自有 `invocation_id`（UUID）。不使用 JSON-RPC `id`，也不使用 ACP `toolCallId`。MCP `tools/call` 参数不含 `toolCallId`。ACP `session/update` 里的 `tool_call.toolCallId` 只留给关联测试观察。
2. 无需审批的工具当场经 `host_api` 执行并返回结果。需要审批的工具把记录写入内存，并向 `control_store` 写入不含令牌的审批行，然后立刻返回结构化 MCP 结果，例如 `{"status":"pending_approval","invocation_id":"..."}`。该次 MCP 调用结束，当前 `session/prompt` 继续，模型看到“待审批”后通常结束本轮。
3. 无界面客户端经 CHAT-C1 收取待审批并提交决定。S6 实现 PR 扩展契约，并用 `session.open` 的 `features` 协商 `host.approval`。新增事件 `approval.requested`，参数为 `{session_id, invocation_id, tool, arguments}`。新增方法 `approval.list` 与 `approval.resolve`。`approval.resolve` 参数为 `{session_id, invocation_id, decision, operation_id}`，`decision` 为 `approve` 或 `deny`。同一 `operation_id` 重发返回第一次结果。不做审批 UI。
4. 批准后由 `SessionManager` 发起下一轮。原 Run 已按现有规则提交 Final。会话空闲时，`SessionManager` 启动内部 continuation Run：不插入可见用户消息，向 DSH 发送 Host 持有的说明（含 `invocation_id` 与执行结果或拒绝说明），模型据此给出下一轮可见助手回复。会话忙碌时 `approval.resolve` 返回 `BUSY`。拒绝则不执行工具，continuation 只送回拒绝说明。

另外三条路都放弃。客户端在批准后再 `message.send` 时，结果能否回到模型取决于客户端是否再发。把结果塞进用户下一条消息时，批准后模型要等到用户再说话才继续。走 DSH `session/request_permission` 会阻塞工具调用并撞上 60 秒超时。选定路径是 Host 在批准时执行一次，再由 `SessionManager` 自动 continuation。该路径兼容 S4 的单活跃轮次、`DshHarness._active_run`，以及崩溃后记 `unknown` 且不重放。continuation 本身是普通 Run。进程在执行后、Final 前被杀时，该 Run 记 `unknown`，工具不重放。

`current_datetime` 不走审批。J07 的“结果进入下一轮”指同一次用户发送内，DSH 把工具结果送回模型的下一次推理。

工具输出的 UTF-8 字节数上限是 32768。超限时截断，并在末尾追加 `[truncated]`。该上限与 CHAT-C1 `message.send` 文本上限相同。

## 边界与失败

- `notifications/cancelled` 或 HTTP 连接中止：该 `invocation_id` 立刻进入终态 `cancelled`。之后的 `approval.resolve` 一律拒绝。`reply.stop` 走现有 `session/cancel`，同样取消进行中的 MCP 调用。
- 过期令牌、已关闭会话、未知会话：在任何工具副作用之前返回 HTTP 404。DSH 在会话被拒后只重发一次，且重发时 JSON-RPC `id` 不变。首次 404 不得执行处理器，因此重发最多执行一次。
- 关联：`createMcpToolDefinition` 不声明 `isConcurrencySafe`，`dsh-tools` 把未声明调用标为 exclusive，因此同一会话内 MCP 调用串行。Host 按接受顺序把第 n 个 `invocation_id` 对应到本轮第 n 条 ACP `tool_call` 更新。实现 PR 用 S3 mock 在一次响应里发两个调用，断言执行区间不重叠。
- 60 秒超时：`slow_tool` 超过 `toolCallTimeoutMs` 后，模型收到超时错误（DSH 映射为 `MCP_TIMEOUT`）。Host 将该调用标为 `timed_out`，迟到批准拒绝。
- MCP 调用中对 DSH `SIGKILL`：沿用 S4，该 Run 为 `unknown`，不自动重放工具。Host 上未完成的调用标为 `unknown`。macOS 无容器时，已被 Host 执行的副作用可能已经发生，与 ADR-0005 一致，S6 不重放。
- 幂等：已接受调用以 `invocation_id` 为键。404 路径不创建 `invocation_id`。

## 验证计划

实现 PR 增加下列用例，并登记 `testing/catalog/cases.yaml`。

| Issue #16 验收 | 用例要点 |
| --- | --- |
| J07 | 无界面客户端发送后，mock 先发 `mcp__host__current_datetime`，再根据工具结果给出含该时间的回复 |
| 同批两调用不重叠 | 一次 mock 响应发两个 `current_datetime`，记录 Host 执行起止，区间不相交 |
| 调用中取消 | `slow_tool` 进行中 `reply.stop`，DSH 终态取消，Host 不再执行，迟到批准失败 |
| 调用中 SIGKILL | 杀掉 DSH，恢复后 Run 为 `unknown`，Host 执行计数不增加 |
| 会话 404 | 吊销令牌后调用返回 404，处理器计数为 0；随后合法重试只执行一次 |
| 60 秒超时 | `slow_tool` 超过 60 秒，模型侧出现超时错误，迟到批准失败 |
| 令牌扫描 | 跑完打开、调用、关闭、清空后，在 `DSH_HOME` 与 SQLite 文件中搜不到令牌原文 |
| 工具列表 | 生产配置下 Host `tools/list` 恰好 `{current_datetime, web_search, web_fetch, todo_list, todo_add, todo_update, todo_done, todo_delete, notes_list, notes_search, notes_read, notes_create, notes_update, notes_delete, doc_list, doc_read_pages}`，模型列表恰好对应的 `mcp__host__*` 名；`test_tools=True` 时再包含两个测试工具。去掉 Host MCP 后模型列表为空 |
| 非阻塞审批 | `needs_approval` 在 60 秒内返回 pending；`approval.resolve(approve)` 后出现 continuation 助手回复，且其中含工具结果 |
