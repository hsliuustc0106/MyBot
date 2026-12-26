# S7 本机一键启动、进程生命周期与回收

对照 [Issue #17](https://github.com/hsliuustc0106/MyBot/issues/17)。本文先记录父进程 `SIGKILL` 的实测，再定启动、单实例、优雅退出与孤儿回收方案。实现另开本切片 PR。

## 父进程 SIGKILL 实测

Issue 要求先验证文档中的说法：DSH 在 stdin EOF 时自行退出。若该说法在父进程被 `SIGKILL` 时成立，孤儿回收的需求会变小，但仍不能当作唯一保证。

实验环境：本仓库固定的 `@deepseek-ai/dsh@0.4.0-alpha.1` 与补丁运行时，Node `24.22.3`，Linux x86_64。父进程用 `provider_dsh` 的 `DshHarness` 经 stdio 拉起 `dsh --profile acp`，打开会话后由外部对父进程发 `SIGKILL`。计时从父进程被杀开始，轮询间隔 5 ms。会话锁用对 `session.lock` 的非阻塞 `flock(LOCK_EX)` 探测。恢复路径是再起一个 `DshHarness` 并对同一 binding 做 `session/resume`。

### 真实 DSH：空闲会话

连续 5 次，父进程被 `SIGKILL` 后 DSH 均自行退出。退出耗时：

- 46.1 ms
- 41.0 ms
- 51.1 ms
- 46.0 ms
- 46.0 ms

中位数 46.0 ms，范围 41.0–51.1 ms。退出后 `session.lock` 不再被占用，随后 `session/resume` 成功。

一次完整观察（空闲会话）：

```
parent_pid=2305 dsh_pid=2309
cmdline=node .../dsh --profile acp
before: dsh_alive=true lock_held=true
after parent SIGKILL: dsh_exited=true wait_s=0.05 lock_held=false resume_ok=true
```

### 真实 DSH：进行中的一轮

LLM mock 使用 `stall`，父进程在模型请求已到达后被 `SIGKILL`。两次观察里 DSH 均在约 100 ms 内退出（该组轮询间隔 50 ms），锁释放，`session/resume` 成功。

```
mode=mid_turn dsh_exited=true wait_s=0.10 lock_held=false resume_ok=true
mode=mid_turn dsh_exited=true wait_s=0.10 lock_held=false resume_ok=true
```

### 故意滞留的子进程

另起一个忽略 stdin EOF、忽略 `SIGHUP`、并持有排他 `flock` 的子进程。父进程被 `SIGKILL` 后等待 3.0 s，子进程仍存活，被重新挂到 PID 1，锁仍被占用。

```
linger child_pid=2452
after 3.008 s: child_alive=true lock_held=true ppid=1 exited=false
```

### 真实 DSH 被 SIGSTOP 后再杀父进程

先对 DSH 发 `SIGSTOP`，再 `SIGKILL` 父进程，等待 1.0 s。DSH 仍在，`/proc/<pid>/stat` 状态为 `T`，`session.lock` 仍被占用。此时新的 DSH 对该 binding 执行 `session/resume`，得到 `SESSION_ALREADY_OWNED`。

```
dsh_alive_after_parent_sigkill_while_stopped=true
proc_state=T
lock_held=true
resume=SESSION_ALREADY_OWNED
```

### 结论

当前固定版本的 DSH 在父进程被 `SIGKILL`、stdin 出现 EOF 时，通常会在几十毫秒内自行退出并释放会话锁。空闲会话与进行中的一轮都观察到这一行为。

这不能取消孤儿回收。DSH 若被暂停、卡在无法处理 EOF 的状态，或将来版本不再于 EOF 时退出，旧进程会继续持有 `session.lock`，重启后的 `resume` 会被拒绝。S7 因此同时做两件事：依赖 DSH 在常见崩溃路径上自行退出，并在启动时按记录核对后回收仍存活的孤儿。

## 启动命令

命令名定为 `mybot`。入口是 `pyproject.toml` 的 `[project.scripts]`：

```
uv run mybot start
```

`start` 的选项：

| 选项 | 默认 | 含义 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 只允许 loopback。其他值立即失败 |
| `--port` | `0` | `0` 表示由操作系统分配空闲端口 |
| `--data-dir` | 见下一节 | 覆盖应用数据目录 |
| `--no-open` | 关闭 | 不打开浏览器。`MYBOT_NO_OPEN=1` 同样跳过 |

每次启动生成高熵令牌（`secrets.token_urlsafe(32)`）。令牌放进浏览器 URL 的查询参数，供 Web UI 读取后从地址栏去掉。令牌只存在于进程内存与该次启动的 URL。禁止写入 SQLite、禁止写入日志文件与 logger 输出。用户需要时，stdout 可以打印带令牌的 URL。结构化日志只记录 host 与 port。

默认打开浏览器：`webbrowser.open`。无界面与测试使用 `--no-open` 或 `MYBOT_NO_OPEN=1`。

Gateway 与 Host MCP 都只绑定 `127.0.0.1`。静态 UI 来自已构建的 `tmp/web-ui`，可用 `MYBOT_WEB_UI_DIR` 覆盖。

## 应用数据目录

未指定 `--data-dir` 且未设置 `MYBOT_DATA_DIR` 时：

- macOS：`~/Library/Application Support/MyBot`
- Linux：`${XDG_DATA_HOME:-~/.local/share}/mybot`

`--data-dir` 优先于 `MYBOT_DATA_DIR`。

目录布局：

```
<data-dir>/
  control.sqlite
  dsh-home/
  workspace/
  instance.lock
  children.json
  mybot.log
```

`dsh-home` 权限为 `0700`。`children.json` 只记录子进程标识，不含令牌与模型密钥。`mybot.log` 同样不含这些秘密，也不含 `DSH_HOME` 内容。

## 单实例锁

同一数据目录只允许一个服务端。启动时对 `<data-dir>/instance.lock` 做非阻塞排他 `fcntl.flock`。锁文件描述符在进程存活期间保持打开。进程退出或被 `SIGKILL` 后，内核释放该锁。

第二个实例拿不到锁时立即以非零状态退出，并打印明确错误，说明该数据目录已被占用。

## 优雅退出

收到 `SIGTERM` 或 `SIGINT` 后：

1. 停止接受新的 HTTP 与 WebSocket 请求。
2. 取消进行中的一轮，关闭已打开会话，走现有 Session Manager 关闭路径。
3. 结束 DSH 子进程。
4. 停止 Host MCP。
5. 关闭 SQLite。
6. 清空 `children.json` 中本进程的记录。
7. 释放单实例锁。

现有 `python -m runtime` 仍留给测试夹具。产品入口是 `mybot start`。

## 孤儿回收

`runtime` 在拉起 DSH 后，把 `(pid, start_time, cmdline)` 写入 `children.json`。`start_time` 在 Linux 取 `/proc/<pid>/stat` 的启动时钟，在 macOS 取 `ps` 的 `lstart`。`cmdline` 用于确认仍是当初那个 DSH 或测试替身子进程。

启动顺序：

1. 取得单实例锁。
2. 读取 `children.json`。
3. 对每条记录：若 PID 已不存在，丢弃记录。若 PID 仍在，但 `start_time` 或 `cmdline` 与记录不符，视为 PID 已被复用，不发送信号。若三者都匹配，先 `SIGTERM`，宽限期后仍存活再 `SIGKILL`。
4. 装配 runtime，执行 `startup_recover`，把进行中的 Run 标为 `unknown`。
5. 启动新的 DSH，按已有 binding 做 `resume`。

回收必须发生在新的 DSH `resume` 之前。否则旧进程仍持锁时，`resume` 会得到 `SESSION_ALREADY_OWNED`。当前 Session Manager 在 resume 失败时会改开新会话，这会丢掉 DSH 侧记忆。先回收再恢复，才能让验收里的继续对话走原会话。

不扫描整机进程表。只核对本数据目录登记过的子进程。

## 模型配置

阶段一只从环境变量读取模型配置：

- `DEEPSEEK_API_KEY`：传给 DSH 进程环境，不写 SQLite，不写日志。
- `DEEPSEEK_BASE_URL` 或 `MYBOT_LLM_BASE_URL`：模型 HTTP 入口。缺省为 DeepSeek 官方地址。测试把 mock 地址放进 `MYBOT_LLM_BASE_URL`。

选用环境变量而不是 macOS Keychain，是因为 Keychain 只覆盖 macOS，还要处理签名与权限提示。Issue #17 把 Keychain 之外的凭证后端列在范围外，并把 Keychain 本身留作开放问题。环境变量足够让阶段一在本机启动，并且密钥可以不入库。

缺少 `DEEPSEEK_API_KEY` 且 harness 为真实 DSH 时，启动失败并说明需要该变量。

## 断电持久化

macOS 上 `fsync` 不等于 `F_FULLFSYNC`。断电后 SQLite 与 DSH 会话文件是否仍完整，S7 不评估、不改写。该问题继续留在 ADR-0003 与 Issue #17 的开放问题中。

## 组件边界

- `runtime` 负责 CLI 装配、数据目录、单实例锁、子进程登记、启动回收与信号退出。它已经依赖 `control_store`、`gateway_local`、`provider_dsh`、`session_manager` 与 `host_mcp`。
- `control_store` 仍是 SQLite 表的唯一写者。
- `provider_dsh` 仍是 `dsh_home` 的唯一写者。
- `runtime` 作为 `instance.lock`、`children.json` 与启动日志的唯一写者。
- 仓库根目录的 `mybot` 包只做 console script 引导，通过 `runtime.api` 进入。
- 其他组件不得读写上述运行时文件。

`gateway_local` 与 `host_mcp` 若为优雅退出补连接清理，仍只改各自服务器内部状态。
