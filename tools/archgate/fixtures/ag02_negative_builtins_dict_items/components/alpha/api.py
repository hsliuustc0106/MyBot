import builtins

dict(builtins.__dict__.items())["exec"]("import beta.internal")
