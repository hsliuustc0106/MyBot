from unittest.mock import patch

p = patch.multiple
p("be" + "ta.internal", X=1).start()
