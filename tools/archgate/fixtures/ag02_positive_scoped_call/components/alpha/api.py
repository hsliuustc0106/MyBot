from types import SimpleNamespace

import beta


def use_local(x):
    return x.internal


VALUE = beta.api
b = use_local(SimpleNamespace(internal=42))
