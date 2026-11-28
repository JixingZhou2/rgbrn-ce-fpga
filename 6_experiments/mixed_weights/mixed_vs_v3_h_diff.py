#!/usr/bin/env python3
"""How much the mixed A-F weights move the board-visible H (mixed RTL vs V3 RTL).

For the three cases of the experiment, compare the mixed-weight RTL new_lts.txt capture
(rtl_mixed_run_20261124/cases/<case>/new_lts.txt) with the V3-weight capture of the same case
(reference_v3/cases/<case>/new_lts.txt).  Reports words differing per window (A = words 0..63,
B = 64..127 of each packet).  This proves that the bit-exact comparison against the mixed-weight
reference is non-trivial (the weight change moves the H stream).

Output: <repo>/work/mixed_weights/mixed_vs_v3_h_diff.json (default; --out to change).  The tracked
mixed_vs_v3_h_diff.json is the recorded result and can be compared with the re-computed one.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

MIXED = HERE / "rtl_mixed_run_20261124" / "cases"
V3 = mw_paths.V3_RTL_CASES
CASES = ("m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000")


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def load(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("mixed_vs_v3_h_diff.json"))
    args = ap.parse_args(argv)
    out = {"schema": "tcas1_supp.mixed_vs_v3_h/1",
           "note": "H stream of the mixed A-F weights vs the deployed V3 weights, same cases/stimulus",
           "cases": {}}
    for case in CASES:
        m = load(MIXED / case / "new_lts.txt")
        v = load(V3 / case / "new_lts.txt")
        n = min(len(m), len(v))
        diff = [k for k in range(n) if m[k][1:] != v[k][1:]]
        words = len(diff)
        window_a = sum(1 for k in diff if (k % 128) < 64)
        window_b = sum(1 for k in diff if (k % 128) >= 64)
        out["cases"][case] = {
            "mixed_words": len(m), "v3_words": len(v), "compared": n,
            "differing_words": words,
            "differing_fraction": round(words / n, 6) if n else None,
            "window_a_differing": window_a, "window_b_differing": window_b,
            "mixed_sha256": sha(MIXED / case / "new_lts.txt"),
            "v3_sha256": sha(V3 / case / "new_lts.txt"),
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["cases"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
