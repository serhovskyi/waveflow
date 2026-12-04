#!/usr/bin/env python3
"""Usage: run_checked.py <module> [args...]

Runs <module>.main(args) and exits with 10 plus the verdict it returns: 0, 1 or 2. Everything
else exits 12, a crash on import included, except a help request: `-h` or `--help` that
exits 0 is answered with 10. The wrapper turns 10 and 11 into 0 and 1 and every other code
into 2: Python itself exits 1 when it cannot start, and never 10 or 11.
"""

import importlib
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

VERDICTS = (0, 1, 2)
NO_VERDICT = 2
HELP_FLAGS = ("-h", "--help")


def verdict(argv: list[str]) -> int:
    try:
        result = importlib.import_module(argv[0]).main(argv[1:])
    except SystemExit as stop:
        help_given = stop.code in (0, None) and any(arg in HELP_FLAGS for arg in argv[1:])
        return 0 if help_given else NO_VERDICT
    except BaseException:
        traceback.print_exc()
        return NO_VERDICT
    return result if type(result) is int and result in VERDICTS else NO_VERDICT


if __name__ == "__main__":
    sys.exit(10 + verdict(sys.argv[1:]))
