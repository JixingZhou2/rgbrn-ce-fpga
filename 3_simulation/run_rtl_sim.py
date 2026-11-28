"""Convenience launcher for the channel-first RTL co-simulation.

Equivalent to ``python 3_simulation/rtl_cosim/run_rtl_sim.py``. All arguments
and output locations are described in that file's ``--help``.
"""
from pathlib import Path
import runpy
import sys

TARGET = Path(__file__).resolve().parent / "rtl_cosim" / "run_rtl_sim.py"

if __name__ == "__main__":
    sys.argv[0] = str(TARGET)
    runpy.run_path(str(TARGET), run_name="__main__")
