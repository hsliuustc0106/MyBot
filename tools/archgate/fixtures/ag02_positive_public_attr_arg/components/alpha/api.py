import beta


class Foo:
    pass


def check(x: object) -> bool:
    return isinstance(x, beta.api.Foo)
