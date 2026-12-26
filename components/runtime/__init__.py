"""Runtime assembly package."""

from __future__ import annotations

import sys
from pathlib import Path

_COMPONENTS = Path(__file__).resolve().parent.parent
_ROOT = _COMPONENTS.parent
for _entry in (str(_ROOT), str(_COMPONENTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
