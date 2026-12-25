# ADR-0006：类型检查使用 pyright，并对新代码启用 strict

- 状态：已接受（仓库所有者 2026-12-25 决定）
- 日期：2026-12-25
- 切片：S0

## 背景

切片 issue 曾将「类型检查用 pyright 还是 mypy」列为开放问题。PR 1 需要一种检查器，以便根 `pyproject.toml` 与最小 CI 能跑通。仓库所有者于 2026-12-25 决定采用 pyright strict。

## 决策

- 类型检查使用 **pyright**。
- 对本仓库新代码使用 `typeCheckingMode = "strict"`。
- 当前没有既有类型注释或 mypy 插件依赖；pyright 的 strict 模式能在组件出现之前就把未标注与可选值问题变成硬失败。

## 后果

- 本机与 PR 工作流执行 `uv run pyright`。
- 新增 Python 代码需要完整的类型标注。
- 若后续引入只支持 mypy 的插件，再开 ADR 重评。

## 备选

- mypy：生态成熟，但本仓库没有必须依赖 mypy 的插件或存量配置。
- 暂不启用类型检查：与「门禁必须是硬失败」不符，后续 PR 会在零类型约束下合入。
