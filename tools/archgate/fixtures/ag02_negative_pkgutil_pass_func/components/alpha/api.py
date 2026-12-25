import pkgutil


def call(fn, n):
    return fn(n)


call(pkgutil.resolve_name, "json")
