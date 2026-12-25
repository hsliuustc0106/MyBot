import importlib
import operator

VALUE = operator.methodcaller("import_module", "beta.internal")(importlib)
