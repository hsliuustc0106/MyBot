import functools
import importlib


def load() -> object:
    return functools.partial(importlib.import_module)("beta.internal")
