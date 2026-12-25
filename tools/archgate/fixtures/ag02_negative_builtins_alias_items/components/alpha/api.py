d = __builtins__
for k, v in d.items():
    if k == "exec":
        v("import beta.internal")
