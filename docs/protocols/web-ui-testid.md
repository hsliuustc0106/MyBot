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

启动参数从 URL 查询串读取：`token` 与可选的 `ws`。读完后用 `history.replaceState` 去掉可见地址里的 `token`。页面脚本不得写死服务端地址或令牌。
