# archgate 规则与 `component.toml`

archgate 在 CI 强制组件边界。除 AG-09 外，规则失败均为硬失败。在没有任何组件的仓库上，全部规则应通过。AG-09 只打印 `WARNING`，不改变退出码。

本机与 PR 检查：

```bash
uv run python -m tools.archgate
```

可用 `--root` 指向夹具目录。`--root` 指向不存在的路径时必须失败。默认扫描真实仓库时，AG-01…AG-05 跳过 `tools/archgate/fixtures/` 中故意违规的夹具内容；AG-06 仍扫描该目录，但只跳过 `fixtures/` 的直接子目录中已知的 `ag06_negative` 负例夹具，不按前缀跳过，也不跳过更深层的同名目录。AG-07 扫描仓库内全部文本文件，包括夹具目录。AG-08 只检查扫描根下的 `contracts/`。

部分负例与正例的源码不能以 `.py` / `pyproject.toml` 直接入库（语法错误、star import、lambda 赋值等会触发 ruff）。这些夹具把真实源码提交为同路径加 `.fixture` 后缀的非 Python 数据，例如 `api.py.fixture`、`pyproject.toml.fixture`。测试先复制夹具目录，再把每个 `*.fixture` 写成去掉该后缀的目标文件后运行 archgate。不得用 `VALUE = 1` 之类占位源码代替违规内容。`agXX_negative_*` 在物化之后必须被对应规则拒绝。

## 规则

| ID | 级别 | 一句话定义 |
| --- | --- | --- |
| AG-01 | 硬失败 | `components/` 下每个组件目录必须有一份通过 schema 校验的 `component.toml`。 |
| AG-02 | 硬失败 | 其他组件只能引用目标组件在 `interfaces.public` 中列出的公开接口。 |
| AG-03 | 硬失败 | 组件的实际依赖必须是其 `dependencies.allowed` 的子集。 |
| AG-04 | 硬失败 | `state.sole_writer` 所声明的状态只允许该组件写入。S0 先用夹具中的 SQL 验证规则本身。 |
| AG-05 | 硬失败 | 组件测试必须位于该组件 `tests.roots` 声明的路径下。仓库级测试不属于任何组件，放在 `tools/ci/tests/` 或 `tools/archgate/tests/`。 |
| AG-06 | 硬失败 | 入库文件不得超过约定体积；禁止提交生成物、DSH 运行时、`DSH_HOME` 与日志。 |
| AG-07 | 硬失败 | 密钥扫描：仓库中不得出现密钥、令牌或同类凭据。正例假密钥必须在测试运行时拼出，不得把完整的逼真令牌字符串写入仓库。 |
| AG-08 | 硬失败 | 契约一致性：由契约生成的类型与实现必须与当前契约 schema 一致（S0 只建骨架，具体契约内容属 S1）。 |
| AG-09 | 警告 | 降级检测：见下一节。当前为警告级，不阻断合并。 |

## AG-01…AG-09 的实现约定

JSON Schema 位于 [`tools/archgate/schemas/component.schema.json`](../../tools/archgate/schemas/component.schema.json)。实现位于 `tools/archgate/`。正例与负例夹具位于 `tools/archgate/fixtures/`。

