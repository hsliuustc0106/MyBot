# CHAT-C1 v0

CHAT-C1 是本机对话入口的客户端与服务端契约。传输是本机 WebSocket 上的 JSON 文本帧。权威 schema 是 [`contracts/schemas/chat-c1.v0.schema.json`](../../contracts/schemas/chat-c1.v0.schema.json)。

## 规则

**R1.** 客户端发送 `{id, method, params}`。服务端用同一 `id` 回复 `{id, result}` 或 `{id, error}`。事件帧是 `{event, params}`，没有 `id`。

**R2.** 浏览器不能给 WebSocket 握手加自定义 `Authorization` 头。客户端在第一条请求 `session.open` 的 `params.token` 里提交握手令牌。服务端同时校验 HTTP `Origin`。未通过时返回 `UNAUTHORIZED`。

**R3.** `message.send` 必须带 `operation_id`。同一 `operation_id` 且同一 payload 的重发返回第一次的结果。同一 `operation_id` 但 payload 不同时返回 `CONFLICT`。阶段一同一会话同时只允许一个进行中的回复，忙时返回 `BUSY`。`text` 的 UTF-8 字节数不得超过 32768，超限返回 `INVALID`。

**R4.** 流式草稿通过 `message.delta` 发送。`delta` 是增量文本。`seq` 是从 1 开始、对同一 `run_id` 严格递增的整数。草稿不进入 `message.list`。

**R5.** 只有 Final 提交后的助手消息进入可见历史。`reply.terminal` 在 `status` 为 `completed` 时内联完整 `message`，且该 `message` 必须与随后的 `message.list` 一致。用户 Stop 之后的部分回复不展示：`cancelled` 的助手消息不带 `text`。

**R6.** `cancelled`、`failed`、`unknown` 的助手消息都不带 `text`。`failed` 必须带 `error: {code, message}`。终态为 `unknown` 时，对应的用户消息仍保持 `delivered`。客户端不自动重试，由用户用新的 `operation_id` 手动重发。

**R7.** 协议版本是 `CHAT-C1/v0`。`session.open` 用 `features` 做协商。新增可选字段保持向后兼容。新增方法必须经过 `features` 协商后才能使用。

## 方法与事件

方法有九个：`session.open`、`message.list`、`message.send`、`reply.stop`、`operation.get`、`state.sync`、`history.clear`、`approval.list`、`approval.resolve`。

事件有五个：`run.started`、`message.delta`、`reply.terminal`、`state.changed`、`approval.requested`。

`approval.list` 与 `approval.resolve` 必须先在 `session.open` 的 `features` 中协商 `host.approval`。`approval.resolve` 必须带 `operation_id`。同一 `operation_id` 重发返回第一次结果。会话忙碌时返回 `BUSY`，且不改审批行。

除 `session.open` 的请求参数外，每个方法和每个事件都携带 `session_id`。阶段一只有一个默认会话。保留该字段是为了以后支持多会话时不改 v0 的字段集合。

`reply.stop` 与 `history.clear` 可以带可选的 `operation_id`。`reply.stop` 在取消进行中的回复时返回 `status: "cancelled"` 与对应 `run_id`。没有进行中的回复时返回 `status: "idle"`，此时 `run_id` 为 `null`。`operation.get` 的 `status` 取值是 `accepted`、`running`、`completed`、`cancelled`、`failed`、`unknown`。

## 错误码

| 代码 | 含义 |
| --- | --- |
| `BUSY` | 会话已有进行中的回复 |
| `CONFLICT` | 同一 `operation_id` 对应了不同 payload |
| `NOT_FOUND` | 会话、操作或消息不存在 |
| `UNAVAILABLE` | 服务端或 harness 暂时不可用 |
| `UNAUTHORIZED` | 令牌或 `Origin` 校验失败 |
| `INVALID` | 请求不符合本契约 |

## `message.list` 可见性

`message.list` 只返回已经进入可见历史的消息。

- 用户消息：`role` 为 `user`，`status` 为 `delivered`，带 `text`。
- 完成的助手消息：`status` 为 `completed`，带 `text`。
- 取消、失败、未知的助手消息：可以出现在列表中，但不带 `text`。
- 进行中的草稿不出现在列表中。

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

## 版本与兼容

客户端在 `session.open` 中发送 `protocol: "CHAT-C1/v0"`。服务端在结果中回写同一版本。无法识别的版本返回 `INVALID`。

服务端可以忽略自己不认识的可选请求字段。客户端必须忽略自己不认识的结果字段与事件字段。新增方法不得在未协商的情况下对旧客户端变成必选路径。
