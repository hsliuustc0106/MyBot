import importlib


def load() -> object:
    return importlib.import_module("beta.internal")