- **AG-01**：`components/` 不存在或为空时通过。每个子目录必须有 `component.toml`；`name` 必须与目录名一致且全局唯一；内容必须通过 schema。未知字段失败。
- **AG-02**：扫描仓库内全部 Python 文件（含 `tools/`、`testing/` 等组件外代码）。引用其他组件时，模块路径必须被该组件 `interfaces.public` 中的某一项覆盖（相等或为其前缀）。例如公开接口 `api` 允许 `beta.api` 与 `from beta import api`，不允许 `beta.internal`。导入组件包本身之后，对该绑定名的属性访问、`getattr`，以及 `__import__(..., fromlist=...)` 的 fromlist 项，都按公开接口检查；无法静态解析的属性访问硬失败。模块路径若以 `components.` 开头，先去掉该前缀再判定组件名。`import components`、`from components import beta`（含别名）以及动态导入裸名 `components` 都视为进入组件包；之后的属性访问与 `getattr` 按该组件的公开接口检查。`import_module.__call__` 与 `__import__.__call__` 视为对该函数的调用。跨组件 `from X import *` 一律拒绝。相对导入先解析成绝对模块路径再检查。`importlib.import_module` 与 `__import__` 的字符串字面量按普通导入检查，包括 `importlib` / `import_module` / `builtins.__import__` 的别名、赋值别名，以及 `getattr(importlib, "import_module")`。若这类调用的模块参数无法静态解析，或别名被重新绑定到未知对象后再调用，视为违规。`__import__` 与 `import_module`（含别名与 `builtins.__import__`）的第一个参数若不是字符串字面量，或字面量等于 `importlib`、`sys`、`builtins`、`pkgutil`、`runpy`、`zipimport`、`unittest`、`unittest.mock`、`mock`、`pydoc`、`pickle`、`_pickle`、`logging.config`，或以这些名字为模块前缀（含 `importlib.util`、`importlib.machinery`、`importlib.resources`），一律硬失败。因此 `__import__("importlib.util").util.find_spec("beta.internal")`、`__import__("sys")`、`__import__("builtins")`、`__import__("pkgutil")` 与 `import_module("pkgutil")` 均拒绝；`__import__("json")` 与 `import_module("json")` 仍按普通导入检查。`import_module` 或 `__import__`（含已跟踪别名、`builtins.__import__`，以及 `getattr` / `vars` / `globals` / `locals` / `__dict__` 查找）只要作为值出现、而不是作为参数已被检查的直接调用目标，即视为无法静态解析的动态导入并硬失败。这覆盖元组/列表/字典/集合字面量、解包赋值、海象运算符、默认参数、关键字参数、返回值、作为参数传递、属性存储与上述查找。模块对象的值跟踪只覆盖：解析到 `components/` 下真实组件的模块及其别名、`components` 包本身，以及反射入口（实际 import 绑定的 `sys` / `sys.modules`、`importlib`、`importlib.util`、`importlib.machinery`、实际 import 绑定的 `builtins`、隐式 `__builtins__`，以及实际 import 绑定的 `pkgutil`、`runpy`、`zipimport`、`unittest`、`unittest.mock`、`mock`、`pydoc`、`importlib.resources`、`pickle`、`_pickle`、`logging.config` 及其加载函数）。未 import 的名字 `sys` / `builtins` 不视为反射入口；只有函数参数按作用域遮蔽同名 import。局部赋值别名如 `s = sys`、`il = importlib`、`m = sys.modules`、`b = builtins`、`u2 = u`（`import unittest as u`）仍跟踪，作为值流出或再访问时硬失败。`importlib.util.find_spec` 在目标是非组件字符串字面量时允许，例如 `importlib.util.find_spec("json")`。`SourceFileLoader`、`SourcelessFileLoader`、`ExtensionFileLoader`、`spec_from_file_location`、`spec_from_loader`、`module_from_spec`、`PathFinder.find_spec` 与 `FileFinder` 不论参数一律硬失败。经 `builtins` / `__builtins__` 及其别名，以属性、下标、`.get`、`__dict__[...]`、`getattr` 或 `vars(...)[...]` 访问 `eval`、`exec`、`compile`、`getattr`、`vars`、`globals`、`locals`、`__import__` 硬失败。`__builtins__` 及其别名与 `builtins.__dict__`、`vars(builtins)` 一样视为 builtins 映射。这些映射只允许带安全字面量键的下标，以及 `.get(安全字面量)`；其他属性（含 `__getitem__`、`items`、`values`、`keys`、`copy`）、迭代、`**` 解包或把映射传给调用均硬失败。反射入口或 builtins 映射若赋给非简单 Name 目标（含属性、下标、for、with-as、元组解包）也硬失败；简单 Name 目标继续跟踪。属性名 `.modules`、`.util`、`.machinery` 仅在接收者可证明为已跟踪的 `sys` / `importlib`（含其赋值别名）时视为反射入口；`self.modules = cfg.modules` 这类普通属性赋值允许。组件模块对象作为值流出时，AG-02 报告「组件模块对象作为值流出」，同一文件只报告一次；AG-03 不再把该流出重复记为无法静态解析的动态导入。非组件模块如 `json`、`os`、`pytest`、`jsonschema` 可以作为值、返回值或调用参数，例如 `print(json)`、`return json`、`inspect.getfile(os)`。已跟踪的组件模块、`components` 包、`sys` / `sys.modules`、`importlib` 同样只能作为直接名字绑定，或直接属性访问、直接调用；出现在其他表达式位置即硬失败。这些位置包括非 `sys.modules["..."]` 字面量的下标、三元表达式、布尔运算、容器字面量、星号解包、返回值，以及除 `getattr`、`vars` 和动态导入 `package=` 以外的调用参数。把裸的已跟踪组件模块传给本地函数（含 `*args`）硬失败，并按「组件模块对象作为值流出」报告。`operator.attrgetter` 与 `operator.methodcaller` 访问 `importlib`、`import_module` 或 `__import__`，或引用 `resolve_name`、`locate`、`files`、`loads`、`dictConfig` 等加载方法名，或作用于已跟踪反射/加载模块，也硬失败。`functools.partial` 包装上述反射/加载可调用对象（含 `import_module`、`run_module`、`mock.patch`、`locate`、`help`、`__import__`、`getattr`、`eval`、`exec`）同样硬失败。括号包裹的名字仍视为直接绑定。链式赋值的每个目标都绑定到同一个值。海象表达式的结果继续按模块对象解析。`vars()` 或 `__dict__` 若取自已跟踪模块且作为值使用，而不是立刻下标或 `.get`，硬失败。`from sys import modules`、`import sys as s` 后的 `s.modules`，以及 `sys.modules` 的赋值别名，同样解析。`globals()["name"]`、`locals()["name"]` 与无参 `vars()["name"]` 按当前作用域中的名字解析。`__builtins__["__import__"]` 视为动态导入。绑定按模块、函数、类、lambda 与推导式作用域区分，并沿外层函数作用域查找闭包名字；`global` 赋值写回模块作用域。参数或局部名只在自身作用域内视为组件模块。作用域无法判定时保持失败即拒绝。`eval`、`exec`、`compile` 与 `help` 视为无法静态解析的动态代码并硬失败，包括 `from builtins import exec as run` 这类别名。经 `builtins` 或 `__builtins__` 访问 `__import__`、`eval`、`exec`、`getattr`、`vars` 或 `help` 同样硬失败。因此 `help("beta.internal")`、`__builtins__.get("help")` 与 `__builtins__["help"]` 均拒绝。公开属性链如 `beta.api.X` 是对公开接口的已解析访问，可以作为调用参数或注解。把裸的已跟踪模块对象本身当作值传递，例如 `print(beta)`，仍按失败即拒绝处理。注释中的提及不扫描。无法解析的 Python 文件是硬失败。在非本组件代码中，若点分名 `<组件>.<非公开子模块>` 或指向 `components/<其他组件>/` 且不是该组件公开接口的路径字符串，作为调用参数出现，或先赋给名字 / 属性 / 容器后再流入调用，按 AG-02 违规。字符串值跟踪跟随多跳赋值别名，因此 `x = "beta.internal"; y = x; f(y)` 拒绝。文档字符串与单独的字符串表达式语句不扫描。`print`、`logging.*` / `logger.*` 方法、`warnings.warn`，以及异常构造器的消息参数视为纯输出汇，不按该兜底规则检查。普通字符串如 `"hello"`、`"json.dumps"`，以及公开接口字符串 `"beta.api"`，仍然允许。`pkgutil` / `runpy` / `zipimport` / `unittest` / `unittest.mock` / `mock` / `pydoc` / `importlib.resources` / `pickle` / `_pickle` / `logging.config` 与 `sys` / `importlib` / `builtins` 一样纳入反射跟踪。`pydoc.locate` / `safeimport` / `resolve` / `render_doc` 与 `importlib.resources.files` / `path` / `read_text` / `read_binary` / `contents` / `open_text` / `open_binary` / `is_resource` / `as_file` 按名字加载入口检查。`pickle.loads` / `pickle.load` / `pickle.Unpickler` 与 `_pickle` 对应入口，以及 `logging.config.fileConfig` / `listen`，一律硬失败。`importlib.resources` 允许指向本组件的静态字符串字面量，例如组件 `alpha` 内的 `importlib.resources.files("alpha")`；跨组件内部目标与非字面量目标仍拒绝。`logging.config.dictConfig` 仅在参数为静态可验证的字面量 dict，且不含 `()` factory、`class`、点分目标、`://` 协议串（含 `ext://`、`cfg://`）、动态键值或跨组件引用时允许，例如 `dictConfig({"version": 1})`。因此 `dictConfig({"version": 1, "x": "ext://beta"})` 拒绝。对这些模块做 `getattr`、读取 `.__dict__` 或 `vars(...)`、对其加载函数取 `.__call__`、把模块或其加载函数作为值传递（调用参数、返回值、非 Name 赋值、容器）均硬失败。加载函数上的属性访问改为失败即拒绝的允许名单：仅 `patch` 允许 `object` / `dict` / `multiple` / `stopall`，且这些属性只允许作为直接调用目标，例如 `patch.object(...)`、`patch.dict(...)`、`patch.multiple(...)`、`patch.stopall()`。把 `patch.<attr>` 赋给变量或作为值传递硬失败，因此 `p = patch.multiple; p(...)` 与 `p = patch.dict; p(...)` 均拒绝。其它加载函数不允许任何属性。任意 `.__globals__` 属性访问硬失败，包括 `patch.stopall.__globals__` 与 `def f(): pass; f.__globals__[...]`。`getattr(obj, "__globals__")`、经字符串别名解析到 `"__globals__"` 的 `getattr`，以及 `operator.attrgetter("__globals__")` 同样硬失败。`attrgetter` 的每个可静态解析或字面量字符串参数按 `"."` 分段，任一段等于 `"__globals__"` 即拒绝，因此 `attrgetter("a.__globals__")` 与 `attrgetter("x", "a.__globals__")` 均拒绝。`attrgetter("name")` 与 `attrgetter("user.name")` 仍允许。`importlib.__dict__` 与 `vars(importlib)` 硬失败。因此 `pydoc.locate.__globals__`、`resolve_name.__globals__`、`importlib.import_module.__globals__`、`.__closure__`、`.__code__`、`.__builtins__` 均拒绝。S0 只做静态 AST 边界检查；运行时对象图内省（例如 `object.__subclasses__` 与 `gc.get_objects`）不在 S0 静态 AST 范围内。这些加载模块及其子模块上的属性访问、`Import` 与 `ImportFrom` 改为失败即拒绝的允许名单：仅允许已跟踪的根模块本身，以及显式允许的子模块 `unittest.mock`、`importlib.util`、`importlib.machinery`、`importlib.resources` 与 `logging.config`。`importlib` 纳入该名单，仅允许 `import_module`、`util`、`machinery` 与 `resources` 及其已跟踪符号。对 `importlib` 及其赋值别名的属性访问执行同一允许名单；其它属性一律拒绝，包括 `_bootstrap`、`_bootstrap_external`、`reload`、`find_loader` 与 `__dict__`。`vars(importlib)` 同样拒绝。其它子模块一律拒绝，包括 `unittest.loader`、`importlib._bootstrap`、`importlib._bootstrap_external`、`importlib.metadata`、`logging.config.*`、`pkgutil.*`、`pydoc.*`、`runpy.*`、`zipimport.*` 与 `pickle.*`。因此 `import unittest.loader`、`import unittest.loader as ul`、`from importlib._bootstrap import _gcd_import`、`import importlib._bootstrap as b`、`import importlib; importlib._bootstrap._gcd_import(...)` 与 `import importlib as il; il._bootstrap._gcd_import(...)` 均拒绝。`ImportFrom` 仅允许已跟踪的加载函数，以及 `unittest.mock` 与 `unittest.TestCase`。`from pydoc import doc`、`from unittest import defaultTestLoader`、`from unittest.loader import TestLoader`、`from pkgutil import get_data`、`from logging.config import DictConfigurator` 与 `from pydoc import *` 均拒绝。因此 `pkgutil.__dict__["resolve_name"]`、`pydoc.__dict__["locate"]`、`pydoc.doc`、`pkgutil.get_data`、`unittest.defaultTestLoader` 与 `unittest.TestLoader` 均拒绝。函数参数或局部变量若遮蔽 builtin `help`，仅在函数 / lambda 的 `body` 内不按动态代码检查。`args.defaults`、`args.kw_defaults`、`decorator_list`、参数注解与 `returns` 在外层作用域求值，其中的 builtin `help` 仍拒绝。`help = help` 的右侧在绑定前求值，若该作用域尚未安全遮蔽 `help` 则拒绝。推导式最外层 iterable 在外层作用域求值。因此 `def f(help=help)`、`(lambda help=help: ...)`、`help = help` 与 `[help(...) for help in [help]]` 均拒绝。`def describe(help: str): return help`、`help = "usage"`、`help(...)` 以外的 `argparse` `help="..."` 关键字参数仍允许。`help(...)` 与 `__builtins__.get("help")` 仍拒绝。`pkgutil.resolve_name` / `get_loader` / `find_loader`、带 path 的 `iter_modules` / `walk_packages`、`runpy.*`、`zipimport.*`，以及 `unittest.mock.patch` / `patch.object` / `patch.dict` / `patch.multiple` 与 `mock.patch*` 别名（含 `from unittest.mock import patch`）视为按名字加载的入口：目标参数必须是字符串字面量，且第一个点分段不是组件名也不是 `components`，路径也不在 `components/` 下；非字面量参数硬失败。组件代码中 `unittest.mock.patch.object` / `patch.dict` / `patch.multiple` 在目标不是字符串时失败即拒绝，只有 `patch.stopall()` 与静态安全的字符串目标可以通过。因此 `__import__("pkgutil").resolve_name(...)`、`getattr(pkgutil, "resolve_name")(...)`、`pkgutil.resolve_name.__call__(...)`、把 `pkgutil` 传给本地函数，以及 `import unittest as u; u2 = u; u2.mock.patch("beta.internal.X")` 均拒绝。直接调用且目标为非组件字面量时仍允许，例如 `pkgutil.resolve_name("json")`。`pkgutil.resolve_name` 的 `module:attr` 形式按点分名处理，因此 `beta:internal` 与 `beta.api:_private` 均拒绝。在任意表达式上读取名为 `sys`、`importlib`、`builtins`、`__builtins__`、`__import__` 或 `import_module` 的属性时，除非该属性是直接 import 得到的对应反射入口上的合法访问（例如 `importlib.import_module`、`builtins.__import__`），否则硬失败。因此 `os.sys`、`typing.sys`、`inspect.sys`、`logging.sys`、`importlib.sys`、`x.importlib`、`json.__builtins__` 均拒绝。`print(os.sys.argv)` 按设计硬失败，因为该规则拒绝任意表达式上的 `os.sys`。任何 `<expr>.modules[...]` 或 `<expr>.modules.get(...)`，若 `expr` 不能证明是直接 import 的 `sys`（含其 import 别名），也硬失败，包括 `os.sys.modules.get("beta")` 与 `m = os.sys; m.modules["beta"]`；`sys.modules["json"]`、`print(sys.argv)` 与 `builtins.len` 仍允许。
- **AG-03**：实际依赖包括对其他组件的导入（含相对导入与可解析的动态导入）、非标准库的第三方导入，以及组件内 `pyproject.toml` 声明的依赖。上述集合必须是 `dependencies.allowed` 的子集。允许列表可以包含尚未使用的项。无法解析的 Python 文件或 `pyproject.toml` 是硬失败。无法静态解析的动态导入视为违规。
- **AG-04**：同一状态不得被两个组件同时声明为 `sole_writer`。S0 扫描 SQL 文件中的写入语句（`INSERT` / `UPDATE` / `DELETE` / `CREATE TABLE` / `DROP TABLE` / `ALTER TABLE` / `TRUNCATE` / `REPLACE`），包括 SQLite 冲突子句如 `INSERT OR IGNORE INTO` 与 `UPDATE OR REPLACE`，以及 `CREATE TABLE` / `CREATE TEMP TABLE` / `CREATE TEMPORARY TABLE`（含 `IF NOT EXISTS`）。表名可为未加引号标识符，或 `"runs"`、`` `runs` ``、`[runs]`，也可带 schema 前缀如 `main.runs`。`SELECT` 不算写入。真实仓库只扫描 `components/` 下的 SQL；规则本身用夹具验证。真实组件出现后再扩展到实现代码。
- **AG-05**：`test_*.py`、`*_test.py`、`conftest.py` 以及 `*.test.ts` / `*.spec.ts` 等视为测试文件。位于某组件目录内的测试必须落在该组件 `tests.roots` 下。`tests.roots` 必须是组件目录内的相对路径，拒绝 `.`、`..`、绝对路径以及逃出组件目录的路径。组件外的测试只能放在 `tools/ci/tests/` 或 `tools/archgate/tests/`。
- **AG-06**：单文件上限 **1 MiB**（1,048,576 字节）。禁止出现 `DSH_HOME/`、`.dsh/`、`dsh-home/`、`logs/`、`log/`、`*.log`、`node_modules/`、`__pycache__/`、`dist/`、`build/` 以及 `*.pyc`。禁止目录名按大小写不敏感匹配，例如 `dsh_home/`、`Logs/`。

