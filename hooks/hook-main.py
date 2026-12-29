import sys

EXCLUDE = {"tkinter", "turtle", "turtledemo", "idlelib", "test", "unittest", "pydoc_data", "ensurepip"}

hiddenimports = ["main", "backends", "plugins", "installer", "profiles", "updater"]
for mod_name in sorted(sys.stdlib_module_names):
    if mod_name.startswith("_") or mod_name in EXCLUDE:
        continue
    hiddenimports.append(mod_name)
