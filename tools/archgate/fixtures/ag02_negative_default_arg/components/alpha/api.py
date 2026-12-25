import importlib


def load(loader=importlib.import_module) -> object:
    return loader("beta.internal")
