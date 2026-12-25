import importlib


def load() -> object:
    return getattr(importlib, "import_module")("beta.internal")
