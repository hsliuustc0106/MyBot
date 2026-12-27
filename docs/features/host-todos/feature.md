# 功能：自管待办与提醒

- 状态：已实现
- 切片：P2-5
- 相关 issue：#49

## 目标

用户可以通过助手增改查、完成待办。删除要经过人工审批。重启后数据仍在。Gateway 提供不经过模型的只读列表，供后续 Web UI 展示。

## 范围

做：

- `todo_store` 在 `data_dir/todos.sqlite` 持久化待办。
- Host MCP 工具：`todo_list`、`todo_add`、`todo_update`、`todo_done` 直通；`todo_delete` 走 `host.approval`。
- `todo_list` 可按状态、是否到期、是否逾期筛选。
- Gateway `GET /todos` 与 `GET /todos/due` 只读查询。

不做：

- macOS 提醒事项或日历权限。
- 系统推送与定时拉起 Agent。
- Web UI 渲染。
- 改 CHAT-C1 schema。

## 验收

1. 助手经 Host MCP 增改查并完成待办，重启后记录仍在。
2. `todo_delete` 未批准时不删行；批准后删除。
3. archgate 通过单一写者与依赖声明。
4. 登记的 L1/L2 用例通过。

## 未决

- P2-6 再接待办面板与到期提示。
