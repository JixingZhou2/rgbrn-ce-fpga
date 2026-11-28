"""Run the receiver-domain TGn-B dataset generator from this part's directory.

The generator imports ``paper_experiments`` from the sibling training part
(``2_training/``), so that directory is added to ``sys.path`` before the module
is imported. All arguments are forwarded unchanged to
data_generation.generate_dataset. Run ``--help`` for the accepted options.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for extra in (HERE, REPO / "2_training"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from data_generation.generate_dataset import main


if __name__ == "__main__":
    raise SystemExit(main())
