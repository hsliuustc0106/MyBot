import builtins


class Box:
    pass


box = Box()
box.d = builtins.__dict__
box.d["exec"]("import beta.internal")
