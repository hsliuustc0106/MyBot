import importlib


def load() -> object:
    return (load := importlib.import_module)("beta.internal")