夹具命名：`agXX_positive_*` 必须通过全部规则；`agXX_negative_*` 在按上面的 `.fixture` 规则物化之后，必须至少被对应规则拒绝。AG-07 的负例不得把完整假密钥写入仓库，只在测试运行时于临时目录拼出。

- **AG-07**：扫描仓库文本文件。命中私钥头、GitHub 令牌、AWS 访问密钥、`sk-` / `sk-ant-` 模型密钥、Slack `xox[baprs]-` 令牌，或个人主目录下的 `DSH_HOME` / 日志路径，即为硬失败。报告只写规则与路径，不回显疑似密钥。正例假密钥必须在测试运行时拼出。
- **AG-08**：`contracts/` 不存在、为空、或只有 `README.md` / `.gitkeep` 时通过。一旦出现 JSON 或 YAML 契约文件，必须能解析，并且由 `contracts/manifest.yaml`、`manifest.yml` 或 `manifest.json` 登记。manifest 的 `schema_version` 必须为 `1`，`contracts` 为数组，每项含 `id` 与相对 `path`。磁盘上的契约文件与 manifest 必须一一对应。未知字段、缺文件、未登记文件或逃出 `contracts/` 的路径均为硬失败。S0 不规定具体契约 schema 内容。
- **AG-09**：警告级。当前检查：`tools/archgate/rules/__init__.py` 的 `RULES` 是否仍注册 AG-01…AG-08；`pr.yml` 是否仍运行 archgate 或 `tools.ci.check`；`cases.yaml` 中 `quarantined` 是否缺少 issue 或到期日；相对 `origin/main` 或 `main` 是否删除了基线测试文件。警告不导致非零退出。定义收紧前，评审仍按本节清单人工核对。

## AG-09 降级检测（草案，开放问题）

**草案定义：** 若一次变更削弱了既有保护，但没有同步更新对应的 ADR 或协议，则发出警告。削弱包括：把门禁从硬失败改为警告或跳过；从必过集合移除基线用例；扩大隔离（`quarantined`）却不附带 issue 与到期日；把契约一致性或密钥扫描改为可选；缩小 archgate 的扫描范围。

该定义仍是开放问题：何谓「既有保护」、如何区分合法的规则演进与静默降级、以及何时升为硬失败。在此之前 AG-09 按警告处理，不阻断合并，并在 PR 中人工核对。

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

根目录不设 `tests/`。仓库骨架、门禁与 CI 辅助代码的测试放在 `tools/ci/tests/` 与 `tools/archgate/tests/`，不受任何组件的 `tests.roots` 约束。组件测试在组件出现后必须落在该组件声明的 `tests.roots` 下。

`components/*` 由 S1–S3 随各自首个调用者创建。具体契约内容属 S1。
