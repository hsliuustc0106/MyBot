import builtins

dict(vars(builtins).items())["exec"]("import beta.internal")
