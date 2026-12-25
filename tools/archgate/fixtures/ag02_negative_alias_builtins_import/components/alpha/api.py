from builtins import __import__ as bi


def load() -> object:
    return bi("beta.internal")
