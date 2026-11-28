"""Run the RG-BRN fine-tuning entry point from this part's directory.

All arguments are forwarded unchanged to paper_experiments.receiver_training
(the same algorithm that ``training.train`` exposes). Run ``--help`` for the
accepted options.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from paper_experiments.receiver_training import main


if __name__ == "__main__":
    summary = main()
    raise SystemExit(75 if summary.get("status") == "paused" else 0)
