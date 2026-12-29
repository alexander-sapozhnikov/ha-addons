#!/usr/bin/env python3
"""Start the Tiny Vanya Wyoming server with the add-on options."""

import json
import os
import sys

OPTIONS_PATH = "/data/options.json"


def main() -> None:
    options: dict = {}
    try:
        with open(OPTIONS_PATH, encoding="utf-8") as fh:
            options = json.load(fh)
    except FileNotFoundError:
        pass

    voice = str(options.get("voice") or os.environ.get("VOICE") or "M1").upper()
    if voice not in ("M1", "F1"):
        voice = "M1"
    threads = int(options.get("threads") or 4)

    os.execv(
        sys.executable,
        [
            sys.executable,
            "/app/server.py",
            "--host",
            "0.0.0.0",
            "--port",
            "10303",
            "--voice",
            voice,
            "--threads",
            str(threads),
            "--model-dir",
            "/data/models/tiny-vanya",
        ],
    )


if __name__ == "__main__":
    main()
