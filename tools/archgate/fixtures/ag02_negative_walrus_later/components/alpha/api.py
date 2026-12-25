import importlib

if im := importlib.import_module:
    VALUE = im("beta.internal")
