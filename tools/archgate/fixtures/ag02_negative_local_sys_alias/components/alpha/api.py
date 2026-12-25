import sys


def leak():
    s = sys
    return s


x = leak()
