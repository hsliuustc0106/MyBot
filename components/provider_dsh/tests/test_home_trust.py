from __future__ import annotations

from pathlib import Path

import pytest

from harness.api import HarnessInvalid
from provider_dsh.home import prepare_dsh_home


def test_symlink_dsh_home_is_rejected(tmp_path: Path) -> None:
    real = tmp_path / "real-home"
    real.mkdir()
    linked = tmp_path / "dsh-home"
    linked.symlink_to(real)
    with pytest.raises(HarnessInvalid):
        prepare_dsh_home(linked)
