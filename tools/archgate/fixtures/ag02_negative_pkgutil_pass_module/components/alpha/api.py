import pkgutil


def call(mod, n):
    return mod.resolve_name(n)


call(pkgutil, "be" + "ta.internal")
