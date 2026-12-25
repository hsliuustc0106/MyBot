import importlib


def load() -> object:
    loaded = (load := importlib.import_module)("beta.internal")
    return loaded, load
