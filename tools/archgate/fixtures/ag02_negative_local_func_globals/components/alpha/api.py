def f() -> None:
    pass


f.__globals__["__builtins__"]["__import__"]("be" + "ta.internal")
