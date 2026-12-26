"""CHAT-C1 headless protocol client."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_COMPONENTS = _ROOT / "components"
for _entry in (str(_ROOT), str(_COMPONENTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
