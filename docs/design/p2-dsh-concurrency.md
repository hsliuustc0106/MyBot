# P2-0 DSH 多会话并发实测与底盘收口

对照 [Issue #44](https://github.com/hsliuustc0106/MyBot/issues/44)。本文记录固定版本 `@deepseek-ai/dsh@0.4.0-alpha.1` 的四组实测，以及本切片落地的底盘约束。进程模型结论见 [ADR-0008](../adr/0008-dsh-session-multiplex.md)。

## 实验环境

- 运行时：本仓库固定的 `@deepseek-ai/dsh@0.4.0-alpha.1` 与补丁
- Node：`24.22.3`
- 主机：Linux x86_64，4 核
- 模型：现有 `llm_mock`，绑定 `127.0.0.1`
- 客户端：同一 `DshHarness` 进程上的 ACP `session/new`、`session/prompt`、`session/cancel`
- 计时：`time.monotonic()`，单位毫秒
- 重复：每组 5 次。下文给出中位数与范围

`DshHarness.start_turn` 仍按单活跃回合实现。并发探测直接走同一 ACP 客户端，避免把包装层的单回合状态误当成 DSH 能力。

复现命令：

```bash
PYTHONPATH=components:. uv run python components/provider_dsh/tests/probe_dsh_concurrency.py
```

## 用例 1：同进程双会话隔离

同一 DSH 进程连续两次 `session/new`。5 次都得到两个不同的 `sessionId`。随后分别发送 `remember-alpha` 与 `remember-beta`。两次 prompt 都返回 `end_turn`。LLM mock 收到的用户文本分别包含对应提示词，没有任何一条请求同时包含两个提示词。

打开两个会话的耗时：

- 67.4 ms
- 65.8 ms
- 77.4 ms
- 67.1 ms
- 82.6 ms

中位数 67.4 ms，范围 65.8–82.6 ms。

`session/list` 在这 5 次里都返回空列表。后续实现不得把该接口当作已打开会话的权威来源。

## 用例 2：并发 `session/prompt`

两个会话同时 prompt，LLM mock 对两次请求都使用 `stall`。判定真并发的标准是：在释放 stall 之前，mock 已经收到 2 条请求。

5 次都在释放前收到 2 条请求。第二条请求到达时间：

- 20.5 ms
- 20.4 ms
- 20.6 ms
- 31.0 ms
- 44.7 ms

中位数 20.6 ms，范围 20.4–44.7 ms。

另用 `slow_success`、延迟 0.2 s 对照串行与并发墙钟。串行两次 prompt 的墙钟：

- 496.4 ms
- 512.6 ms
- 498.9 ms
- 498.7 ms
- 528.3 ms

中位数 498.9 ms，范围 496.4–528.3 ms。

并发两次 prompt 的墙钟：

- 233.8 ms
- 238.5 ms
- 239.8 ms
- 237.5 ms
- 238.2 ms

中位数 238.2 ms，范围 233.8–239.8 ms。并发墙钟接近单次 0.2 s 延迟，串行墙钟接近两次延迟之和。限制因素是 mock 的固定延迟，不是 DSH 把两个会话排成单队列。

并发期间 `session/update` 按 `sessionId` 分开计数，两个会话各 4 条。空闲 DSH 进程 RSS 中位数 235456 KiB。

当会话 A 仍处于 stall 时，会话 B 的独立 `success` prompt 仍能完成。5 次里 B 的耗时为 29.1、17.5、18.7、31.7、19.6 ms，且 A 在 B 返回时仍未结束。

## 用例 3：单会话 `session/cancel` 隔离

两个会话同时 stall，且 stall 释放后 mock 返回 success。两条 LLM 请求都到达后，只对会话 A 发 `session/cancel`。

5 次里，A 都在释放 stall 之前结束，`stopReason` 为 `cancelled`。取消到 A 结束的时间：

- 10.0 ms
- 7.6 ms
- 7.6 ms
- 13.1 ms
- 8.0 ms

中位数 8.0 ms，范围 7.6–13.1 ms。

同一时刻 B 仍未结束。释放 stall 之后，B 的 `stopReason` 都是 `end_turn`。取消 A 没有把 B 一并取消，也没有让 B 的 prompt 失败。

第一次探测曾在 stall 释放后让 mock 返回 499。那种失败来自 mock 脚本，不能当成取消串扰。正式记录只采用 stall 后 success 的结果。

## 用例 4：单进程异常退出影响面

两个会话的 prompt 已经到达 LLM mock 后，对 DSH 发 `SIGKILL`。5 次里两个 prompt 都失败，错误为 harness unavailable，进程退出。从 kill 到两个 waiter 返回的时间：

- 55.8 ms
- 50.6 ms
- 48.3 ms
- 67.5 ms
- 44.0 ms

中位数 50.6 ms，范围 44.0–67.5 ms。单进程模型下，DSH 崩溃会同时打断该进程上的全部会话。这是共享进程的代价，由启动回收与 `resume` 路径处理，不改变本切片的进程模型选择。

第 3 次试验在 kill 前只观察到 1 条 LLM 请求，另外 4 次观察到 2 条。无论 kill 前有几条请求，两个 waiter 都失败。

## 结论

固定版本 DSH 在同一进程内可以同时打开两个会话，并发 `session/prompt` 是真并发，单会话 `session/cancel` 不波及另一会话。按 Issue #44 的判定，P2-2 采用单进程按 `sessionId` 多路复用。`DshHarness` 当前仍是单活跃回合，多路复用改造属于 P2-2，不在本切片实现。

## 底盘约束

- `resume_session` 只在 `HarnessNotFound` 时新建 binding。`HarnessSessionOwned` 与 `HarnessUnavailable` 向上抛出，不改写 `harness_bindings`。
- DSH 子进程环境只保留 `PATH`、`HOME`、`DSH_HOME`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_API_KEY`、`LANG`、`LC_ALL`。`stderr` 进入上限 8192 字节的环形缓冲，并抹掉 API key。
- `data_dir`、`dsh-home`、`children.json` 必须不是符号链接，且属主为当前用户。
- Gateway 令牌用 `secrets.compare_digest` 比较。WebSocket `Origin` 必须是 `http://127.0.0.1:<监听端口>` 或 `http://localhost:<监听端口>`。
- `message.send` 文本上限 32768 字节，超限返回 `INVALID`。工具输出超过同一上限时截断，并追加 `[truncated]`。
- `children.json` 按 key 维护，默认 key 为 `dsh`。登记发生在 harness 启动之后，注销发生在 harness 停止之后。读取时仍接受旧的列表格式，写入只使用按 key 的对象。
- `events` 表保留 7 天。启动恢复时删除过期行，但每个会话最新一条 `history.clear.phase3` 留下，因为 `last_terminal_run` 仍读取它。
