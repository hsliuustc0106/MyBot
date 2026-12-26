# 测试约束

## 分层（阶段一）

| 层 | 含义 | 何时出现 |
| --- | --- | --- |
| L0 | 仓库门禁：格式与静态检查、archgate、注册表、密钥扫描、体积 | S0 逐步补齐；目前为 ruff、pyright、pytest、archgate AG-01…AG-06 |
| L1 | 无界面契约与组件测试 | S1 起 |
| L2 / L3 | 需要真实参与者的集成与端到端（含 Playwright、真实 DSH） | S3 起；`participants.real` 必须非空 |

用例注册表与 `tools/ci/lane.py` 属于 S0 的后续 PR，本阶段不创建。

仓库级测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`，不放在仓库根目录的 `tests/`。组件测试必须位于该组件 `tests.roots` 声明的路径下，见 [archgate.md](archgate.md)。

## 本机与 CI

```bash
uv sync --frozen --group dev
uv run ruff check
uv run ruff format --check
uv run pyright
uv run pytest
uv run python -m tools.archgate
```

`.github/workflows/pr.yml` 在拉取请求上跑同样这些检查。archgate 负例夹具若不能以 `.py` 直接入库，测试从夹具目录中已提交的 `*.fixture` 文件物化后再跑门禁，见 [archgate.md](archgate.md)。`.github/workflows/repo-guard.yml` 由 `pull_request_target` 触发：`trusted/` 检出当前 `main`（`base.ref`），从该树取闸门脚本，对 PR 树运行削弱检测。`main` 的 pytest 从 `trusted/` 运行，`MYBOT_REPO_ROOT` 指向 PR 树，当前骨架测试只读取该树中的文件。后续切片目录是否存在只由测试文件所在树判断。`repo-guard.yml` 的安全断言读取 PR 树。收集测试 node id 时只对 `base` 与 `head` 树做静态 AST 解析，不 import、不执行其中的 `conftest.py` 或测试模块，也不对不可信代码调用 pytest。`@pytest.mark.parametrize` 仅静态展开可解析的用例；fixture 装饰的 `test_*` 不计入。语法错误、非 UTF-8、无法读取的测试文件、无法解析的 pytest 配置，以及逃出仓库树的符号链接，一律失败关闭。权限只读、无密钥、无缓存。fork PR 失败关闭。`main.yml` 与完整 L0 一条命令仍留给 S0 的后续 PR。QA 在触及门禁的 PR 上须用 `main` 的测试检查 PR。

## repo-guard 覆盖的工具配置

削弱检测扫描下列配置，并按各工具自己的优先级判定实际生效的文件。新增或扩大排除、忽略、过滤，或收窄已启用规则，均视为削弱。

- Ruff：任意深度的 `.ruff.toml`、`ruff.toml`，以及含 `[tool.ruff]` 的 `pyproject.toml`（跳过 `.git` / `.venv`）。同一目录内优先级为 `.ruff.toml` > `ruff.toml` > `pyproject.toml`；子目录配置覆盖父目录。检查顶层、`[lint]`、`[format]`、`[tool.ruff]`、`[tool.ruff.lint]`、`[tool.ruff.format]` 中的 `exclude`、`extend-exclude`、`per-file-ignores`、`extend-per-file-ignores`、`ignore`、`extend-ignore`、`select`、`include`、`extend-include`、`respect-gitignore` 与 `force-exclude`。`respect-gitignore = false` 会扩大范围，不算削弱。新增或改写指向其他文件的 `extend` 视为削弱。新增的嵌套配置若丢弃或覆盖根门禁，视为削弱。另外用可信环境中的 `ruff check --show-files` 比较实际 lint 文件；PR 树上任何未被 lint 的 `.py`，以及 main 曾覆盖但 PR 不再 lint 的文件，均视为削弱。`.gitignore`、`.git/info/exclude`、`core.excludesFile` 与新增符号链接把应检查文件排除在 ruff 之外，同样视为削弱。任意路径新增、修改或删除 `.ignore` 一律失败关闭，即使当前模式尚未匹配到文件。
- pytest：按 pytest 9 的实际优先级判定配置文件：`pytest.toml`、`.pytest.toml`、`pytest.ini`、`.pytest.ini`、根 `pyproject.toml` 的 `[tool.pytest]` / `[tool.pytest.ini_options]`、`tox.ini` 的 `[pytest]`、`setup.cfg` 的 `[tool:pytest]`。删除或清空 pytest 配置视为削弱。新增根目录 pytest 配置文件一律失败关闭。静态收集 node id 时读取各树自己的 `testpaths`、`python_files`、`python_classes`、`python_functions` 与 `norecursedirs`，并始终包含 pytest 默认模式，避免靠收窄配置把既有测试从收集结果中藏掉。收集过程不执行 `addopts`，也不启动 pytest。新增或变更的 `addopts` 记号按白名单失败关闭：只允许 `-q`、`-v` 及其重复形式（如 `-qq`、`-vv`）、`--tb=<value>` / `--tb <value>`、`-r<chars>`、`-W<value>` / `-W <value>`。TOML 列表型 `addopts` 按原始 `list[str]` 逐项校验，不得先拼接再 `shlex.split`；仅 INI 字符串与 TOML 字符串型 `addopts` 使用 `shlex.split`。字符串型 `addopts` 经 shlex 解析后，单横线短选项簇按 pytest 语义从左到右扫描：`-r`、`-W` 与 `-o`/`-c`/`-p`/`-k`/`-m` 会吞掉簇内剩余字符作为取值，扫描在第一个取值选项处停止。簇内只允许 `q`/`v` 旗标以及取值选项 `-r`/`-W`。因此 `-rp`、`-rA`、`-rfEp`、`-qrp`、`-qrA`、`-W ignore::DeprecationWarning`、`--tb=short` 可通过；`-qoxfail_strict=false`、`-qc x.ini`、`-pno:cacheprovider`、`-qp x`、`--co`、`--collect-only`、`--setup-plan`、`--setup-only` 以及未知长选项与缩写一律失败。`norecursedirs`、`python_files` 被新增或修改视为削弱。
- pyright 文件级 `# pyright:` 注释只统计 tokenize 得到的 COMMENT。文档字符串或普通字符串里的同样文字不算削弱；真正的注释仍算削弱。同时比较 pyright 实际分析的 Python 文件集合，收窄视为削弱。

## 注册与隔离（后续）

- 磁盘上的用例文件必须有注册项；新增未注册文件应失败。
- `quarantined` 必须带关联 issue 与到期日。
- L2/L3 的 `participants.real` 必须非空。

## 密钥扫描正例

AG-07 的正例（故意放入假密钥、期望扫描失败）**必须在测试运行时拼出假密钥**，不得把看起来像真实令牌的完整字符串写入仓库。否则会触发 GitHub 推送保护，导致无法推送或误报。假密钥只存在于测试进程内存中。
