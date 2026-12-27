# P2-4 Keenable REST 与 Host 网页工具

对照 [Issue #48](https://github.com/hsliuustc0106/MyBot/issues/48)。开工时按 Keenable 官方文档核对： [API reference](https://docs.keenable.ai/api-reference)、[Search](https://docs.keenable.ai/api-reference/search)、[Fetch POST](https://docs.keenable.ai/api-reference/fetch-post)、[Rate limits](https://docs.keenable.ai/rate-limits)、[Errors](https://docs.keenable.ai/errors)。

## 官方契约（已核实）

基址是 `https://api.keenable.ai`。搜索与抓取各有带 Key 路径与 keyless 公共路径。参数与响应形状相同。`GET /v1/fetch` 已弃用，本切片只用 `POST`。

| 用途 | 带 Key | keyless |
| --- | --- | --- |
| 搜索 | `POST /v1/search` | `POST /v1/search/public` |
| 抓取 | `POST /v1/fetch` | `POST /v1/fetch/public` |

带 Key 时请求头为 `X-API-Key`。`Authorization: Bearer` 官方也接受，本仓库只发 `X-API-Key`。无 Key 时走 `/public`，必须带 `X-Keenable-Title`。缺该头时官方返回 `400` 与 `Missing app identifier`。本仓库固定发送 `X-Keenable-Title: MyBot`。

搜索请求体至少含 `query`。本切片可转发 `site`、`published_after`、`published_before`、`max_results`（官方范围 1 到 50）。成功响应含 `query`、`mode`、`results[]`。每条结果含 `title`、`url`，可选 `snippet`、`published_at`、`acquired_at`。

抓取请求体至少含 `urls`（带 Key 最多 20 条，keyless 最多 10 条）。本切片每次只发 1 条。`content.max_chars` 限制返回 Markdown 字符数。成功时 `results[0]` 含 `url`、`content`，可选 `title`、`truncated`、`status`。单 URL 非法或指向私网时，官方对单条调用返回 `400` 或 `403`。

错误体含稳定 `code`、`retryable`。限流为 HTTP `429`，并带 `Retry-After` 与 `retry_after_seconds`。keyless 按出口 IP 共享每秒与每小时额度，额度可能调整。带 Key 时默认每组织每秒 10 次，无每小时上限。

## Host 封装

不把 `https://api.keenable.ai/mcp` 挂进 DSH `mcpServers`。`host_api` 用上述 REST 调用 Keenable。`HostMcpServer` 仍是唯一工具面。生产工具为 `current_datetime`、`web_search`、`web_fetch`，以及自管待办工具 `todo_list`、`todo_add`、`todo_update`、`todo_done`、`todo_delete`。`web_search` 与 `web_fetch` 只读，不走审批。

`KEENABLE_API_KEY` 只在 Host 进程读取，经 `X-API-Key` 发给 Keenable。禁止写入 DSH 环境、日志、SQLite 与工具返回。`MYBOT_KEENABLE_BASE_URL` 可把基址指到本机 mock，供 CI 离线测试。未设置时使用官方基址。

`web_search` 参数：`query` 必填；`site`、`published_after`、`published_before`、`max_results` 可选。`max_results` 缺省 5，上限 10。返回精简 JSON：标题、URL、时间、摘要。

`web_fetch` 参数：`url` 必填。真正抓取发生在 Keenable 一侧，Host 不直连目标站点。Host 在发出请求前做预检：只允许 `http` 与 `https`，拒绝 `localhost`、回环、RFC1918、link-local，以及一切非全局地址（含 `100.64.0.0/10` 与 IPv4-mapped 回环）。主机名先解析，任一地址非全局即拒绝。预检解析出的 IP 不会钉扎到后续连接。Keenable 返回的最终 `url` 再用同一规则校验，不通过则丢弃该结果并返回 `rejected_url`。请求超时 20 秒。返回 Markdown 硬上限 20000 字符，超出截断并标记 `truncated`。Host MCP 仍执行既有 32768 字节载荷上限。Keenable HTTP 客户端不跟随任何重定向，301/302/303/307/308 一律映射为 `upstream`。

`429` 映射为 `rate_limited`。超时映射为 `timeout`。其余上游失败映射为 `upstream`。URL 拒绝映射为 `rejected_url`。上述错误以工具结果返回，不中断会话。

工具进度事件 `tool.progress` 属于并行切片 P2-1。本切片只在 `HostMcpServer` 保留 Host 侧订阅钩子，不改 CHAT-C1 schema。
