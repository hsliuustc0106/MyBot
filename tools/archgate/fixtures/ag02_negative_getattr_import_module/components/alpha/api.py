import importlib


def load() -> object:
    attr = "import_module"
    return getattr(importlib, attr)("beta.internal")
