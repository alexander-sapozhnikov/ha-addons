import json
import os
import sys

# HAOS writes add-on options to /data/options.json.
# Keys are exported as environment variables before the server starts.
try:
    with open("/data/options.json", encoding="utf-8") as fh:
        options = json.load(fh)
    for key, value in options.items():
        if value is not None and value != "":
            os.environ[key] = str(value)
except FileNotFoundError:
    pass

os.execv(sys.executable, [sys.executable, "/app/server.py"])
