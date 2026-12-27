# ADR-0009：自管待办由 `todo_store` 单独落盘

- 状态：已接受
- 日期：2026-12-27
- 切片：P2-5

## 背景

个人助理要在本机记录、筛选、完成和删除待办。这些数据不是会话可见历史，也不能写进 `control_store`。ADR-0001 要求每份状态只有一个写者。Issue #49 要求待办落在 `data_dir`，并与 `control_store` 分开。

## 决策

- 新建组件 `todo_store`，作为 `data_dir/todos.sqlite` 里 `todos` 表的唯一写者。
- 字段为 `id`、`title`、`notes`、`status`（`open` 或 `done`）、可选 `due_at`、`priority`（`low`、`normal`、`high`）、`created_at`、`updated_at`。`title` 最长 200 字符，`notes` 最长 4000 字符，超限拒绝。批量删除与更新在同一事务里完成。
- `host_api` 通过 `todo_store.api` 实现 `todo_list`、`todo_add`、`todo_update`、`todo_done`、`todo_delete`。前四个直通。`todo_delete` 走现有 `host.approval`，未批准前不删行。`session_manager` 不依赖 `todo_store`。
- Gateway 提供只读 HTTP 查询 `GET /todos` 与 `GET /todos/due`。这两条路径在 `_process_request` 里先于 WebSocket Origin 检查返回，只接受 `Authorization: Bearer` 本机令牌，不接受查询参数里的 token。本切片不改 CHAT-C1 schema。
- Web UI 渲染留给 P2-6。

## 后果

- 重启服务后待办仍在 `todos.sqlite`。`control_store` 继续只保存会话历史与审批行。
- P2-6 可以直接读 Gateway 查询接口，不必经过模型。
- `todo_delete` 的批准与拒绝复用 S6 的非阻塞审批与 continuation。

## 备选

- 把待办写入 `control_store`：会把个人待办和会话历史绑在同一个写者上，违反本切片的分离要求。
- 用 Markdown 文件保存待办：筛选逾期与并发更新更难做成稳定契约。
- 给 CHAT-C1 增加待办方法：P2-1 正在改同一份 schema，本切片改走独立 HTTP 查询。
