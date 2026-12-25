import importlib


def load() -> object:
    loaded = (load := importlib.import_module)("beta.api")
    return loaded, load
