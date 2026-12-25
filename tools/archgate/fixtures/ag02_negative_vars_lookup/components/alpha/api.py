import importlib


def load() -> object:
    return vars(importlib)["import_module"]("beta.internal")
