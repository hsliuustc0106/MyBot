# archgate 规则与 `component.toml`

archgate 在 CI 强制组件边界。实现代码属于 S0 的后续 PR；本文只固定规则清单与字段。除 AG-09 外，规则失败均为硬失败。在没有任何组件的仓库上，全部规则应通过。

## 规则

| ID | 级别 | 一句话定义 |
| --- | --- | --- |
| AG-01 | 硬失败 | `components/` 下每个组件目录必须有一份通过 schema 校验的 `component.toml`。 |
| AG-02 | 硬失败 | 其他组件只能引用目标组件在 `interfaces.public` 中列出的公开接口。 |
| AG-03 | 硬失败 | 组件的实际依赖必须是其 `dependencies.allowed` 的子集。 |
| AG-04 | 硬失败 | `state.sole_writer` 所声明的状态只允许该组件写入。S0 先用夹具中的 SQL 验证规则本身。 |
| AG-05 | 硬失败 | 组件测试必须位于该组件 `tests.roots` 声明的路径下。仓库级测试不属于任何组件，放在 `tools/ci/tests/`。 |
| AG-06 | 硬失败 | 入库文件不得超过约定体积；禁止提交生成物、DSH 运行时、`DSH_HOME` 与日志。 |
| AG-07 | 硬失败 | 密钥扫描：仓库中不得出现密钥、令牌或同类凭据。正例假密钥必须在测试运行时拼出，不得把完整的逼真令牌字符串写入仓库。 |
| AG-08 | 硬失败 | 契约一致性：由契约生成的类型与实现必须与当前契约 schema 一致（S0 只建骨架，具体契约内容属 S1）。 |
| AG-09 | 警告 | 降级检测：见下一节。当前为警告级，不阻断合并。 |

## AG-09 降级检测（草案，开放问题）

**草案定义：** 若一次变更削弱了既有保护，但没有同步更新对应的 ADR 或协议，则发出警告。削弱包括：把门禁从硬失败改为警告或跳过；从必过集合移除基线用例；扩大隔离（`quarantined`）却不附带 issue 与到期日；把契约一致性或密钥扫描改为可选；缩小 archgate 的扫描范围。

该定义仍是开放问题：何谓「既有保护」、如何区分合法的规则演进与静默降级、以及何时升为硬失败，需要在实现 AG-09 之前收紧。在此之前按警告处理，并在 PR 中人工核对。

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

## 仓库级测试位置

根目录不设 `tests/`。仓库骨架、门禁与 CI 辅助代码的测试放在 `tools/ci/tests/`，不受任何组件的 `tests.roots` 约束。组件测试在组件出现后必须落在该组件声明的 `tests.roots` 下。

JSON Schema 与 AG-01…AG-06 的正负例夹具在 S0 的 PR 2 入库。`components/*` 由 S1–S3 随各自首个调用者创建。PR 2 会补齐 `tools/` 下的 archgate 与 CI 辅助代码；在此之前 pyright 只检查 `tools/ci/tests/`。
