from __future__ import annotations

import os
from pathlib import Path

from pytest import CaptureFixture
from tools.ci.comment_ban import CommentHit, main, scan_js, scan_python, scan_repo

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]
_ENV_ROOT = os.environ.get("MYBOT_REPO_ROOT")
ROOT = Path(_ENV_ROOT).resolve() if _ENV_ROOT else _DEFAULT_ROOT
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "comment_ban"
ADR_LINK = "docs/adr/0007-automated-merge-policy.md"


def test_live_repo_has_only_allowed_comments() -> None:
    hits = scan_repo(ROOT)
    assert hits == ()


def test_python_hash_comment_is_rejected() -> None:
    hits = scan_python("VALUE = 1  # forbidden\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1
    assert hits[0].line == 1


def test_python_line_one_shebang_is_allowed() -> None:
    hits = scan_python("#!/usr/bin/env python3\nVALUE = 1\n", path="sample.py", repo_root=ROOT)
    assert hits == ()


def test_python_line_one_invalid_hashbang_is_rejected() -> None:
    hits = scan_python("#! TODO: bypass\nVALUE = 1\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1
    assert hits[0].line == 1


def test_python_shebang_after_line_one_is_rejected() -> None:
    hits = scan_python("VALUE = 1\n#!/usr/bin/env python3\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1
    assert hits[0].line == 2


def test_python_string_hash_and_url_are_allowed() -> None:
    text = 'HASH = "value # not a comment"\nURL = "https://example.com"\n'
    assert scan_python(text, path="sample.py", repo_root=ROOT) == ()


def test_python_bare_https_comment_is_allowed() -> None:
    hits = scan_python("# https://example.com/docs\nVALUE = 1\n", path="sample.py", repo_root=ROOT)
    assert hits == ()


def test_python_bare_http_comment_is_allowed() -> None:
    hits = scan_python("# http://example.com/docs\nVALUE = 1\n", path="sample.py", repo_root=ROOT)
    assert hits == ()


def test_python_bare_existing_repo_path_is_allowed() -> None:
    hits = scan_python(f"# {ADR_LINK}\nVALUE = 1\n", path="sample.py", repo_root=ROOT)
    assert hits == ()


def test_python_repo_path_with_anchor_and_line_is_allowed() -> None:
    anchored = scan_python(f"# {ADR_LINK}#decision\n", path="sample.py", repo_root=ROOT)
    lined = scan_python(f"# {ADR_LINK}:12\n", path="sample.py", repo_root=ROOT)
    assert anchored == ()
    assert lined == ()


def test_python_broken_repo_path_is_rejected() -> None:
    hits = scan_python("# docs/does-not-exist.md\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1


def test_python_prose_plus_url_is_rejected() -> None:
    hits = scan_python("# see https://example.com\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1


def test_python_plain_prose_is_rejected() -> None:
    hits = scan_python("# plain prose is forbidden\n", path="sample.py", repo_root=ROOT)
    assert len(hits) == 1


def test_python_noqa_and_type_ignore_are_rejected() -> None:
    noqa = scan_python("VALUE = 1  # noqa\n", path="sample.py", repo_root=ROOT)
    typed = scan_python("VALUE = 1  # type: ignore\n", path="sample.py", repo_root=ROOT)
    pyright = scan_python("# pyright: ignore\n", path="sample.py", repo_root=ROOT)
    assert len(noqa) == 1
    assert len(typed) == 1
    assert len(pyright) == 1


def test_js_line_and_block_comments_are_rejected() -> None:
    line = scan_js("// forbidden\nconst value = 1;\n", path="sample.ts", repo_root=ROOT)
    block = scan_js("/* forbidden */\nconst value = 1;\n", path="sample.ts", repo_root=ROOT)
    assert len(line) == 1
    assert len(block) == 1


def test_js_string_url_and_regex_are_allowed() -> None:
    text = 'const url = "https://example.com";\nconst pattern = /https:\\/\\//;\n'
    assert scan_js(text, path="sample.ts", repo_root=ROOT) == ()


def test_js_bare_https_comment_is_allowed() -> None:
    hits = scan_js("// https://example.com/docs\n", path="sample.ts", repo_root=ROOT)
    block = scan_js("/* https://example.com/docs */\n", path="sample.ts", repo_root=ROOT)
    assert hits == ()
    assert block == ()


def test_js_prose_plus_url_is_rejected() -> None:
    hits = scan_js("// ref: https://example.com\n", path="sample.ts", repo_root=ROOT)
    assert len(hits) == 1


def test_js_ts_ignore_and_eslint_disable_are_rejected() -> None:
    ts_ignore = scan_js("// @ts-ignore\n", path="sample.ts", repo_root=ROOT)
    eslint = scan_js("// eslint-disable\n", path="sample.ts", repo_root=ROOT)
    assert len(ts_ignore) == 1
    assert len(eslint) == 1


def test_js_line_one_shebang_is_allowed() -> None:
    hits = scan_js("#!/usr/bin/env node\nconst value = 1;\n", path="sample.js", repo_root=ROOT)
    assert hits == ()


def test_js_line_one_invalid_hashbang_is_rejected() -> None:
    hits = scan_js("#! TODO: bypass\nconst value = 1;\n", path="sample.js", repo_root=ROOT)
    ts_hits = scan_js("#! TODO: bypass\nconst value = 1;\n", path="sample.ts", repo_root=ROOT)
    assert len(hits) == 1
    assert hits[0].line == 1
    assert len(ts_hits) == 1
    assert ts_hits[0].line == 1


def test_js_increment_division_does_not_hide_comments() -> None:
    increment = scan_js("const y = x++ / 2; // forbidden prose\n", path="a.ts", repo_root=ROOT)
    decrement = scan_js("const y = x-- / 2; // forbidden prose\n", path="a.ts", repo_root=ROOT)
    assert len(increment) == 1
    assert increment[0].line == 1
    assert len(decrement) == 1
    assert decrement[0].line == 1


def test_tsx_generic_arrow_does_not_hide_later_comments() -> None:
    sources = (
        "const id = <T,>(x: T) => x;\n// hidden prose\n/* hidden block */\n",
        "return <T,>(x: T) => x;\n// hidden prose\n",
        "const id = <T extends Foo>(x: T) => x;\n// hidden prose\n",
        "const id = <T extends string>(x: T) => x;\n// hidden prose\n",
        "const id = <T, U>(a: T, b: U) => a;\n// hidden prose\n",
    )
    for source in sources:
        hits = scan_js(source, path="sample.tsx", tsx=True, repo_root=ROOT)
        assert hits, source
        assert any("hidden" in hit.text for hit in hits), source


def test_tsx_jsx_text_with_slashes_and_urls_is_allowed() -> None:
    url = scan_js(
        "const el = <div>https://example.com</div>;\n",
        path="sample.tsx",
        tsx=True,
        repo_root=ROOT,
    )
    slashes = scan_js(
        "const el = <div>see // not a comment</div>;\n",
        path="sample.tsx",
        tsx=True,
        repo_root=ROOT,
    )
    after = scan_js(
        "const el = <div>https://example.com</div>;\n// hidden prose\n",
        path="sample.tsx",
        tsx=True,
        repo_root=ROOT,
    )
    assert url == ()
    assert slashes == ()
    assert len(after) == 1
    assert after[0].line == 2


def test_comment_ban_scans_sources_under_log_directories(tmp_path: Path) -> None:
    log_dir = tmp_path / "components" / "demo" / "log"
    log_dir.mkdir(parents=True)
    (log_dir / "mod.py").write_text("VALUE = 1  # prose\n", encoding="utf-8")
    hits = scan_repo(tmp_path)
    assert len(hits) == 1
    assert hits[0].path == "components/demo/log/mod.py"


def test_fixture_files_match_expected_outcomes() -> None:
    allowed = (
        "positive_python_shebang.py",
        "positive_python_url.py",
        "positive_python_path.py",
        "positive_python_strings.py",
        "positive_js_url.ts",
        "positive_js_strings.ts",
    )
    rejected = (
        "negative_python_prose.py",
        "negative_python_prose_url.py",
        "negative_python_noqa.py",
        "negative_python_type_ignore.py",
        "negative_python_broken_path.py",
        "negative_js_line.ts",
        "negative_js_block.ts",
        "negative_js_ts_ignore.ts",
        "negative_js_prose_url.ts",
    )
    for name in allowed:
        hits = _scan_fixture(name)
        assert hits == (), name
    for name in rejected:
        hits = _scan_fixture(name)
        assert hits, name
        assert hits[0].line >= 1


def _scan_fixture(name: str) -> tuple[CommentHit, ...]:
    text = (FIXTURES / f"{name}.fixture").read_text(encoding="utf-8")
    if name.endswith(".py"):
        return scan_python(text, path=name, repo_root=ROOT)
    return scan_js(text, path=name, tsx=name.endswith((".tsx", ".jsx")), repo_root=ROOT)


def test_cli_fails_on_fixture_tree_with_prose(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    target = tmp_path / "pkg"
    target.mkdir()
    (target / "bad.py").write_text("VALUE = 1  # prose\n", encoding="utf-8")
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "bad.py:1:" in captured.out


def test_cli_passes_on_link_only_tree(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "note.md").write_text("ok\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text(
        "#!/usr/bin/env python3\n# https://example.com\n# docs/note.md\nVALUE = 1\n",
        encoding="utf-8",
    )
    (tmp_path / "ok.ts").write_text("// docs/note.md\nexport const value = 1;\n", encoding="utf-8")
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "通过" in captured.out
