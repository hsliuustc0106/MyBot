"""archgate rule implementations."""

from tools.archgate.rules.ag01_manifest import check_ag01
from tools.archgate.rules.ag02_public_interfaces import check_ag02
from tools.archgate.rules.ag03_dependencies import check_ag03
from tools.archgate.rules.ag04_sole_writer import check_ag04
from tools.archgate.rules.ag05_test_roots import check_ag05
from tools.archgate.rules.ag06_repo_hygiene import check_ag06
from tools.archgate.rules.ag07_secret_scan import check_ag07
from tools.archgate.rules.ag08_contracts import check_ag08
from tools.archgate.rules.ag09_downgrade import check_ag09

RULES = (
    check_ag01,
    check_ag02,
    check_ag03,
    check_ag04,
    check_ag05,
    check_ag06,
    check_ag07,
    check_ag08,
)

WARNING_RULES = (check_ag09,)

__all__ = ["RULES", "WARNING_RULES"]
