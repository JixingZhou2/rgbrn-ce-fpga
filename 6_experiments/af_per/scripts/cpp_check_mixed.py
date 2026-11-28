"""Numerical check of the mixed-A-F C++ export: C++ double/float references vs PyTorch on a stratified A-F test subset.

Same checker (paper_experiments/cpp_check.compare_references) that validated the TGn-B V3 header; the subset is
4 samples per (profile, SNR) = 216 samples of the combined A-F TEST dataset (never used for training).

    python -B 6_experiments/af_per/scripts/cpp_check_mixed.py [--out work/af_per/assets]
Inputs: work/tgn_af/data/mixed/test/dataset.npz (asset tgn_af_data_mixed), 2_training/checkpoints/tgn_af/mixed_af/best.pt, and the
exported header <out>/mixed_af_weights.h (see af_per.py for the export command); needs a C++ compiler (3_simulation/paper_experiments/cpp_reference.py).
The recorded report is assets/cpp_check_mixed_report.json of this folder.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
sys.path.insert(0, str(REPO / "3_simulation"))
from paper_experiments.data import load_dataset, subset, save_dataset  # noqa: E402
from paper_experiments.cpp_check import compare_references  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=REPO / "work" / "af_per" / "assets", help="directory with mixed_af_weights.h; receives cpp_check_subset.npz and cpp_check_mixed/")
    ap.add_argument("--data", type=Path, default=REPO / "work" / "tgn_af" / "data" / "mixed" / "test" / "dataset.npz")
    ap.add_argument("--checkpoint", type=Path, default=REPO / "2_training" / "checkpoints" / "tgn_af" / "mixed_af" / "best.pt")
    a = ap.parse_args()
    data = load_dataset(a.data)
    prof, snr = np.asarray(data["profile"]).astype(str), np.asarray(data["snr_db"], float)
    idx = []
    for p in sorted(set(prof)):
        for s in sorted(set(snr)):
            sel = np.flatnonzero((prof == p) & (snr == s))
            idx.extend(sel[np.linspace(0, len(sel) - 1, 4).astype(int)].tolist())
    sub = subset(data, np.array(sorted(idx)))
    path = a.out / "cpp_check_subset.npz"
    if not path.exists():
        save_dataset(sub, path)
    report = compare_references(load_dataset(path), a.out / "cpp_check_mixed", checkpoint=a.checkpoint,
                                weights=a.out / "mixed_af_weights.h", threads=1)
    print(json.dumps({"passed": report["passed"], "checks": report["checks"], "samples": report["samples"],
                      "dir": report["output_dir"]}, indent=1))


if __name__ == "__main__":
    main()
