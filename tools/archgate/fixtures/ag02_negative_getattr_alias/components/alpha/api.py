import importlib

g = getattr
VALUE = g(importlib, "import_module")("beta.internal")
