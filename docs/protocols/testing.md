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

`.github/workflows/pr.yml` 在拉取请求上跑同样这些检查。archgate 负例夹具若不能以 `.py` 直接入库，测试从夹具目录中已提交的 `*.fixture` 文件物化后再跑门禁，见 [archgate.md](archgate.md)。`.github/workflows/repo-guard.yml` 由 `pull_request_target` 触发：`trusted/` 检出当前 `main`（`base.ref`），从该树取闸门脚本，对 PR 树运行削弱检测。`main` 的 pytest 从 `trusted/` 运行，`MYBOT_REPO_ROOT` 指向 PR 树，当前骨架测试只读取该树中的文件。后续切片目录是否存在只由测试文件所在树判断。`repo-guard.yml` 的安全断言读取 PR 树。收集 PR 的 pytest node id 时会 import PR 的 `conftest.py` 与测试模块，即执行 PR 代码。权限只读、无密钥、无缓存。fork PR 失败关闭。`main.yml` 与完整 L0 一条命令仍留给 S0 的后续 PR。QA 在触及门禁的 PR 上须用 `main` 的测试检查 PR。

## 注册与隔离（后续）

- 磁盘上的用例文件必须有注册项；新增未注册文件应失败。
- `quarantined` 必须带关联 issue 与到期日。
- L2/L3 的 `participants.real` 必须非空。

## 密钥扫描正例

AG-07 的正例（故意放入假密钥、期望扫描失败）**必须在测试运行时拼出假密钥**，不得把看起来像真实令牌的完整字符串写入仓库。否则会触发 GitHub 推送保护，导致无法推送或误报。假密钥只存在于测试进程内存中。
