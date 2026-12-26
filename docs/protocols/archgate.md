# archgate 规则与 `component.toml`

archgate 在 CI 强制组件边界。除 AG-09 外，规则失败均为硬失败。在没有任何组件的仓库上，全部规则应通过。AG-09 只打印 `WARNING`，不改变退出码。

本机与 PR 检查：

```bash
uv run python -m tools.archgate
```

可用 `--root` 指向夹具目录。`--root` 指向不存在的路径时必须失败。默认扫描真实仓库时，AG-01…AG-05 跳过 `tools/archgate/fixtures/` 中故意违规的夹具内容。AG-06 仍扫描该目录，但只跳过 `fixtures/` 的直接子目录中已知的 `ag06_negative` 负例夹具。AG-07 扫描仓库内全部文本文件，包括夹具目录。AG-08 只检查扫描根下的 `contracts/`。

部分负例与正例的源码不能以 `.py` / `pyproject.toml` 直接入库。这些夹具把真实源码提交为同路径加 `.fixture` 后缀的非 Python 数据。测试先复制夹具目录，再把每个 `*.fixture` 写成去掉该后缀的目标文件后运行 archgate。不得用占位源码代替违规内容。`agXX_negative_*` 在物化之后必须被对应规则拒绝。

## 规则

| ID | 级别 | 一句话定义 |
| --- | --- | --- |
| AG-01 | 硬失败 | `components/` 下每个组件目录必须有一份通过 schema 校验的 `component.toml`。 |
| AG-02 | 硬失败 | 其他组件只能引用目标组件在 `interfaces.public` 中列出的公开接口。 |
| AG-03 | 硬失败 | 组件的实际依赖必须是其 `dependencies.allowed` 的子集。 |
| AG-04 | 硬失败 | `state.sole_writer` 所声明的状态只允许该组件写入。 |
| AG-05 | 硬失败 | 组件测试必须位于该组件 `tests.roots` 声明的路径下。仓库级测试放在 `tools/ci/tests/`、`tools/archgate/tests/` 或 `testing/`。 |
| AG-06 | 硬失败 | 入库文件不得超过约定体积。禁止提交构建产物、DSH 运行时、`DSH_HOME` 与日志。`contracts/generated/` 由 AG-08 校验，予以豁免。 |
| AG-07 | 硬失败 | 密钥扫描：仓库中不得出现密钥、令牌或同类凭据。正例假密钥必须在测试运行时拼出。 |
| AG-08 | 硬失败 | 契约一致性：由契约生成的类型必须与当前契约 schema 一致。 |
| AG-09 | 警告 | 降级检测：见下一节。当前为警告级，不阻断合并。 |

## 实现

JSON Schema 位于 [`tools/archgate/schemas/component.schema.json`](../../tools/archgate/schemas/component.schema.json)。规则实现位于 [`tools/archgate/rules/`](../../tools/archgate/rules/)。正例与负例夹具位于 `tools/archgate/fixtures/`。

- **AG-01**：[`ag01_manifest.py`](../../tools/archgate/rules/ag01_manifest.py)。`components/` 不存在或为空时通过。`name` 必须与目录名一致且全局唯一。未知字段失败。
- **AG-02**：[`ag02_public_interfaces.py`](../../tools/archgate/rules/ag02_public_interfaces.py)。扫描仓库内 Python 导入与可静态解析的动态导入。跨组件只能走公开接口。无法静态解析的动态导入硬失败。
- **AG-03**：[`ag03_dependencies.py`](../../tools/archgate/rules/ag03_dependencies.py)。实际依赖必须是 `dependencies.allowed` 的子集。
- **AG-04**：[`ag04_sole_writer.py`](../../tools/archgate/rules/ag04_sole_writer.py)。同一状态不得被两个组件同时声明为 `sole_writer`。真实仓库扫描 `components/` 下的 SQL 写入语句。
- **AG-05**：[`ag05_test_roots.py`](../../tools/archgate/rules/ag05_test_roots.py)。`tests.roots` 必须是组件目录内的相对路径。组件外测试只能放在仓库级测试根。
- **AG-06**：[`ag06_repo_hygiene.py`](../../tools/archgate/rules/ag06_repo_hygiene.py)。单文件上限 1 MiB。禁止 `DSH_HOME/`、`.dsh/`、`dsh-home/`、`logs/`、`log/`、`*.log`、`node_modules/`、`__pycache__/`、`dist/`、`build/` 以及 `*.pyc`。
- **AG-07**：[`ag07_secret_scan.py`](../../tools/archgate/rules/ag07_secret_scan.py)。报告只写规则与路径，不回显疑似密钥。
- **AG-08**：[`ag08_contracts.py`](../../tools/archgate/rules/ag08_contracts.py)。契约文件必须能解析并由 manifest 登记。生成物与 schema 不一致即为硬失败。
- **AG-09**：[`ag09_downgrade.py`](../../tools/archgate/rules/ag09_downgrade.py)。警告级。

夹具命名：`agXX_positive_*` 必须通过全部规则。`agXX_negative_*` 在物化之后必须至少被对应规则拒绝。

## AG-09 降级检测（草案，开放问题）

**草案定义：** 若一次变更削弱了既有保护，但没有同步更新对应的 ADR 或协议，则发出警告。削弱包括：把门禁从硬失败改为警告或跳过；从必过集合移除基线用例；扩大隔离（`quarantined`）却不附带 issue 与到期日；把契约一致性或密钥扫描改为可选；缩小 archgate 的扫描范围。

当前检查：`tools/archgate/rules/__init__.py` 的 `RULES` 是否仍注册 AG-01…AG-08；`pr.yml` 是否仍运行 archgate 或 `tools.ci.check`；`cases.yaml` 中 `quarantined` 是否缺少 issue 或到期日；相对 `origin/main` 或 `main` 是否删除了基线测试文件。警告不导致非零退出。定义收紧前，评审仍按本节清单人工核对。

该定义仍是开放问题。在此之前 AG-09 按警告处理，不阻断合并，并在 PR 中人工核对。

## `component.toml` 字段

| 字段 | 含义 |
| --- | --- |
| `name` | 组件唯一名称 |
| `kind` | 组件种类（如 `service`、`library`、`ui`、`tool`） |
| `language` | 实现语言 |
| `owner` | 维护责任人 |
| `summary` | 一句话职责 |
| `interfaces.public` | 允许其他组件依赖的公开接口 |
| `state.sole_writer` | 本组件作为唯一写者的状态或存储 |
| `dependencies.allowed` | 允许依赖的组件或外部包 |
| `tests.roots` | 本组件测试所在的根路径 |

TOML 中上述嵌套字段写作 `[interfaces] public = [...]`、`[state] sole_writer = [...]`、`[dependencies] allowed = [...]`、`[tests] roots = [...]`。

## 仓库级测试位置

根目录不设 `tests/`。仓库骨架、门禁与 CI 辅助代码的测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`。契约与无界面客户端测试放在 `testing/`。组件测试必须落在该组件声明的 `tests.roots` 下。
