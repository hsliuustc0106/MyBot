imp = __import__


def load() -> object:
    return imp("beta.internal")
