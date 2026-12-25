class Cfg:
    modules = 1


cfg = Cfg()


class Holder:
    def __init__(self) -> None:
        self.modules = cfg.modules
