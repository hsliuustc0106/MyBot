# 测试约束

## 分层（阶段一）

| 层 | 含义 | 何时出现 |
| --- | --- | --- |
| L0 | 仓库门禁：格式与静态检查、archgate、注册表、密钥扫描、体积、注释门禁 | S0：ruff、pyright、pytest、archgate AG-01…AG-09、注册表校验、comment-ban |
| L1 | 无界面契约与组件测试 | S1 起 |
| L2 / L3 | 需要真实参与者的集成与端到端（含 Playwright、真实 DSH） | S3 起；`participants.real` 必须非空 |

用例注册表位于 [`testing/catalog/cases.yaml`](../../testing/catalog/cases.yaml)，schema 位于 [`testing/catalog/cases.schema.json`](../../testing/catalog/cases.schema.json)。校验器与 lane CLI 位于 `tools/ci/registry.py` 与 `tools/ci/lane.py`。

仓库级测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`，不放在仓库根目录的 `tests/`。契约测试与无界面客户端测试放在 `testing/`。组件测试必须位于该组件 `tests.roots` 声明的路径下，见 [archgate.md](archgate.md)。

## 本机与 CI

```bash
uv sync --frozen --group dev
uv run python -m tools.ci.check
```

`uv run python -m tools.ci.check` 依次执行 `ruff check .`、`ruff format --check .`、`pyright`、`python -m tools.ci.comment_ban`、`python -m tools.archgate`、`python -m tools.ci.lane validate` 与 `python -m tools.ci.lane run --lane L0`。默认失败即停。`--keep-going` 跑完剩余步骤后仍以非零状态退出。`--skip-pytest` 跳过 L0 用例，只做静态检查与注册表校验。

`python -m tools.ci.comment_ban` 扫描 `.py`、`.ts`、`.tsx`、`.js`、`.jsx`、`.mjs`、`.cjs`、`.mts`、`.cts`。Python 用 `tokenize`，JS/TS 用扫描器，因此字符串、正则和 URL 里的 `#`、`//`、`/*` 不会误报。只允许第 1 行 shebang，以及正文仅为 `http://` 或 `https://` URL、或仓库内已存在相对路径的注释。路径可带 `#anchor` 或 `:line`。说明文字、TODO、`# noqa`、`# type: ignore`、`# pyright:`、`@ts-ignore`、`eslint-disable` 一律硬失败。`node_modules/` 与构建产物不在扫描范围内。负例夹具以 `*.fixture` 入库，避免把故意违规的注释写进真实源文件。

分步命令仍然可用：

```bash
uv run ruff check
uv run ruff format --check
uv run pyright
uv run pytest
uv run python -m tools.archgate
uv run python -m tools.ci.lane validate
```

`.github/workflows/pr.yml` 在拉取请求上跑 ruff、ruff format、pyright、pytest、archgate 与 `lane validate`。必过作业显示名保持 `ruff, pyright, pytest`。该必过作业的既有步骤顺序保持不变。同一工作流另有 `fast-checks` 作业先跑格式、注册表、archgate 与类型检查，以及 `pytest-l2` 作业单独跑真实 DSH 契约测试。必过作业里的 `uv run pytest` 仍覆盖 L0、L1 与 L2。`.github/workflows/main.yml` 在 `main` 的 push 与 `workflow_dispatch` 上先运行 `uv run python -m tools.ci.check`（L0），再运行 `uv run python -m tools.ci.lane run --lane L1`。注册表校验也由 pytest 中的仓库级测试执行。archgate 负例夹具若不能以 `.py` 直接入库，测试从夹具目录中已提交的 `*.fixture` 文件物化后再跑门禁，见 [archgate.md](archgate.md)。`.github/workflows/repo-guard.yml` 由 `pull_request_target` 触发：`trusted/` 检出当前 `main`（`base.ref`），从该树取闸门脚本，对 PR 树运行削弱检测。`main` 的 pytest 从 `trusted/` 运行，`MYBOT_REPO_ROOT` 指向 PR 树，只执行 `tools/archgate/tests` 与 `tools/ci/tests`。本机对应命令是 `uv run python -m tools.ci.repo_guard --base origin/main --head .`。后续切片目录是否存在只由测试文件所在树判断。`repo-guard.yml` 的安全断言读取 PR 树。收集测试 node id 时只对 `base` 与 `head` 树做静态 AST 解析，不 import、不执行其中的 `conftest.py` 或测试模块，也不对不可信代码调用 pytest。`@pytest.mark.parametrize` 仅静态展开可解析的用例；fixture 装饰的 `test_*` 不计入。语法错误、非 UTF-8、无法读取的测试文件、无法解析的 pytest 配置，以及逃出仓库树的符号链接，一律失败关闭。权限只读、无密钥、无缓存。fork PR 失败关闭。QA 在触及门禁的 PR 上须用 `main` 的测试检查 PR。

## repo-guard 覆盖的工具配置

削弱检测扫描下列配置，并按各工具自己的优先级判定实际生效的文件。新增或扩大排除、忽略、过滤，或收窄已启用规则，均视为削弱。

