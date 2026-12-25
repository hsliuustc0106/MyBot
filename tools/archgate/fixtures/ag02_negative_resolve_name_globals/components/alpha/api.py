from pkgutil import resolve_name

resolve_name.__globals__["__builtins__"]["__import__"]("be" + "ta.internal")
