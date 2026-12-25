import beta

def read() -> int:
    beta = type("X", (), {"internal": 1})()
    return beta.internal

class Holder:
    beta = type("X", (), {"internal": 2})()
    value = beta.internal
