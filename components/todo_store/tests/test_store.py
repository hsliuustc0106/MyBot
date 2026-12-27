"""Todo store persistence, filters, and restart."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from todo_store.api import MAX_TITLE_LENGTH, TodoNotFound, TodoStore, TodoStoreError


def test_add_update_done_and_list_filters(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    try:
        past = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        overdue = store.add("overdue-item", due_at=past, priority="high")
        later = store.add("later-item", notes="n", due_at=future, priority="low")
        plain = store.add("plain-item")
        listed = store.list_todos(status="open")
        assert {item.id for item in listed} == {overdue.id, later.id, plain.id}
        due_items = store.list_todos(due=True)
        assert {item.id for item in due_items} == {overdue.id, later.id}
        overdue_items = store.list_todos(overdue=True)
        assert [item.id for item in overdue_items] == [overdue.id]
        updated = store.update(later.id, title="later-renamed", notes="changed")
        assert updated.title == "later-renamed"
        assert updated.notes == "changed"
        done = store.mark_done(plain.id)
        assert done.status == "done"
        assert store.list_todos(status="done")[0].id == plain.id
        due_open = store.list_due()
        assert {item.id for item in due_open} == {overdue.id, later.id}
        assert [item.id for item in store.list_due(overdue_only=True)] == [overdue.id]
    finally:
        store.close()


def test_restart_keeps_todos(tmp_path: Path) -> None:
    path = tmp_path / "todos.sqlite"
    first = TodoStore(path)
    created = first.add("persist-me", notes="keep", priority="high")
    first.close()
    second = TodoStore(path)
    try:
        loaded = second.get(created.id)
        assert loaded is not None
        assert loaded.title == "persist-me"
        assert loaded.notes == "keep"
        assert loaded.priority == "high"
        assert loaded.status == "open"
        assert loaded.created_at == created.created_at
    finally:
        second.close()


def test_delete_removes_rows_and_missing_id_fails(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    try:
        first = store.add("one")
        second = store.add("two")
        deleted = store.delete((first.id, second.id))
        assert deleted == (first.id, second.id)
        assert store.list_todos() == ()
        try:
            store.delete((first.id,))
        except TodoNotFound as exc:
            assert exc.todo_id == first.id
        else:
            raise AssertionError("expected missing todo")
        try:
            store.add("   ")
        except TodoStoreError:
            return
        raise AssertionError("expected empty title rejection")
    finally:
        store.close()


def test_batch_delete_missing_id_rolls_back(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    try:
        one = store.add("one")
        two = store.add("two")
        try:
            store.delete((one.id, "missing-id", two.id))
        except TodoNotFound as exc:
            assert exc.todo_id == "missing-id"
        else:
            raise AssertionError("expected missing todo")
        assert store.get(one.id) is not None
        assert store.get(two.id) is not None
        assert {item.id for item in store.list_todos()} == {one.id, two.id}
    finally:
        store.close()


def test_title_and_notes_reject_over_limit(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    try:
        try:
            store.add("x" * (1024 * 1024))
        except TodoStoreError as exc:
            assert "title exceeds" in exc.message
            assert str(MAX_TITLE_LENGTH) in exc.message
        else:
            raise AssertionError("expected 1MB title rejection")
        created = store.add("ok")
        try:
            store.update(created.id, notes="n" * (1024 * 1024))
        except TodoStoreError as exc:
            assert "notes exceeds" in exc.message
        else:
            raise AssertionError("expected 1MB notes rejection")
        loaded = store.get(created.id)
        assert loaded is not None
        assert loaded.notes == ""
    finally:
        store.close()


def test_concurrent_updates_keep_both_fields(tmp_path: Path) -> None:
    store = TodoStore(tmp_path / "todos.sqlite")
    try:
        item = store.add("orig", notes="orig-notes")
        errors: list[BaseException] = []

        def _write_title() -> None:
            try:
                store.update(item.id, title="title-from-a")
            except BaseException as exc:
                errors.append(exc)

        def _write_notes() -> None:
            try:
                store.update(item.id, notes="notes-from-b")
            except BaseException as exc:
                errors.append(exc)

        workers = [
            threading.Thread(target=_write_title),
            threading.Thread(target=_write_notes),
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)
        assert errors == []
        loaded = store.get(item.id)
        assert loaded is not None
        assert loaded.title == "title-from-a"
        assert loaded.notes == "notes-from-b"
    finally:
        store.close()
