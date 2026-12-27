# ADR-0008：P2-2 采用单进程按 sessionId 多路复用 DSH

- 状态：已接受
- 日期：2026-12-27
- 切片：P2-0

## 背景

阶段二要做多会话并行。固定版本 `@deepseek-ai/dsh@0.4.0-alpha.1` 能否在同一进程里真并发、以及单会话取消会不会串扰，事先没有实测。Issue #44 要求先按 S7 的方式测量，再决定 P2-2 的进程模型。

候选有两个：单进程按 `sessionId` 多路复用，或每个活跃会话一个 DSH 子进程池。

## 决策

P2-2 采用单进程按 `sessionId` 多路复用。

实测见 [`docs/design/p2-dsh-concurrency.md`](../design/p2-dsh-concurrency.md)。在 Linux x86_64、Node `24.22.3`、现有 `llm_mock` 上，5 次重复得到：

- 同一进程两次 `session/new` 得到不同 `sessionId`，两次 prompt 的用户文本不交叉。
- 两个会话同时 `session/prompt` 时，stall 释放前 LLM mock 都收到 2 条请求。第二条请求到达时间中位数 20.6 ms，范围 20.4–44.7 ms。
- 两次 0.2 s `slow_success` 的串行墙钟中位数 498.9 ms，并发墙钟中位数 238.2 ms。
- 只取消会话 A 时，A 的 `stopReason` 为 `cancelled`，B 在 stall 释放后仍以 `end_turn` 完成。
- 对 DSH `SIGKILL` 后，该进程上两个进行中的 prompt 都失败。

Issue #44 的判定是：双会话真并发且取消不串扰，则选单进程多路复用。测量满足这两条。

本切片不改 `DshHarness` 的单活跃回合实现。按 `sessionId` 分发 update、并发 prompt 与按会话取消，属于 P2-2。

## 后果

- P2-2 继续只拉起一个 DSH 子进程，`children.json` 仍以 `dsh` 为默认 key，但登记格式改为按 key 维护，便于以后若再引入更多子进程。
- 单进程崩溃会同时打断该进程上的全部会话。启动回收与 resume 仍按现有路径处理。
- `session/list` 在本次实测中返回空列表，不能当作已打开会话的权威来源。
- 空闲 DSH RSS 中位数 235456 KiB。单进程避免了按会话复制这份常驻内存。

## 备选

- 每活跃会话独立 DSH 子进程池：能把崩溃影响面缩到单会话，但本次测量没有出现串行或取消串扰，因此不采用。若后续固定版本失去并发或取消隔离，再开 ADR 重评。
- 维持阶段一单会话、不做并行：无法满足阶段二目标。
