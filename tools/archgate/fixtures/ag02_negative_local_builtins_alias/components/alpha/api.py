import builtins


def leak():
    b = builtins
    return b


x = leak()
