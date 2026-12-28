"""Insert todo rows into a runtime data_dir for Playwright."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from todo_store.api import TodoStore, store_path_for


def main(argv: list[str]) -> None:
    if len(argv) != 3:
        raise SystemExit("usage: seed_todos.py DATA_DIR JSON")
    data_dir = Path(argv[1])
    loaded = json.loads(argv[2])
    if not isinstance(loaded, list):
        raise SystemExit("todos must be a JSON array")
    store = TodoStore(store_path_for(data_dir))
    created: list[dict[str, object]] = []
    try:
        for raw in cast(list[object], loaded):
            if not isinstance(raw, dict):
                raise SystemExit("todo items must be objects")
            item = cast(dict[str, object], raw)
            title = item.get("title")
            if not isinstance(title, str) or title == "":
                raise SystemExit("todo title required")
            due_at = item.get("due_at")
            if due_at == "overdue":
                due_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
            elif due_at is not None and not isinstance(due_at, str):
                raise SystemExit("due_at must be a string")
            row = store.add(title, due_at=due_at if isinstance(due_at, str) else None)
            created.append(row.as_dict())
    finally:
        store.close()
    print(json.dumps(created, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)
