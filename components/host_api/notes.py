"""Personal notes library with exclusive create, receipts, and sha256 undo."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from host_api.paths import (
    MAX_FILE_BYTES,
    NOTE_SUFFIXES,
    PROFILE_BUDGET_CHARS,
    PathDenied,
    cap_text,
    ensure_dir,
    list_controlled,
    read_text_file,
    resolve_controlled,
)

RECEIPTS_NAME = "note-writes.json"
SNAPSHOT_DIR = "note-snapshots"


class NoteUndoConflict(Exception):
    pass


class NoteUndoNotFound(Exception):
    pass


@dataclass(frozen=True)
class NoteWrite:
    session_id: str
    write_id: str
    path: str
    summary: str
    sha256: str


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class NotesLibrary:
    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._notes_root = data_dir / "notes"
        self._receipts_path = data_dir / RECEIPTS_NAME
        self._snapshot_root = data_dir / SNAPSHOT_DIR
        self._lock = threading.Lock()
        ensure_dir(self._notes_root)
        ensure_dir(self._snapshot_root)

    def list_notes(self) -> str:
        names = list_controlled(self._notes_root, suffixes=NOTE_SUFFIXES)
        return cap_text(json.dumps({"notes": list(names)}, ensure_ascii=False))

    def search(self, query: str) -> str:
        needle = query.strip().lower()
        if needle == "":
            raise PathDenied("empty query")
        hits: list[dict[str, str]] = []
        for relative in list_controlled(self._notes_root, suffixes=NOTE_SUFFIXES):
            path = resolve_controlled(
                self._notes_root, relative, suffixes=NOTE_SUFFIXES, must_exist=True
            )
            text = read_text_file(path)
            if needle in relative.lower() or needle in text.lower():
                snippet = text.strip().replace("\n", " ")[:160]
                hits.append({"path": relative, "snippet": snippet})
            if len(hits) >= 20:
                break
        return cap_text(json.dumps({"hits": hits}, ensure_ascii=False))

    def read(self, relative: str) -> str:
        path = resolve_controlled(
            self._notes_root, relative, suffixes=NOTE_SUFFIXES, must_exist=True
        )
        return cap_text(read_text_file(path))

    def create(self, relative: str, content: str, *, session_id: str) -> NoteWrite:
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise PathDenied("too large")
        path = resolve_controlled(
            self._notes_root, relative, suffixes=NOTE_SUFFIXES, must_exist=False
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(path, flags, 0o600)
        except FileExistsError as exc:
            raise PathDenied("already exists") from exc
        try:
            os.write(fd, encoded)
            os.fsync(fd)
        finally:
            os.close(fd)
        digest = content_sha256(content)
        write = NoteWrite(
            session_id=session_id,
            write_id=uuid.uuid4().hex,
            path=f"notes/{relative.replace('\\', '/')}",
            summary=cap_text(content.strip().replace("\n", " "), 200),
            sha256=digest,
        )
        with self._lock:
            state = self._load_state()
            writes = _as_dict(state.get("writes"))
            writes[write.write_id] = {
                "session_id": write.session_id,
                "path": write.path,
                "summary": write.summary,
                "sha256": write.sha256,
                "status": "written",
            }
            state["writes"] = writes
            self._save_state(state)
        return write

    def update(self, relative: str, content: str) -> str:
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise PathDenied("too large")
        path = resolve_controlled(
            self._notes_root, relative, suffixes=NOTE_SUFFIXES, must_exist=True
        )
        previous = read_text_file(path)
        self._snapshot(relative, previous)
        path.write_text(content, encoding="utf-8")
        return cap_text(
            json.dumps(
                {"path": relative, "sha256": content_sha256(content), "updated": True},
                ensure_ascii=False,
            )
        )

    def delete(self, relative: str) -> str:
        path = resolve_controlled(
            self._notes_root, relative, suffixes=NOTE_SUFFIXES, must_exist=True
        )
        previous = read_text_file(path)
        self._snapshot(relative, previous)
        path.unlink()
        return cap_text(json.dumps({"path": relative, "deleted": True}, ensure_ascii=False))

    def undo(self, session_id: str, write_id: str, operation_id: str) -> dict[str, object]:
        payload = json.dumps(
            {"session_id": session_id, "write_id": write_id},
            sort_keys=True,
        )
        with self._lock:
            state = self._load_state()
            undos = _as_dict(state.get("undos"))
            existing = undos.get(operation_id)
            if isinstance(existing, dict):
                stored = _as_dict(cast(object, existing))
                stored_payload = stored.get("payload")
                if stored_payload != payload:
                    raise NoteUndoConflict("operation payload mismatch")
                stored_error = stored.get("error")
                if stored_error == "CONFLICT":
                    raise NoteUndoConflict("note changed")
                if stored_error == "NOT_FOUND":
                    raise NoteUndoNotFound("unknown write")
                stored_result = stored.get("result")
                if isinstance(stored_result, dict):
                    return _as_dict(cast(object, stored_result))
            writes = _as_dict(state.get("writes"))
            raw_record = writes.get(write_id)
            record = _as_dict(cast(object, raw_record))
            if not record or record.get("session_id") != session_id:
                undos[operation_id] = {"payload": payload, "error": "NOT_FOUND"}
                state["undos"] = undos
                self._save_state(state)
                raise NoteUndoNotFound("unknown write")
            if record.get("status") == "undone":
                undone: dict[str, object] = {
                    "session_id": session_id,
                    "write_id": write_id,
                    "status": "undone",
                }
                undos[operation_id] = {"payload": payload, "result": undone}
                state["undos"] = undos
                self._save_state(state)
                return undone
            relative = record.get("path")
            expected = record.get("sha256")
            if not isinstance(relative, str) or not isinstance(expected, str):
                raise NoteUndoNotFound("unknown write")
            note_relative = relative[6:] if relative.startswith("notes/") else relative
            try:
                path = resolve_controlled(
                    self._notes_root,
                    note_relative,
                    suffixes=NOTE_SUFFIXES,
                    must_exist=True,
                )
                current = content_sha256(read_text_file(path))
            except PathDenied as exc:
                undos[operation_id] = {"payload": payload, "error": "CONFLICT"}
                state["undos"] = undos
                self._save_state(state)
                raise NoteUndoConflict("note changed") from exc
            if current != expected:
                undos[operation_id] = {"payload": payload, "error": "CONFLICT"}
                state["undos"] = undos
                self._save_state(state)
                raise NoteUndoConflict("note changed")
            path.unlink()
            record["status"] = "undone"
            writes[write_id] = record
            done: dict[str, object] = {
                "session_id": session_id,
                "write_id": write_id,
                "status": "undone",
            }
            undos[operation_id] = {"payload": payload, "result": done}
            state["writes"] = writes
            state["undos"] = undos
            self._save_state(state)
            return done

    def profile_excerpt(self) -> str:
        try:
            path = resolve_controlled(
                self._notes_root, "profile.md", suffixes=NOTE_SUFFIXES, must_exist=True
            )
        except PathDenied:
            return ""
        return cap_text(read_text_file(path), PROFILE_BUDGET_CHARS)

    def _snapshot(self, relative: str, content: str) -> None:
        ensure_dir(self._snapshot_root)
        name = f"{uuid.uuid4().hex}.md"
        target = self._snapshot_root / name
        target.write_text(content, encoding="utf-8")
        meta = self._snapshot_root / f"{name}.path"
        meta.write_text(relative, encoding="utf-8")

    def _load_state(self) -> dict[str, object]:
        if not self._receipts_path.is_file():
            return {"writes": {}, "undos": {}}
        loaded = json.loads(self._receipts_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            return {"writes": {}, "undos": {}}
        return cast(dict[str, object], loaded)

    def _save_state(self, state: dict[str, object]) -> None:
        tmp = self._receipts_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        tmp.replace(self._receipts_path)


def _as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    typed = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in typed.items():
        if isinstance(key, str):
            result[key] = item
    return result
