# CHAT-C1 v0

CHAT-C1 是本机对话入口的客户端与服务端契约。传输是本机 WebSocket 上的 JSON 文本帧。权威 schema 是 [`contracts/schemas/chat-c1.v0.schema.json`](../../contracts/schemas/chat-c1.v0.schema.json)。

## 规则

**R1.** 客户端发送 `{id, method, params}`。服务端用同一 `id` 回复 `{id, result}` 或 `{id, error}`。事件帧是 `{event, params}`，没有 `id`。

**R2.** 浏览器不能给 WebSocket 握手加自定义 `Authorization` 头。客户端在第一条请求 `session.open` 的 `params.token` 里提交握手令牌。服务端同时校验 HTTP `Origin`。未通过时返回 `UNAUTHORIZED`。

**R3.** `message.send` 必须带 `operation_id`。同一 `operation_id` 且同一 payload 的重发返回第一次的结果。同一 `operation_id` 但 payload 不同时返回 `CONFLICT`。未协商 `turn.queue` 时，同一会话同时只允许一个进行中的回复，忙时返回 `BUSY`。`text` 的 UTF-8 字节数不得超过 32768，超限返回 `INVALID`。

**R4.** 流式草稿通过 `message.delta` 发送。`delta` 是增量文本。`seq` 是从 1 开始、对同一 `run_id` 严格递增的整数。草稿不进入 `message.list`。

**R5.** 只有 Final 提交后的助手消息进入可见历史。`reply.terminal` 在 `status` 为 `completed` 时内联完整 `message`，且该 `message` 必须与随后的 `message.list` 一致。用户 Stop 之后的部分回复不展示：`cancelled` 的助手消息不带 `text`。

**R6.** `cancelled`、`failed`、`unknown` 的助手消息都不带 `text`。`failed` 必须带 `error: {code, message}`。终态为 `unknown` 时，对应的用户消息仍保持 `delivered`。客户端不自动重试，由用户用新的 `operation_id` 手动重发。

**R7.** 协议版本是 `CHAT-C1/v0`。`session.open` 用 `features` 做协商。新增可选字段保持向后兼容。新增方法必须经过 `features` 协商后才能使用。未协商的新方法返回 `INVALID`。服务端不得向未协商对应特性的连接发送新事件。

## 方法与事件

阶段一方法：`session.open`、`message.list`、`message.send`、`reply.stop`、`operation.get`、`state.sync`、`history.clear`、`approval.list`、`approval.resolve`。

阶段一事件：`run.started`、`message.delta`、`reply.terminal`、`state.changed`、`approval.requested`。

`approval.list` 与 `approval.resolve` 必须先协商 `host.approval`。`approval.resolve` 必须带 `operation_id`。同一 `operation_id` 重发返回第一次结果。会话忙碌时返回 `BUSY`，且不改审批行。

未协商 `session.multi` 时，一条连接只绑定 `session.open` 返回的那一个会话。除 `session.open` 外，阶段一方法都携带该 `session_id`。

`reply.stop` 与 `history.clear` 可以带可选的 `operation_id`。`reply.stop` 在取消进行中的回复时返回 `status: "cancelled"` 与对应 `run_id`。没有进行中的回复时返回 `status: "idle"`，此时 `run_id` 为 `null`。`operation.get` 的 `status` 取值是 `accepted`、`running`、`completed`、`cancelled`、`failed`、`unknown`。

## 错误码

| 代码 | 含义 |
| --- | --- |
| `BUSY` | 会话已有进行中的回复 |
| `CONFLICT` | 同一 `operation_id` 对应了不同 payload，或 harness 会话已被占用，或笔记在撤回前被外部修改 |
| `NOT_FOUND` | 会话、操作、消息、队列项或写入回执不存在 |
| `UNAVAILABLE` | 服务端或 harness 暂时不可用 |
| `UNAUTHORIZED` | 令牌或 `Origin` 校验失败 |
| `INVALID` | 请求不符合本契约，或使用了未协商的方法、字段或 `mode` |
| `INTERNAL` | 服务端遇到未分类的内部错误 |

