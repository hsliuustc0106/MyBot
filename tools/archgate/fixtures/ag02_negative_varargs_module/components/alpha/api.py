import beta


def f(*args):
    return args[0].internal


VALUE = f(beta)
