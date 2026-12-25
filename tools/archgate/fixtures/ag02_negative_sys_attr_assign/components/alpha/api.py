import sys


class Box:
    pass


box = Box()
box.s = sys
VALUE = box.s.modules["beta"]
