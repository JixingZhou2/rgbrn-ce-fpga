"""Run the independent Python integer CE model (check_integer_model.infer, the reference of the RTL verification)
on selected rows of the TGn-B test set.

usage (from the repository root):
  python -B 6_experiments/fixedpoint/run_integer.py --part 0 --nparts 5 --out work/fixedpoint/integer_part0.npz
  python -B 6_experiments/fixedpoint/run_integer.py --rows rows.npy --out work/fixedpoint/some_rows.npz

--part K --nparts N selects the K-th contiguous slice of np.array_split(arange(13824), N) (the 5-way split of the
paper run); --rows takes an .npy file of row indices into the test set. Output (.npz): rows, h (n,64) complex128 in
units of y (int16-saturated integer outputs), noise, snr_q4, g_q15, rms_q, seconds.
Cost: about 0.24-0.27 s per pair on one CPU core (the whole test set: about 55 min single process).
"""
import argparse
import sys
sys.dont_write_bytecode = True
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DEFAULT_DATA, DEFAULT_PARAMS, check_out, load_params, load_test, raw_int16, run_integer_rows  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--rows", help=".npy file with row indices into the test set")
    g.add_argument("--part", type=int, help="index of the contiguous slice (with --nparts)")
    ap.add_argument("--nparts", type=int, default=5)
    ap.add_argument("--out", required=True, help="output .npz (must not lie in the tracked folder)")
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--params", default=str(DEFAULT_PARAMS), help="directory with the six MEM files")
    a = ap.parse_args(argv)
    out = Path(a.out)
    check_out(out.parent)
    if out.exists():
        raise SystemExit(f"{out} exists; results are never overwritten")
    d = load_test(a.data)
    raw = raw_int16(d)
    if a.rows:
        rows = np.load(a.rows)
    else:
        rows = np.array_split(np.arange(len(raw)), a.nparts)[a.part]
    p = load_params(a.params)
    h, sc, el = run_integer_rows(raw, rows, p)
    np.savez(out, rows=rows, h=h, seconds=el, **sc)
    print(f"done {len(rows)} rows in {el:.2f}s ({el / len(rows):.4f} s/row)")


if __name__ == "__main__":
    main()
