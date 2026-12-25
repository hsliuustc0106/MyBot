from store.api import ping


def call() -> str:
    return ping()
