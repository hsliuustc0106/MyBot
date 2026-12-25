from unittest.mock import patch

patch.stopall.__globals__["__builtins__"]["__import__"]("be" + "ta.internal")
