from importlib import import_module as im


def load() -> object:
    return im("beta.internal")
