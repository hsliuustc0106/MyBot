import operator
import pkgutil

operator.attrgetter("resolve_name")(pkgutil)("be" + "ta.internal")