- Ruff：任意深度的 `.ruff.toml`、`ruff.toml`，以及含 `[tool.ruff]` 的 `pyproject.toml`（跳过 `.git` / `.venv`）。同一目录内优先级为 `.ruff.toml` > `ruff.toml` > `pyproject.toml`；子目录配置覆盖父目录。检查顶层、`[lint]`、`[format]`、`[tool.ruff]`、`[tool.ruff.lint]`、`[tool.ruff.format]` 中的 `exclude`、`extend-exclude`、`per-file-ignores`、`extend-per-file-ignores`、`ignore`、`extend-ignore`、`select`、`include`、`extend-include`、`respect-gitignore` 与 `force-exclude`。`respect-gitignore = false` 会扩大范围，不算削弱。新增或改写指向其他文件的 `extend` 视为削弱。新增的嵌套配置若丢弃或覆盖根门禁，视为削弱。另外用可信环境中的 `ruff check --show-files` 比较实际 lint 文件；PR 树上任何未被 lint 的 `.py`，以及 main 曾覆盖但 PR 不再 lint 的文件，均视为削弱。`.gitignore`、`.git/info/exclude`、`core.excludesFile` 与新增符号链接把应检查文件排除在 ruff 之外，同样视为削弱。任意路径新增、修改或删除 `.ignore` 一律失败关闭，即使当前模式尚未匹配到文件。
- pytest：按 pytest 9 的实际优先级判定配置文件：`pytest.toml`、`.pytest.toml`、`pytest.ini`、`.pytest.ini`、根 `pyproject.toml` 的 `[tool.pytest]` / `[tool.pytest.ini_options]`、`tox.ini` 的 `[pytest]`、`setup.cfg` 的 `[tool:pytest]`。删除或清空 pytest 配置视为削弱。新增根目录 pytest 配置文件一律失败关闭。静态收集 node id 时读取各树自己的 `testpaths`、`python_files`、`python_classes`、`python_functions` 与 `norecursedirs`，并始终包含 pytest 默认模式，避免靠收窄配置把既有测试从收集结果中藏掉。收集过程不执行 `addopts`，也不启动 pytest。新增或变更的 `addopts` 记号按白名单失败关闭：只允许 `-q`、`-v` 及其重复形式（如 `-qq`、`-vv`）、`--tb=<value>` / `--tb <value>`、`-r<chars>`、`-W<value>` / `-W <value>`。TOML 列表型 `addopts` 按原始 `list[str]` 逐项校验，不得先拼接再 `shlex.split`；仅 INI 字符串与 TOML 字符串型 `addopts` 使用 `shlex.split`。字符串型 `addopts` 经 shlex 解析后，单横线短选项簇按 pytest 语义从左到右扫描：`-r`、`-W` 与 `-o`/`-c`/`-p`/`-k`/`-m` 会吞掉簇内剩余字符作为取值，扫描在第一个取值选项处停止。簇内只允许 `q`/`v` 旗标以及取值选项 `-r`/`-W`。因此 `-rp`、`-rA`、`-rfEp`、`-qrp`、`-qrA`、`-W ignore::DeprecationWarning`、`--tb=short` 可通过；`-qoxfail_strict=false`、`-qc x.ini`、`-pno:cacheprovider`、`-qp x`、`--co`、`--collect-only`、`--setup-plan`、`--setup-only` 以及未知长选项与缩写一律失败。`norecursedirs`、`python_files` 被新增或修改视为削弱。
- pyright 文件级 `# pyright:` 注释只统计 tokenize 得到的 COMMENT。文档字符串或普通字符串里的同样文字不算削弱；真正的注释仍算削弱。同时比较 pyright 实际分析的 Python 文件集合，收窄视为削弱。

## 注册与隔离

注册表校验失败即拒绝，没有警告级旁路。未知字段失败。

### `cases.yaml` 字段

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 当前必须为 `1` |
| `cases` | 注册项数组 |
| `cases[].id` | 唯一标识，匹配 `^[a-z][a-z0-9-]*$` |
| `cases[].path` | 相对仓库根的 POSIX 用例文件路径 |
| `cases[].lane` | `L0` / `L1` / `L2` / `L3` |
| `cases[].status` | `active` 或 `quarantined` |
| `cases[].participants.real` | 真实参与者；条目必须含非空白字符；L2/L3 必须非空 |
| `cases[].participants.fake` | 可选的假参与者 |
| `cases[].quarantine.issue` | 关联 issue，格式 `#<编号>`；`quarantined` 必填 |
| `cases[].quarantine.expires` | 到期日 `YYYY-MM-DD`；`quarantined` 必填 |

`status: active` 不得带 `quarantine`。`status: quarantined` 必须同时提供 `quarantine.issue` 与 `quarantine.expires`。到期日必须是合法日历日期，且不得早于校验当日（UTC）。缺字段、格式无效或已过期均为硬失败。

### 磁盘一致性

已登记的测试根路径为 `tools/ci/tests/`、`tools/archgate/tests/`、`testing/`，以及各组件 `component.toml` 中声明的 `tests.roots`。这些根路径下的用例文件（`test_*.py`、`*_test.py`、`*.test.ts` / `*.spec.ts`、`*.test.js` / `*.spec.js`）必须有且仅有一条注册项。`conftest.py` 不是用例文件。注册项指向的文件必须存在。新增未注册用例文件必须失败。

### `tools/ci/lane.py`

```bash
uv run python -m tools.ci.lane validate
uv run python -m tools.ci.lane list --lane L0
uv run python -m tools.ci.lane run --lane L0
```

`validate` 只校验注册表。`list` 按 lane 列出用例；默认不含 `quarantined`，`--include-quarantined` 可包含。`run` 先校验注册表，再对指定 lane 的 `active` Python 用例调用 pytest。若存在不受支持的用例扩展名，`run` 失败关闭。校验失败、运行器不受支持或测试失败时以非零状态退出。

## 密钥扫描正例

AG-07 的正例（故意放入假密钥、期望扫描失败）**必须在测试运行时拼出假密钥**，不得把看起来像真实令牌的完整字符串写入仓库。否则会触发 GitHub 推送保护，导致无法推送或误报。假密钥只存在于测试进程内存中。
