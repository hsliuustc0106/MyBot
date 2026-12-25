import importlib.util

VALUE = importlib.util.spec_from_loader("json", loader=None)
