import beta


def outer():
    x = beta

    def inner():
        return x.internal

    return inner()


VALUE = outer()
