from __future__ import annotations

import os
from pathlib import Path

from pytest import CaptureFixture
from tools.ci.import_guard import main, scan_file, scan_js, scan_python, scan_repo

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]
_ENV_ROOT = os.environ.get("MYBOT_REPO_ROOT")
ROOT = Path(_ENV_ROOT).resolve() if _ENV_ROOT else _DEFAULT_ROOT
STDLIB = frozenset({"os", "sys", "pathlib", "__future__"})
COMPONENTS = frozenset({"runtime", "harness", "web_ui"})


def test_live_repo_passes_import_guard() -> None:
    hits = scan_repo(ROOT)
    assert hits == ()


def test_components_importing_testing_is_rejected() -> None:
    hits = scan_python(
        "from testing.fakes.harness_fake import FakeHarness\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-components" for hit in hits)


def test_components_importing_tools_is_rejected() -> None:
    hits = scan_python(
        "from tools.ci.check import main\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-components" for hit in hits)


def test_component_tests_may_import_testing() -> None:
    hits = scan_python(
        "from testing.fakes.harness_fake import FakeHarness\n",
        path="components/alpha/tests/test_mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert hits == ()


def test_mybot_importing_runtime_internal_is_rejected() -> None:
    hits = scan_python(
        "from runtime." + "assemble import assemble\n",
        path="mybot/cli.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-mybot" for hit in hits)


def test_mybot_importing_other_component_is_rejected() -> None:
    hits = scan_python(
        "from components.session_manager.api import SessionManager\n",
        path="mybot/cli.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-mybot" for hit in hits)


def test_mybot_runtime_api_import_is_allowed() -> None:
    hits = scan_python(
        "from components.runtime.api import main\nimport sys\nfrom mybot.cli import main as cli\n",
        path="mybot/cli.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert hits == ()


def test_tools_importing_components_is_rejected() -> None:
    hits = scan_python(
        "from components.runtime.api import main\n",
        path="tools/ci/sample.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-tools" for hit in hits)


def test_tools_importing_mybot_is_rejected() -> None:
    hits = scan_python(
        "import mybot.cli\n",
        path="tools/ci/sample.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-tools" for hit in hits)


def test_tools_importing_bare_component_package_is_rejected() -> None:
    hits = scan_python(
        "from runtime.api import main\n",
        path="tools/archgate/sample.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "layer-tools" for hit in hits)


def test_dynamic_import_module_is_rejected() -> None:
    hits = scan_python(
        "import importlib\nimportlib.import_module('runtime.api')\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_from_importlib_import_module_is_rejected() -> None:
    hits = scan_python(
        "from importlib import import_module\n",
        path="mybot/cli.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_dunder_import_is_rejected() -> None:
    hits = scan_python(
        "__import__('runtime.api')\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_builtins_dunder_import_is_rejected() -> None:
    hits = scan_python(
        "import builtins\nbuiltins.__import__('runtime.api')\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_importlib_dunder_import_is_rejected() -> None:
    hits = scan_python(
        "import importlib\nimportlib.__import__('runtime.api')\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_spec_from_file_location_is_rejected() -> None:
    hits = scan_python(
        "import importlib.util\nimportlib.util.spec_from_file_location('x', 'y.py')\n",
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_exec_module_is_rejected() -> None:
    hits = scan_python(
        "loader.exec_module(module)\n",
        path="mybot/cli.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert any(hit.rule == "dynamic-import" for hit in hits)


def test_python_string_with_import_text_is_allowed() -> None:
    hits = scan_python(
        'TEXT = "from testing.fakes import FakeHarness"\n',
        path="components/alpha/mod.py",
        repo_root=ROOT,
        component_names=COMPONENTS,
        stdlib=STDLIB,
    )
    assert hits == ()


def test_web_ui_importing_testing_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "components" / "web_ui" / "src" / "app.ts"
    source.parent.mkdir(parents=True)
    target = tmp_path / "testing" / "web_ui" / "server.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const value = 1;\n", encoding="utf-8")
    source.write_text('import { value } from "../../../testing/web_ui/server";\n', encoding="utf-8")
    hits = scan_file(source, relative="components/" + "web_ui/src/app.ts", repo_root=tmp_path)
    assert any(hit.rule == "ts-web-ui-boundary" for hit in hits)


def test_web_ui_importing_contracts_is_allowed(tmp_path: Path) -> None:
    source = tmp_path / "components" / "web_ui" / "src" / "protocol.ts"
    source.parent.mkdir(parents=True)
    target = tmp_path / "contracts" / "generated" / "ts" / "chat_c1.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const PROTOCOL = 1;\n", encoding="utf-8")
    source.write_text(
        'import { PROTOCOL } from "../../../contracts/generated/ts/chat_c1";\n',
        encoding="utf-8",
    )
    hits = scan_file(source, relative="components/" + "web_ui/src/protocol.ts", repo_root=tmp_path)
    assert hits == ()


def test_web_ui_internal_import_is_allowed(tmp_path: Path) -> None:
    source = tmp_path / "components" / "web_ui" / "src" / "main.ts"
    source.parent.mkdir(parents=True)
    target = source.parent / "app.ts"
    target.write_text("export const value = 1;\n", encoding="utf-8")
    source.write_text('import { value } from "./app";\n', encoding="utf-8")
    hits = scan_file(source, relative="components/" + "web_ui/src/main.ts", repo_root=tmp_path)
    assert hits == ()


def test_testing_web_ui_importing_src_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "testing" / "web_ui" / "server.ts"
    source.parent.mkdir(parents=True)
    target = tmp_path / "components" / "web_ui" / "src" / "app.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const value = 1;\n", encoding="utf-8")
    source.write_text(
        'import { value } from "../../components/' + 'web_ui/src/app";\n',
        encoding="utf-8",
    )
    hits = scan_file(source, relative="testing/web_ui/server.ts", repo_root=tmp_path)
    assert any(hit.rule == "ts-testing-boundary" for hit in hits)


def test_js_repo_root_escape_is_rejected(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    source = repo / "components" / "web_ui" / "src" / "app.ts"
    source.parent.mkdir(parents=True)
    source.write_text('import { value } from "../../../../outside";\n', encoding="utf-8")
    hits = scan_file(source, relative="components/" + "web_ui/src/app.ts", repo_root=repo)
    assert any(hit.rule == "ts-escape" for hit in hits)


def test_js_string_with_import_text_is_allowed(tmp_path: Path) -> None:
    source = tmp_path / "components" / "web_ui" / "src" / "strings.ts"
    source.parent.mkdir(parents=True)
    source.write_text(
        "export const text = \"import { x } from '../../../testing/web_ui/server'\";\n"
        "export const other = 'require(\"../../testing/secret\")';\n",
        encoding="utf-8",
    )
    hits = scan_js(
        source.read_text(encoding="utf-8"),
        path="components/" + "web_ui/src/strings.ts",
        source=source,
        repo_root=tmp_path,
    )
    assert hits == ()


def test_js_comment_with_import_text_is_allowed(tmp_path: Path) -> None:
    source = tmp_path / "components" / "web_ui" / "src" / "app.ts"
    source.parent.mkdir(parents=True)
    text = '// import { x } from "../../../testing/web_ui/server"\nexport const value = 1;\n'
    source.write_text(text, encoding="utf-8")
    hits = scan_js(
        text,
        path="components/" + "web_ui/src/app.ts",
        source=source,
        repo_root=tmp_path,
    )
    assert hits == ()


def test_python_under_log_directory_is_still_scanned(tmp_path: Path) -> None:
    target = tmp_path / "components" / "alpha" / "log" / "mod.py"
    target.parent.mkdir(parents=True)
    target.write_text("from testing.fakes import FakeHarness\n", encoding="utf-8")
    hits = scan_repo(tmp_path)
    assert any(hit.path == "components/alpha/log/mod.py" for hit in hits)


def test_cli_fails_on_layer_violation(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    target = tmp_path / "components" / "alpha" / "mod.py"
    target.parent.mkdir(parents=True)
    target.write_text("from testing.fakes import FakeHarness\n", encoding="utf-8")
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "components/alpha/mod.py:1:" in captured.out


def test_cli_passes_on_clean_tree(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    target = tmp_path / "mybot" / "cli.py"
    target.parent.mkdir(parents=True)
    target.write_text("from components.runtime.api import main\n", encoding="utf-8")
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "通过" in captured.out
