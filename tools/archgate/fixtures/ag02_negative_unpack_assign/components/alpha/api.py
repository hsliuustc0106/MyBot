imp, other = __import__, 1


def load() -> object:
    return imp("beta.internal")
