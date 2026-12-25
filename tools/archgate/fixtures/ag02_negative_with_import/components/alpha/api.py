import contextlib

with contextlib.nullcontext(__import__("beta")) as b:
    VALUE = b.internal
