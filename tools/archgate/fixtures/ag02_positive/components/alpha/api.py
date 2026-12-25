import importlib

from beta.api import ping


def call() -> str:
    importlib.import_module("json")
    return ping()