`session.open` 在令牌或 `Origin` 失败时返回 `UNAUTHORIZED`。协议版本无法识别时返回 `INVALID`。打开或恢复 harness 会话失败时，占用映射为 `CONFLICT`，其余 harness 错误映射为 `UNAVAILABLE`。未分类异常返回 `INTERNAL`，并且不关闭 WebSocket。

`message.send` 在会话忙碌且未使用已协商的 `turn.queue` 模式时返回 `BUSY`。同一 `operation_id` 但 payload 不同时返回 `CONFLICT`。`text` 超限返回 `INVALID`。发送前 ensure 失败时，占用返回 `CONFLICT`，harness 不可用返回 `UNAVAILABLE`，未分类异常返回 `INTERNAL`。ensure 失败会把对应 Run 标为 `failed`，会话不再保持忙碌。

同一 `operation_id` 的重放只看该操作自己的第一次结果。若第一次结果是 ensure 失败的错误帧，重放返回同一错误。若第一次结果是 `accepted`，即使该 Run 随后在异步执行中失败，重放仍返回第一次的 `accepted` 结果。之后另一个操作失败，不得改变先前已成功或已接受操作的重放结果。

`history.clear` 在会话忙碌时返回 `BUSY`。打开新 harness 会话失败时返回 `UNAVAILABLE` 或 `INTERNAL`，并保留原可见历史与原 binding。只有新会话打开且 store 切换成功后，才关闭并删除旧 harness 会话。`history.clear` 提交成功后，关闭或删除旧 binding 的失败只记日志，不向调用方传播。

## `message.list` 可见性

`message.list` 只返回已经进入可见历史的消息。

- 用户消息：`role` 为 `user`，`status` 为 `delivered`，带 `text`。
- 完成的助手消息：`status` 为 `completed`，带 `text`。
- 取消、失败、未知的助手消息：可以出现在列表中，但不带 `text`。
- 进行中的草稿不出现在列表中。
- 仍在队列中的用户文本不出现在列表中。

这些规则与草稿、Final、Stop 可见性决策一致：流式文本是草稿，Final 之后才进入历史，Stop 之后的部分回复不展示。

## `state.sync` 与重连

`state.sync` 返回：

```json
{
  "session_id": "sess-1",
  "state": "idle",
  "active_run": null,
  "last_message_id": null
}
```

`state` 为 `running` 时，`active_run` 为 `{run_id, operation_id, last_seq, draft_text}`。客户端发现 `message.delta` 的 `seq` 缺口后，调用 `state.sync`，用 `draft_text` 与 `last_seq` 恢复草稿，再继续等待后续事件或 `reply.terminal`。`last_message_id` 是当前可见历史中最后一条消息的 id，没有消息时为 `null`。

## `session.multi`

协商 `session.multi` 后，同一条连接可以操作多个会话。新增方法：`session.list`、`session.create`、`session.rename`、`session.delete`。新增事件：`session.status`。

`session.list` 的参数是空对象，结果是 `{sessions}`。每项为 `{session_id, title, status}`，`status` 为 `idle`、`running` 或 `pending_approval`。

`session.create` 必须带 `operation_id`，可以带 `title`。`session.rename` 必须带 `session_id`、`title` 与 `operation_id`。`session.delete` 必须带 `session_id` 与 `operation_id`。同一 `operation_id` 重发返回第一次结果。

协商后，后续方法可以用任意已存在的 `session_id`。`session.open` 把焦点会话设为打开的会话。之后一次带 `session_id` 的成功方法把焦点改到该会话。完整流式事件只发给焦点会话：`run.started`、`message.delta`、`reply.terminal`、`state.changed`，以及该会话上的 `queue.updated`、`tool.progress`、`note.written`。跨会话只推送轻量事件 `session.status`。`session.status` 的 `status` 为 `running`、`pending_approval`、`idle`、`renamed` 或 `deleted`。`renamed` 必须带 `title`。会话出现待审批时，`session.list` 与 `session.status` 置为 `pending_approval`。协商 `session.multi` 的连接若焦点不在该会话，只收到 `session.status`，不收到该会话的 `approval.requested`。

