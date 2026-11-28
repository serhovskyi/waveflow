#!/usr/bin/env python3
"""Usage: evidence_expect.py <raw-log> <offset> <python-regex>"""

import re
import sys
from pathlib import Path

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def verdict(raw: Path, offset: int, expected: str) -> str:
    try:
        pattern = re.compile(expected)
    except re.error as error:
        return f"EXPECT=error {expected} :: {error}"
    with raw.open("rb") as log:
        log.seek(offset)
        output = log.read().decode("utf-8", errors="replace")
    for line in ANSI_ESCAPE.sub("", output).splitlines():
        if pattern.search(line):
            return f"EXPECT=hit {expected} :: {line.rstrip()}"
    return f"EXPECT=miss {expected}"


if __name__ == "__main__":
    print(verdict(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]))
