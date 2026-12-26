"""archgate: enforce component boundaries, secret scanning, and repository hygiene."""

from tools.archgate.engine import CheckResult, Violation, check_repo

__all__ = ["CheckResult", "Violation", "check_repo"]
