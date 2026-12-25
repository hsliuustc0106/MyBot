import sys


def leak():
    m = sys.modules
    return m


x = leak()["beta"].internal
