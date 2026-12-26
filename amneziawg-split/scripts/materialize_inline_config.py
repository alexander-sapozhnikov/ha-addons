#!/usr/bin/env python3
"""Write the inline VPN configuration to a private temporary file.

The Home Assistant app configuration form exposes ``str`` options as a
single-line text field.  The Supervisor and the options API still store real
multiline strings, so both forms are supported here:

- actual newlines (options API / YAML / multiline-capable editors);
- a single line containing literal ``\\n`` escape sequences, for pasting into
  the standard app configuration form.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "usage: materialize_inline_config.py <options.json> <output-file>",
            file=sys.stderr,
        )
        return 1

    options_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    try:
        options = json.loads(options_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        print(f"cannot read app options: {err.__class__.__name__}", file=sys.stderr)
        return 1

    value = options.get("vpn_config_inline", "")
    if not isinstance(value, str):
        print("vpn_config_inline must be a string", file=sys.stderr)
        return 1
    if not value.strip():
        print("vpn_config_inline is empty", file=sys.stderr)
        return 1

    # A real multiline value is already in its final form.  A single-line
    # value with literal escape sequences is converted so it can be pasted
    # into the ordinary single-line Home Assistant field.
    if "\n" not in value and "\\n" in value:
        value = value.replace("\\r\\n", "\n").replace("\\n", "\n")
    if not value.endswith("\n"):
        value += "\n"

    try:
        write_private(output_path, value)
    except OSError as err:
        print(
            f"cannot write inline VPN config: {err.__class__.__name__}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
