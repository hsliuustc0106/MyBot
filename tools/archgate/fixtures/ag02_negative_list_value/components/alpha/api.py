fs = [__import__]


def load() -> object:
    return fs[0]("beta.internal")
