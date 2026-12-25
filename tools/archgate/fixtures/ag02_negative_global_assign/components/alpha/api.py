import beta

b = None


def f():
    global b
    b = beta


f()
VALUE = b.internal
