import importlib

a, im = 1, importlib.import_module


def load() -> object:
    return im("beta.internal")
