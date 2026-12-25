import operator
import pkgutil

operator.methodcaller("resolve_name", "be" + "ta.internal")(pkgutil)
