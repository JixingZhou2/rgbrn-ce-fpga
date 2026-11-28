"""Run the artificial CPU plumbing smoke test from this part's directory.

All arguments are forwarded unchanged to training.smoke_test. Run ``--help``
for the accepted options.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from training.smoke_test import main


if __name__ == "__main__":
    raise SystemExit(main())
