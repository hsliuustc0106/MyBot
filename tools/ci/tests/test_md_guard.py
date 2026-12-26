from __future__ import annotations

import os
from pathlib import Path

from pytest import CaptureFixture
from tools.ci.md_guard import main, scan_file, scan_repo

_DEFAULT_ROOT = Path(__file__).resolve().parents[3]
_ENV_ROOT = os.environ.get("MYBOT_REPO_ROOT")
ROOT = Path(_ENV_ROOT).resolve() if _ENV_ROOT else _DEFAULT_ROOT


def test_live_repo_markdown_passes_md_guard() -> None:
    hits = scan_repo(ROOT)
    assert hits == ()


def test_disallowed_markdown_directory_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "components" / "demo" / "README.md"
    target.parent.mkdir(parents=True)
    target.write_text("# stray\n", encoding="utf-8")
    hits = scan_repo(tmp_path)
    assert any(hit.rule == "location" and hit.path == "components/demo/README.md" for hit in hits)


def test_disallowed_root_markdown_filename_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "NOTES.md").write_text("# notes\n", encoding="utf-8")
    hits = scan_repo(tmp_path)
    assert any(hit.rule == "location" and hit.path == "NOTES.md" for hit in hits)


def test_markdown_under_log_directory_is_still_scanned(tmp_path: Path) -> None:
    target = tmp_path / "components" / "demo" / "log" / "README.md"
    target.parent.mkdir(parents=True)
    target.write_text("# stray\n", encoding="utf-8")
    hits = scan_repo(tmp_path)
    assert any(hit.path == "components/demo/log/README.md" for hit in hits)


def test_broken_relative_repo_link_is_rejected(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("See [missing](docs/missing.md).\n", encoding="utf-8")
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert any(hit.rule == "link" for hit in hits)


def test_repo_root_escape_link_is_rejected(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("out\n", encoding="utf-8")
    readme = repo / "README.md"
    readme.write_text("See [escape](../../outside.md).\n", encoding="utf-8")
    hits = scan_file(readme, relative="README.md", repo_root=repo)
    assert any(hit.rule == "link" and "逃出仓库根" in hit.detail for hit in hits)


def test_line_count_cap_exceeded_is_rejected(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("\n".join(f"line {index}" for index in range(151)) + "\n", encoding="utf-8")
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert any(hit.rule == "line-cap" for hit in hits)


def test_protocol_line_count_cap_exceeded_is_rejected(tmp_path: Path) -> None:
    protocol = tmp_path / "docs" / "protocols" / "too-long.md"
    protocol.parent.mkdir(parents=True)
    protocol.write_text("\n".join(f"line {index}" for index in range(201)) + "\n", encoding="utf-8")
    hits = scan_file(protocol, relative="docs/protocols/too-long.md", repo_root=tmp_path)
    assert any(hit.rule == "line-cap" for hit in hits)


def test_links_inside_fenced_code_and_inline_code_are_ignored(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(
        "Visible text.\n"
        "```md\n"
        "[broken](docs/missing.md)\n"
        "```\n"
        "Inline `[also](docs/missing.md)` stays ignored.\n",
        encoding="utf-8",
    )
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert hits == ()


def test_external_urls_and_mailto_are_ignored(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(
        "[web](https://example.com/docs)\n"
        "[plain](http://example.com)\n"
        "[mail](mailto:dev@example.com)\n"
        "[anchor](#section)\n",
        encoding="utf-8",
    )
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert hits == ()


def test_valid_relative_link_with_anchor_is_allowed(tmp_path: Path) -> None:
    docs = tmp_path / "docs" / "protocols"
    docs.mkdir(parents=True)
    target = docs / "testing.md"
    target.write_text("# Testing\n", encoding="utf-8")
    readme = tmp_path / "README.md"
    readme.write_text("See [testing](docs/protocols/testing.md#testing).\n", encoding="utf-8")
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert hits == ()


def test_valid_relative_directory_link_is_allowed(tmp_path: Path) -> None:
    docs = tmp_path / "docs" / "protocols"
    docs.mkdir(parents=True)
    (docs / "testing.md").write_text("# Testing\n", encoding="utf-8")
    readme = tmp_path / "README.md"
    readme.write_text("See [protocols](docs/protocols/).\n", encoding="utf-8")
    hits = scan_file(readme, relative="README.md", repo_root=tmp_path)
    assert hits == ()


def test_cli_fails_on_stray_markdown(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    target = tmp_path / "tools" / "note.md"
    target.parent.mkdir()
    target.write_text("# stray\n", encoding="utf-8")
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "tools/note.md:1:" in captured.out


def test_cli_passes_on_allowed_tree(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    (tmp_path / "README.md").write_text("# MyBot\n", encoding="utf-8")
    protocols = tmp_path / "docs" / "protocols"
    protocols.mkdir(parents=True)
    (protocols / "testing.md").write_text("# Testing\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "See [testing](docs/protocols/testing.md).\n",
        encoding="utf-8",
    )
    code = main(["--root", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 0
    assert "通过" in captured.out
