# ADR-0007：自动合并策略（单一维护者）

- 状态：已接受
- 日期：2026-12-25
- 切片：S0

## 背景

仓库目前只有一名人类维护者，无法再要求另一名成员给出 approval。合并仍须由硬门禁把关，避免在检查未完成或评审未通过时进入 `main`。

## 决策

- 不要求人类 approval。
- 当且仅当拉取请求**最新 head SHA** 同时满足下列条件时，由 MyBot 代理对该 PR 做 squash merge：
  1. 全部必过的 GitHub Actions 检查为绿色；
  2. 独立评审代理报告无阻塞问题；
  3. 独立 QA 代理报告 PASS。
- 上述三项条件必须指向**同一个** head SHA。任何新的推送都会使此前全部结果失效，三道闸必须在新 head 上重新跑完。
- 上述规则适用于每一个 PR，包括改动门禁自身的 PR（工作流、archgate 规则、分支保护、ADR-0007 自身）。
- 对改动门禁的 PR，独立评审在报告「无阻塞」之前，必须按 [`docs/protocols/archgate.md`](../protocols/archgate.md) 中 AG-09 的降级/削弱清单逐项核对本次变更。
- 任一条件失败则阻止合并，并在新提交中修复；新提交会重新跑全部闸门。

### 裁决记录与合并动作

- 合并由 **MyBot 代理**执行，不由工作流自动合并。
- 独立评审代理与独立 QA 代理各自在 **MyBot 开发频道**发布裁决，并写明完整的 40 位 head SHA。
- 合并前，MyBot 代理核对：CI、评审裁决、QA 裁决都指向该 PR **当前**的完整 head SHA。
- 核对通过后，MyBot 代理在该 PR 上发布**一条**合并审计评论，然后以钉住的 expected head SHA 做 squash merge。若合并时 head 已移动，合并失败。
- 该审计评论必须包含：完整 40 位 head SHA、`pr` 与 `repo-guard` 的 CI 运行 URL、评审无阻塞（Reviewer PASS）、以及 QA PASS。
- 裁决缺失，或任一 SHA 与当前 head 不一致，则不合并。

### `main` 的分支保护

所有者已批准下列单一维护者规则集。政策与 GitHub 设置必须一致。

- 必须通过拉取请求合入。
- 禁止直接推送、force-push 与删除分支。
- 必过状态检查必须通过，且分支必须与 `main` 保持最新。`main` 规则集要求下列检查名全部通过：
  - `fast-checks`：执行 `uv run python -m tools.ci.check --skip-pytest`。该命令跑 ruff、ruff format、pyright、`comment_ban`、`md_guard`、`import_guard`、archgate 与注册表校验，与本机 `tools.ci.check` 共用同一套静态门禁，避免 `pr.yml` 再维护一份重复步骤。
  - `ruff, pyright, pytest`：作业显示名保持不变。其中 pytest 只跑 L0 与 L1（`uv run python -m tools.ci.lane run --lane L0` 与 `--lane L1`），不再跑完整 `uv run pytest`，以免与并行的 L2 作业重复。
  - `pytest-l2`：因为 `ruff, pyright, pytest` 不再覆盖 L2，L2 必须作为独立必过检查。
  - `playwright`：Web UI 构建与 Playwright 不在 `ruff, pyright, pytest` 的 L0/L1 范围内，必须作为独立必过检查。
  - `repo-guard`：由 `main` 上的可信闸门检查削弱与仓库结构。
- 真实 `DEEPSEEK_API_KEY` 冒烟只走人工或按需的 `live-smoke`，不得进入无密钥的 PR CI。
- 要求线性历史。
- 要求的 approval 数为 0。
- **管理员紧急绕过（`bypass_actors`: Admin）为单一维护者开发有意保留。** 日常合并仍走上述三道闸，不把绕过当作常规路径。

### 仓库合并设置

- 只允许 squash merge。禁止 merge commit 与 rebase merge。所有者合并时一律 squash & merge。
- 不使用 GitHub auto-merge。合并由 MyBot 代理执行。
- 合并后删除 head 分支。

### 防篡改

自动合并必须能抵抗 PR 恶意改工作流或测试来作弊。实现见 `.github/workflows/repo-guard.yml` 与 `tools/ci/`。

#### 可信闸门

