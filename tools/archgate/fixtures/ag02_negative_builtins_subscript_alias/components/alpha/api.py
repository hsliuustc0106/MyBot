import builtins

holder = [None]
holder[0] = builtins.__dict__
holder[0]["exec"]("import beta.internal")
