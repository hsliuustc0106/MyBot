"""Notes library path safety, exclusive create, undo, and approval snapshots."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from host_api.api import HostApi, NoteUndoConflict, NoteUndoNotFound
from host_api.paths import PathDenied


def _api(tmp_path: Path) -> HostApi:
    return HostApi(tmp_path)


def test_notes_reject_escape_symlink_and_system_files(tmp_path: Path) -> None:
    api = _api(tmp_path)
    (tmp_path / "control.sqlite").write_text("db", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("secret", encoding="utf-8")
    notes = tmp_path / "notes"
    notes.mkdir(exist_ok=True)
    os.symlink(outside, notes / "link.md")
    for path in ("../control.sqlite", "/etc/passwd", "link.md", "..\\control.sqlite"):
        with pytest.raises(ValueError):
            api.execute("notes_read", {"path": path}, test_tools=False)
        with pytest.raises(ValueError):
            api.execute(
                "notes_create",
                {"path": path, "content": "x"},
                test_tools=False,
                session_id="sess-1",
            )


def test_notes_create_exclusive_and_undo(tmp_path: Path) -> None:
    api = _api(tmp_path)
    created = api.execute(
        "notes_create",
        {"path": "today.md", "content": "hello note"},
        test_tools=False,
        session_id="sess-1",
    )
    write = api.take_note_write()
    assert write is not None
    assert write.path == "notes/today.md"
    assert (tmp_path / "notes" / "today.md").read_text(encoding="utf-8") == "hello note"
    with pytest.raises(ValueError):
        api.execute(
            "notes_create",
            {"path": "today.md", "content": "again"},
            test_tools=False,
            session_id="sess-1",
        )
    undone = api.undo_note("sess-1", write.write_id, "op-undo-1")
    assert undone["status"] == "undone"
    replay = api.undo_note("sess-1", write.write_id, "op-undo-1")
    assert replay == undone
    assert not (tmp_path / "notes" / "today.md").exists()
    assert "hello note" in created


def test_notes_undo_conflict_after_external_edit(tmp_path: Path) -> None:
    api = _api(tmp_path)
    api.execute(
        "notes_create",
        {"path": "today.md", "content": "hello note"},
        test_tools=False,
        session_id="sess-1",
    )
    write = api.take_note_write()
    assert write is not None
    (tmp_path / "notes" / "today.md").write_text("changed outside", encoding="utf-8")
    with pytest.raises(NoteUndoConflict):
        api.undo_note("sess-1", write.write_id, "op-undo-2")
    assert (tmp_path / "notes" / "today.md").read_text(encoding="utf-8") == "changed outside"


def test_notes_undo_unknown_write(tmp_path: Path) -> None:
    api = _api(tmp_path)
    with pytest.raises(NoteUndoNotFound):
        api.undo_note("sess-1", "missing", "op-missing")


def test_notes_update_and_delete_snapshot_previous_content(tmp_path: Path) -> None:
    api = _api(tmp_path)
    api.execute(
        "notes_create",
        {"path": "today.md", "content": "original"},
        test_tools=False,
        session_id="sess-1",
    )
    api.take_note_write()
    api.execute(
        "notes_update",
        {"path": "today.md", "content": "changed"},
        test_tools=False,
    )
    snapshots = list((tmp_path / "note-snapshots").glob("*.md"))
    assert snapshots
    assert snapshots[0].read_text(encoding="utf-8") == "original"
    api.execute("notes_delete", {"path": "today.md"}, test_tools=False)
    assert not (tmp_path / "notes" / "today.md").exists()
    remaining = [
        path.read_text(encoding="utf-8") for path in (tmp_path / "note-snapshots").glob("*.md")
    ]
    assert "changed" in remaining


def test_notes_search_and_profile_budget(tmp_path: Path) -> None:
    api = _api(tmp_path)
    api.execute(
        "notes_create",
        {"path": "profile.md", "content": "a" * 900},
        test_tools=False,
        session_id="sess-1",
    )
    listed = api.execute("notes_list", {}, test_tools=False)
    assert "profile.md" in listed
    hits = api.execute("notes_search", {"query": "aaa"}, test_tools=False)
    assert "profile.md" in hits
    excerpt = api.profile_excerpt()
    assert excerpt.endswith("[truncated]")
    assert len(excerpt) <= 800


def test_path_denied_is_value_error() -> None:
    assert issubclass(PathDenied, ValueError)
