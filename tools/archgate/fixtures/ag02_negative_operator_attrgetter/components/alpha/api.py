import importlib
import operator

VALUE = operator.attrgetter("import_module")(importlib)("beta.internal")
