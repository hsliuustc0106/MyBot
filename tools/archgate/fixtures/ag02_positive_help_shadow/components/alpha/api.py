def shadowed(help: int) -> int:
    copied = help
    return copied


def local_shadow() -> int:
    help = 1
    return help


VALUE = shadowed(1) + local_shadow()
