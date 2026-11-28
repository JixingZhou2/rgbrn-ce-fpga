"""Run the MATLAB TGn-B channel-bank generator from this part's directory.

All arguments are forwarded unchanged to data_generation.generate_channel_bank.
Run ``--help`` for the accepted options.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from data_generation.generate_channel_bank import main


if __name__ == "__main__":
    raise SystemExit(main())
