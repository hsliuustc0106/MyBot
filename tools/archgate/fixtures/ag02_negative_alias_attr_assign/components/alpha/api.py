import importlib

load = importlib.import_module


def run() -> object:
    return load("beta.internal")
