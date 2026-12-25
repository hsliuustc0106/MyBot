import importlib


def leak():
    il = importlib
    return il


x = leak()
