import beta


def passthrough(x):
    return x


m = passthrough(beta)
VALUE = m.internal