未协商时，请求其他 `session_id` 仍返回 `NOT_FOUND`，新方法返回 `INVALID`，也不接收 `session.status`。若绑定会话（包括 `sess-1`）被删除，旧客户端之后对该 `session_id` 的方法返回 `NOT_FOUND`，连接保持打开，且收不到该会话的流式事件。

## `turn.queue`

协商 `turn.queue` 后，`message.send` 可以带可选 `mode`。`mode` 为 `queue` 时，若会话正在回复，服务端把该文本放入队列并返回 `{session_id, operation_id, queue_id, status: "queued", position}`，不启动新 Run。会话空闲时，`queue` 与省略 `mode` 一样立即发送。`mode` 为 `interrupt` 时，若会话正在回复，服务端先按 Stop 规则取消当前回复，再发送新文本。取消后的助手消息不带 `text`。

新增方法：`queue.list`、`queue.edit`、`queue.cancel`。新增事件：`queue.updated`，参数为 `{session_id, items}`。队列项为 `{queue_id, operation_id, text, position}`，`position` 从 1 开始。`queue.edit` 与 `queue.cancel` 必须带 `operation_id`。入队文本与 `queue.edit` 的 `text` 同样遵守 32768 字节上限，超限返回 `INVALID`。当前 Run 以 Final 完成后，服务端按队列顺序自动拉起下一项。`reply.stop` 取消当前回复后不自动拉起队列。

未协商时，带 `mode` 的 `message.send` 与队列方法返回 `INVALID`。忙时省略 `mode` 的 `message.send` 仍返回 `BUSY`。

## `tool.progress`

协商 `tool.progress` 后，服务端可以发送 `tool.progress`。参数为 `{session_id, run_id, invocation_id, tool, status, elapsed_ms, arguments, result_summary}`。`status` 为 `started`、`running`、`completed` 或 `failed`。`arguments` 最多 16 个属性，键长 1 到 64，值只能是字符串、数字、布尔或 `null`，字符串值最长 256。`result_summary` 是脱敏后的结果摘要，最长 512，进行中可以为空字符串。该事件由 Host 发出，不携带 DSH 内部更新格式。未协商时服务端不发送该事件。

## `note.undo`

协商 `note.undo` 后，新建笔记成功时服务端发送 `note.written`，参数为 `{session_id, write_id, path, summary, sha256}`。`sha256` 是写入内容的 64 位小写十六进制摘要。

`note.undo` 必须带 `session_id`、`write_id` 与 `operation_id`。成功结果为 `{session_id, write_id, status: "undone"}`。同一 `operation_id` 重发返回第一次结果。文件内容与写入时的 `sha256` 不一致时返回 `CONFLICT`，并且不删除该文件。未知 `write_id` 返回 `NOT_FOUND`。未协商时 `note.undo` 返回 `INVALID`，服务端不发送 `note.written`。

两个不同 `operation_id` 同时撤回同一 `write_id` 时，先完成的一次删除文件并返回 `undone`，后完成的一次也返回 `undone`，不再次删除。同一 `write_id` 在撤回后再次 `note.written` 会重新登记该回执；之后的 `note.undo` 按新写入的 `sha256` 校验。

## 版本与兼容

客户端在 `session.open` 中发送 `protocol: "CHAT-C1/v0"`。服务端在结果中回写同一版本。无法识别的版本返回 `INVALID`。

服务端可以忽略自己不认识的可选请求字段。客户端必须忽略自己不认识的结果字段与事件字段。新增方法不得在未协商的情况下对旧客户端变成必选路径。未请求新 `features` 的客户端，其阶段一方法、事件、错误码与单会话锁定行为保持不变。
