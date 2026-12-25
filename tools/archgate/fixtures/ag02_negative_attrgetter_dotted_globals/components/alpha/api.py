import operator


class Holder:
    pass


holder = Holder()
operator.attrgetter("a.__globals__")(holder)
