# P2-3 个人记忆、笔记库与本地文档阅读

对照 [Issue #47](https://github.com/hsliuustc0106/MyBot/issues/47)。本文定路径边界、写入治理、PDF 选型与记忆注入预算。实现落在 `host_api` 与 `host_mcp`，CHAT-C1 的 `note.undo` 由生产 Gateway 接线。

## 目录与路径

MyBot 只读写自有 `data_dir`：

- `data_dir/notes/`：仅 `.md`
- `data_dir/docs/`：`.md`、`.txt`、`.pdf`

调用方传入相对路径。Host 用 `realpath` 归约后确认结果仍落在对应根目录内。拒绝 `..`、绝对路径、符号链接，以及任何解析后落到根外的目标。`dsh-home`、`control.sqlite`、`children.json` 与 `mybot.log` 不在上述两根之内，因此同样不可达。

单文件上限 1 MiB。单次工具返回上限 20000 个字符，超出时截断并追加 `[truncated]`。该上限低于 S6 的 32768 字节工具输出上限。

## 笔记治理

只读工具 `notes_list`、`notes_search`、`notes_read` 直通。

`notes_create` 直通。打开文件使用 `O_CREAT | O_EXCL`，避免覆盖竞争。成功后登记回执 `{write_id, path, sha256}`，并由已协商 `note.undo` 的连接收到 `note.written`。`note.undo` 在当前文件 `sha256` 与写入时一致时删除该文件。内容已被外部修改时返回 `CONFLICT`，不删除。同一 `operation_id` 重放返回第一次结果。

`notes_update` 与 `notes_delete` 走 S6 非阻塞 `host.approval`。批准后先把前序内容写入 `data_dir/note-snapshots/`，再改盘。拒绝、取消或超时不落盘，随后按现有 continuation 续跑。

回执与撤回幂等记录放在 `data_dir/note-writes.json`，由 `host_api` 作为 `notes/`、`docs/` 与这两份附属状态的唯一写者。

## 文档按页阅读

`doc_list` 与 `doc_read_pages` 只读直通。`.md` 与 `.txt` 以换页符分页；没有换页符时整份文件为第 1 页。PDF 按文件内页序读取，页码从 1 开始。

PDF 文本提取选用纯 Python 库 [`pypdf`](https://pypi.org/project/pypdf/)（BSD-3-Clause）。该许可证与本仓库 Apache-2.0 及 [`NOTICE`](../../NOTICE) 兼容。解析在子进程中进行，默认 5 秒超时；超时或畸形文件返回稳定错误文本，不把解析进程留在 Host 内。加密 PDF 与无法提取文本的页面返回明确失败，不做 OCR。

## 记忆读取边界

默认路径是工具按需检索：模型先 `notes_search` 或 `notes_list`，再 `notes_read` 需要的文件。禁止把 `notes/` 整库塞进提示词。

可选画像只读取 `data_dir/notes/profile.md`。注入预算 800 个字符，超出截断。本切片提供截断后的画像文本，供后续切片按预算注入。`profile.md` 仍受同一路径与体积规则约束。

## 不在本切片

外部目录与 Obsidian Vault、后台自动摘要、OCR、Web UI 卡片。多会话并行后端属于 P2-2，本切片只在现有单连接单会话 Gateway 上协商 `note.undo`。
