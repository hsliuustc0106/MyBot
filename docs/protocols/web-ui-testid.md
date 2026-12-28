# Web UI `data-testid` 约定

S5 对话入口用稳定的 `data-testid` 给 Playwright 定位。新增控件时沿用同一套名字，不要改已有取值。

| `data-testid` | 位置 |
| --- | --- |
| `chat-thread` | 消息流容器 |
| `message-<role>-<index>` | 一条消息。`role` 为 `user` 或 `assistant`。`index` 从 0 起，按当前可见顺序编号。流式草稿占用下一个助手序号 |
| `message-state` | 助手消息状态文案：`流式中` / `已完成` / `已取消` / `失败` / `未知`。`unknown` 终态在界面上显示 `结果未知` |
| `composer-input` | 底部输入框 |
| `composer-send` | 空闲时的发送按钮 |
| `composer-stop` | 流式进行中替换发送按钮的停止按钮 |
| `connection-status` | 顶栏连接状态 |
| `time-separator` | 消息流中的时间分隔 |
| `history-clear` | 清空当前会话可见历史 |
| `composer-retry` | 发送失败后的重试条 |
| `message-resend` | `unknown` 终态的手动重发 |
| `session-sidebar` | 左侧多会话栏 |
| `session-create` | 新建会话 |
| `session-item` | 一条会话。带 `data-session-id` |
| `session-switch` | 切换到该会话 |
| `session-badge` | 会话徽标：`运行中` / `待审批` / `未读` |
| `session-rename` | 开始内联重命名 |
| `session-rename-input` | 内联重命名输入框 |
| `session-delete` | 请求删除会话 |
| `session-delete-confirm` | 删除确认层 |
| `session-delete-yes` | 确认删除 |
| `session-delete-no` | 取消删除 |
| `approval-card` | 待审批卡片 |
| `approval-tool` | 审批工具名 |
| `approval-args` | 目标路径或参数摘要 |
| `approval-impact` | 一句话影响说明 |
| `approval-approve` | 批准 |
| `approval-reject` | 拒绝 |
| `note-card` | 笔记写入卡片 |
| `note-path` | 笔记路径 |
| `note-summary` | 笔记摘要 |
| `note-undo` | 一键撤回 |
| `note-state` | 撤回成功后的状态 |
| `note-undo-error` | 外部修改导致的冲突提示 |
| `tool-row` | 默认折叠的工具执行行 |
| `tool-row-toggle` | 展开或收起工具行 |
| `tool-row-detail` | 展开后的入参与脱敏结果 |
| `composer-queue` | 运行中将输入排入队列 |
| `composer-interrupt` | 打断当前回复并发送 |
| `queue-bar` | 排队条 |
| `queue-item` | 一条排队项 |
| `queue-edit` | 编辑排队文本 |
| `queue-cancel` | 取消排队项 |
| `todo-panel` | 待办面板 |
| `todo-item` | 一条待办 |
| `todo-complete` | 勾完待办 |
| `todo-due-banner` | 到期提醒横幅 |

启动参数从 URL 查询串读取：`token` 与可选的 `ws`。读完后用 `history.replaceState` 去掉可见地址里的 `token`。页面脚本不得写死服务端地址或令牌。待办查询走同源 `GET /todos` 与 `GET /todos/due`，勾完走 `POST /todos/<id>/done`，均使用 `Authorization: Bearer` 本机令牌。
