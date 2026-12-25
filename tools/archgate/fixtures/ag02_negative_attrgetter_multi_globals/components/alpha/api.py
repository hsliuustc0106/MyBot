import operator


class Holder:
    pass


holder = Holder()
operator.attrgetter("x", "a.__globals__")(holder)
