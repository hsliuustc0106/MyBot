# 测试约束

## 分层（阶段一）

| 层 | 含义 | 何时出现 |
| --- | --- | --- |
| L0 | 仓库门禁：格式与静态检查、archgate、注册表、密钥扫描、体积、注释门禁、Markdown 门禁、导入门禁 | S0 起 |
| L1 | 无界面契约与组件测试 | S1 起 |
| L2 / L3 | 需要真实参与者的集成与端到端（含 Playwright、真实 DSH） | S3 起。`participants.real` 必须非空 |

用例注册表位于 [`testing/catalog/cases.yaml`](../../testing/catalog/cases.yaml)。schema 位于 [`testing/catalog/cases.schema.json`](../../testing/catalog/cases.schema.json)。校验器与 lane CLI 位于 [`tools/ci/registry.py`](../../tools/ci/registry.py) 与 [`tools/ci/lane.py`](../../tools/ci/lane.py)。

仓库级测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`。契约测试与无界面客户端测试放在 `testing/`。组件测试路径见 [archgate.md](archgate.md)。

## 本机与 CI

```bash
uv sync --frozen --group dev
uv run python -m tools.ci.check
```

[`tools/ci/check.py`](../../tools/ci/check.py) 依次执行 ruff、pyright、comment-ban、md-guard、import-guard、archgate、注册表校验与 L0 用例。默认失败即停。`--keep-going` 跑完剩余步骤后仍以非零状态退出。`--skip-pytest` 跳过 L0 用例。`--profile fast` 为默认值，行为与上述 L0 命令相同。`--profile full` 在 L0 之后依次执行 L1、L2、Web UI 的 `npm ci` 与 `npm run build`、Playwright 的 `npm ci` 与 `npx playwright test`，以及 `repo_guard --base origin/main --head .`。结束时打印 JSON 摘要，字段为 `head_sha`、`profile`、`passed` 与 `steps`（每步含 `name`、`exit_code`、`duration_s`、`log_path`；Playwright 步另含 `artifact_path`=`tmp/playwright`）。`--log-dir` 必须位于仓库根之外。

分步命令：

```bash
uv run ruff check
uv run ruff format --check
uv run pyright
uv run python -m tools.ci.comment_ban
uv run python -m tools.ci.md_guard
uv run python -m tools.ci.import_guard
uv run pytest
uv run python -m tools.archgate
uv run python -m tools.ci.lane validate
```

注释门禁见 [`tools/ci/comment_ban.py`](../../tools/ci/comment_ban.py)。Markdown 门禁见 [`tools/ci/md_guard.py`](../../tools/ci/md_guard.py)。它限制 `.md` 只能出现在根目录的 `README.md`、`AGENTS.md`、`CONTRIBUTING.md`，以及 `docs/adr/`、`docs/design/`、`docs/features/`、`docs/protocols/`。相对链接必须落在仓库内且目标存在。根入口文档不超过 150 行。`docs/protocols/*.md` 不超过 200 行。`docs/adr/*.md`、`docs/design/*.md` 与 `docs/features/**/*.md` 不超过 300 行。围栏代码块与行内代码中的链接不检查。

导入门禁见 [`tools/ci/import_guard.py`](../../tools/ci/import_guard.py)。生产代码 `components/` 不得导入 `testing` 或 `tools`。`mybot/` 只能导入 `mybot.*`、标准库、第三方与 `components.runtime.api`。`tools/` 不得导入 `components.*`、组件包或 `mybot.*`。`components/` 与 `mybot/` 禁止 `importlib.import_module`、`__import__`、`spec_from_file_location` 与 `exec_module`。`components/web_ui/` 只能导入自身与 `contracts/generated/ts/`。`testing/web_ui/` 不得导入 `components/web_ui/src/`。相对导入不得逃出仓库根。ruff 启用 `TID252`（`ban-relative-imports = "parents"`）与 `PLC0415`。

`.github/workflows/pr.yml` 在拉取请求上跑必过作业 `L0`、`L1`、`L2`、`L3`。`L0` 执行 `uv run python -m tools.ci.check`。`L1` 执行 `uv run python -m tools.ci.lane run --lane L1`。`L2` 执行 `uv run python -m tools.ci.lane run --lane L2`。`L3` 执行 Web UI 构建与 Playwright。`.github/workflows/main.yml` 在 `main` 上跑作业 `L0 + L1`。削弱检测与 `MYBOT_REPO_ROOT` 结构测试见 [ADR-0007](../adr/0007-automated-merge-policy.md)。本机对应命令：

```bash
uv run python -m tools.ci.repo_guard --base origin/main --head .
```

archgate 夹具物化见 [archgate.md](archgate.md)。

## 注册与隔离

注册表校验失败即拒绝。未知字段失败。实现见 [`tools/ci/registry.py`](../../tools/ci/registry.py)。

### `cases.yaml` 字段

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 当前必须为 `1` |
| `cases` | 注册项数组 |
| `cases[].id` | 唯一标识，匹配 `^[a-z][a-z0-9-]*$` |
| `cases[].path` | 相对仓库根的 POSIX 用例文件路径 |
| `cases[].lane` | `L0` / `L1` / `L2` / `L3` |
| `cases[].status` | `active` 或 `quarantined` |
| `cases[].participants.real` | 真实参与者。条目必须含非空白字符。L2/L3 必须非空 |
| `cases[].participants.fake` | 可选的假参与者 |
| `cases[].quarantine.issue` | 关联 issue，格式 `#<编号>`。`quarantined` 必填 |
| `cases[].quarantine.expires` | 到期日 `YYYY-MM-DD`。`quarantined` 必填 |

`status: active` 不得带 `quarantine`。`status: quarantined` 必须同时提供 `quarantine.issue` 与 `quarantine.expires`。到期日必须是合法日历日期，且不得早于校验当日（UTC）。

### 磁盘一致性

已登记的测试根路径为 `tools/ci/tests/`、`tools/archgate/tests/`、`testing/`，以及各组件 `component.toml` 中声明的 `tests.roots`。这些根路径下的用例文件必须有且仅有一条注册项。`conftest.py` 不是用例文件。注册项指向的文件必须存在。

### `tools/ci/lane.py`

```bash
uv run python -m tools.ci.lane validate
uv run python -m tools.ci.lane list --lane L0
uv run python -m tools.ci.lane run --lane L0
```

`validate` 只校验注册表。`list` 按 lane 列出用例。`run` 先校验注册表，再对指定 lane 的 `active` Python 用例调用 pytest。失败时以非零状态退出。

## 密钥扫描正例

AG-07 的正例必须在测试运行时拼出假密钥，不得把看起来像真实令牌的完整字符串写入仓库。假密钥只存在于测试进程内存中。
