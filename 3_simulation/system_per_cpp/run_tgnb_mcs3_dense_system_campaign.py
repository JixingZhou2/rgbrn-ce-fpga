#!/usr/bin/env python3
"""Launcher: runs scripts/run_tgnb_mcs3_dense_system_campaign.py unchanged.

The campaign recipes hash-freeze scripts/ and paper_experiments/ relative to this directory, so the
implementation lives in scripts/; this file only keeps the documented command short:

    python -B 3_simulation/system_per_cpp/run_tgnb_mcs3_dense_system_campaign.py run --run-dir <prepared campaign directory> [--resume]
"""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent / "scripts" / Path(__file__).name
sys.argv[0] = str(TARGET)
runpy.run_path(str(TARGET), run_name="__main__")