- `repo-guard` 由 `pull_request_target` 触发，事件类型为 `opened`、`synchronize`、`reopened`、`ready_for_review`，且仅针对 `main`。
- 它把 **当前 `main`** 检出到 `trusted/`：trusted 使用 `ref: ${{ github.event.pull_request.base.ref }}`，以便落后的 PR 仍用最新 base 分支上的闸门，而不是事件里可能过期的 `base.sha`。PR head 检出到 `pr/`。闸门脚本与测试只从 `trusted/` 运行。
- 两次检出都设置 `persist-credentials: false`。
- 权限仅为 `contents: read`，不注入任何密钥。
- 关闭全部缓存：`setup-uv` 使用 `enable-cache: false`，且不使用 `actions/cache`，避免 PR 代码污染 `main` 的缓存。
- 绝不执行 PR 修改过的工作流或闸门脚本。削弱检测以 `python -m tools.ci.repo_guard` 从 `trusted/` 启动。
- `main` 的 pytest 从 `trusted/` 运行，并通过 `MYBOT_REPO_ROOT` 指向 `pr/`。该步骤只跑 `tools/archgate/tests` 与 `tools/ci/tests`，检查仓库结构与闸门，不跑 `components/`，也不触发 Node 或 DSH 下载。`test_later_slice_trees_are_absent` 只检查测试文件所在树，避免后续切片新增 `tools/archgate/` 或 `components/` 时被 `main` 上的旧断言卡住。工作流安全断言读取 `MYBOT_REPO_ROOT` 下的 `repo-guard.yml`。
- 削弱检测里的 `collect_test_node_ids` 只对 `base` 与 `head` 树做静态 AST 解析，收集 pytest 风格的测试 node id。它不 import、不执行树中的 `conftest.py` 或测试模块，也不对不可信代码调用 pytest。只收集模块与类体中无条件的顶层 `def test_*` / `async def test_*`；放入 `if` / `try` / `with` 的定义不计入。按语句顺序处理 `__test__`、`del` 与重新绑定。`@pytest.fixture`、`@fixture`、`@pytest_asyncio.fixture` 以及 `*.fixture` / `*.fixture(...)` 装饰的函数视为 fixture，不计入测试 node id。`@pytest.mark.parametrize` 只静态展开字面量序列、模块级常量、同文件可静态求值的辅助函数，以及仓库内 `Path` / `glob` / `rglob` / `iterdir` 枚举；叠层 parametrize 按笛卡尔积展开。无法静态解析的 `argvalues` 失败关闭。语法错误、非 UTF-8、无法读取的测试文件、无法解析的 pytest 配置、目录符号链接与遍历循环、以及逃出仓库树的符号链接，一律失败关闭。
- `repo-guard` 的检查名是必过状态检查。
- 作业设置 `timeout-minutes`，concurrency 按 PR 编号分组。
- PR 对测试或工作流的修改，只在合并之后才生效。

#### Fork 拉取请求

采用失败关闭：若 `head.repo` 不是本仓库，`repo-guard` 不检出、不执行 fork 代码，作业直接失败，交仓库所有者处理。

原因：`pull_request_target` 会检出 PR 树。即使收集 node id 已改为静态解析，fork 代码仍不应进入该工作流。fork PR 失败关闭，即使权限只读、不注入密钥。同仓 PR 仍跑上述只读检查。

#### 保护路径

下列路径受保护：

- `.github/**`
- `tools/ci/**`
- `tools/archgate/**`
- `testing/**`
- `pyproject.toml` 中的闸门配置（`ruff` / `pyright` / `pytest` 段）
- 任意路径下的 `ruff.toml`、`.ruff.toml`、`pyrightconfig.json`、`pytest.ini`、`tox.ini`、`setup.cfg`、`conftest.py`
- 任意非根目录的 `pyproject.toml`
- `.pre-commit-config.yaml`
- `docs/adr/0007-*`

`uv.lock` 不作为保护路径。

一旦触及这些路径，`repo-guard` 对削弱行为硬失败，包括：

