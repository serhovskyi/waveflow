#!/usr/bin/env python3
"""Usage: evidence_stamp.py

The current UTC time with milliseconds. `date +%N` is GNU-only.
"""

from datetime import UTC, datetime

print(datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"))
