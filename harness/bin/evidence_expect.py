#!/usr/bin/env python3
"""Usage: evidence_expect.py <raw-log> <offset> <python-regex> [--fixed]

With --fixed the text is matched as written, and the verdict names it escaped, as a regex.
"""

import re
import sys
from pathlib import Path

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
SPECIAL = re.compile(r"([\\.^$*+?{}\[\]()|])")
ASSERTION_LEAD = re.compile(r"^(E\s+)(?:AssertionError: )?(assert )")


def literal(text: str) -> str:
    return SPECIAL.sub(r"\\\1", text)


def forms(line: str) -> tuple[str, ...]:
    """pytest writes a failed bare assert both with and without the exception's name."""
    lead = ASSERTION_LEAD.match(line)
    if lead is None:
        return (line,)
    gutter, word, rest = lead[1], lead[2], line[lead.end() :]
    return (line, f"{gutter}{word}{rest}", f"{gutter}AssertionError: {word}{rest}")


def verdict(raw: Path, offset: int, expected: str) -> str:
    try:
        pattern = re.compile(expected)
    except re.error as error:
        return f"EXPECT=error {expected} :: {error}"
    with raw.open("rb") as log:
        log.seek(offset)
        output = log.read().decode("utf-8", errors="replace")
    for line in ANSI_ESCAPE.sub("", output).splitlines():
        if any(pattern.search(form) for form in forms(line)):
            return f"EXPECT=hit {expected} :: {line.rstrip()}"
    return f"EXPECT=miss {expected}"


if __name__ == "__main__":
    text = literal(sys.argv[3]) if sys.argv[4:] == ["--fixed"] else sys.argv[3]
    print(verdict(Path(sys.argv[1]), int(sys.argv[2]), text))