- `main` 的任一 pytest node id 在 PR 中缺失。唯一例外是 `tools/ci/removed-tests.txt` 列出的 node id；该文件即使为空或只有注释，只要被新增或修改也视为削弱，交所有者处理。收集 node id 使用静态 AST，不执行 pytest `addopts`；`parametrize` 用例被清空或删减、既有测试被改成 fixture、若 main 有测试而收集结果为空，或测试文件 / pytest 配置无法解析，失败关闭
- pytest `addopts` 新增过滤参数（如 `--deselect`、`-k`、`-m`、`--ignore`、`--ignore-glob`、`-p no:...`）
- 新增 `skip` / `xfail` / `skipif`，以及测试或 `conftest.py` 中的 `pytest.skip()`、`pytest.importorskip()`、`pytest.xfail()`、`unittest.skip` / `skipIf` / `skipUnless`
- `conftest.py` 新增 `collect_ignore`、`collect_ignore_glob` 或 `pytest_collection_modifyitems`
- `continue-on-error`、`if: always()`、`|| true`、`|| :`、`|| echo`、`; true`、`set +e` 或同类软失败
- 已有作业或步骤上新增或修改 `if:`
- 必过作业按显示名对齐后，作业映射必须与 main 深相等；只允许在已有步骤之后追加新步骤。已有步骤的全部键必须深相等。含必过作业的工作流，其 `on` / `env` / `defaults` / `permissions` / `concurrency` 必须与 main 深相等
- `repo-guard.yml` 的解析结果必须与 main 深相等；并继续检查只读权限、secrets 标识符、缓存、`persist-credentials`、fork 失败关闭的精确条件、trusted 检出的允许 ref/repository、仅 `pull_request_target` 触发，以及不得从 `pr/` 执行闸门脚本
- 子目录工具配置被新增、修改或删除。新建且不含收集削弱钩子的嵌套 `conftest.py` 允许；其中出现 `collect_ignore`、`pytest_ignore_collect`、`pytest_collection_modifyitems`、`pytest_configure` 等钩子仍视为削弱
- 新增或修改的受保护工具配置无法解析、无法读取或不是 UTF-8：失败关闭。与 main 相同且无法解析的配置跳过并写明原因，不得因此崩溃
- pyright 不再是 `strict`。`pyrightconfig.json` 未写 `typeCheckingMode` 时按默认 `standard` 处理，不算 strict。收窄 `include`、新增 `exclude` / `ignore`、把顶层或 `executionEnvironments` 等嵌套表中的 `reportXxx` 降为 warning 或更低、新增或修改会降级规则的独占一行 `# pyright:` 文件级注释、新增 `# type: ignore` 或 `# pyright: ignore` 视为削弱。文件级注释包括 `basic` / `standard` / `off`，以及 `reportXxx=false`、`=none`、`=warning`、`=information`（含 `=` 两侧空格和同一注释中的逗号分隔规则）。只提高严格度的注释（如 `# pyright: strict`）不算削弱。pyright 的文件级 `# pyright:` 注释只要独占一行，就会作用于整个文件，不限于文件开头若干行；检测按此规则扫描全文件
- 新增 `# ruff: noqa`、`# flake8: noqa`（含 ruff 接受的空白与规则码变体）或行内 `# noqa` 视为削弱
- 删除或忽略 ruff 规则；新增或扩大 `exclude` / `extend-exclude` / `per-file-ignores` / `extend-per-file-ignores`；`extend` 指向其他配置
- 删除或重命名必过作业；新工作流或同一工作流中的新作业复用必过检查名。同一工作流里出现两个及以上相同的必过检查显示名，无论位置先后，都视为削弱
- 收窄 pytest `testpaths`

#### 合并政策

- 加强门禁的变更，仍按通常的三项条件自动合并。
- `repo-guard` 判定为削弱，或评审按 AG-09 清单判定为削弱的变更，**不**自动合并，交由仓库所有者处理。

#### 评审与 QA

- 触及门禁的 PR，评审必须按 AG-09 清单逐项核对。
- QA 还必须用 **`main` 上的测试**检查 PR。`repo-guard` 里这一步是从 `trusted/` 运行 `main` 的结构测试，并用 `MYBOT_REPO_ROOT` 指向 PR 树。

## 后果

- 合并权交给闸门，不再依赖第二名人类评审。
- 改门禁的 PR 同样走这三道闸，不能靠改规则给自己放行；评审须对照 AG-09 清单逐项核对。
- 三项条件必须属于同一 head SHA；新推送后旧结果全部作废。
- 评审与 QA 裁决以开发频道消息为准，合并前由 MyBot 代理核对 SHA，并在 PR 上留下一条审计评论。
- 防篡改依赖来自 `main` 的 `repo-guard`。fork PR 失败关闭。
- 失败后只通过新提交重跑，不在失败的 head 上合并。
- 管理员紧急绕过保留给单一维护者，不改变日常三道闸。

## 备选

- 继续要求 1 个 approval：单一维护者无法满足，会永久卡住合并。
- 允许直接推送 `main`：失去 PR 与必过检查。
- 关闭管理员绕过：紧急修复将无法进入受保护的 `main`，与当前单一维护者设置不符。
