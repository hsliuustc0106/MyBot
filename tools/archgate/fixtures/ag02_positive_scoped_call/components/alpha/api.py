from types import SimpleNamespace

from components import beta


def remember(x):
    return x


def use_local(x):
    return x.internal


a = remember(beta)
b = use_local(SimpleNamespace(internal=42))
