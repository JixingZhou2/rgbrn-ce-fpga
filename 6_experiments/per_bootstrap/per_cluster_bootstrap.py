#!/usr/bin/env python3
"""Cluster bootstrap of the pooled packet-error reductions of RG-BRN (C++ estimator model in the RTL receiver, TGn-B).

Reads the per-packet outcomes of the three C++-model PER campaigns, pools a set of (MCS, SNR) points, and resamples packet
CLUSTERS with replacement.  One cluster = one waveform id = one channel realisation and PSDU, which recurs at every SNR point of
its MCS (200 MCS3 + 200 MCS7 clusters); the vector of a cluster holds its error counts of the three methods summed over the
pooled points of that MCS.  Resampling is stratified by MCS (the 200 MCS3 and the 200 MCS7 clusters are drawn separately).
The reduction is 1 - errors(RG-BRN) / errors(comparator) of the pooled resample; the interval is the 2.5 / 97.5 percentile of
the resampled reductions.  The numerical core is the one of the recorded run (numpy default_rng(seed), 20,000 resamples, seed 1).

Input (default): the compact table of this folder, `recorded/per_packet_cpp.csv` (columns mcs, snr_db, method, waveform_id,
packet_error; made by `extract_per_packet.py` from the three `per_packet.csv` files of the release asset `cpp_per_results`).
With `--campaign-root DIR` the three campaign files are read directly (as the recorded run did).

    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap.py                       # writes nothing, prints the result lines
    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap.py --out work/per_bootstrap/result.txt
    python -B 6_experiments/per_bootstrap/per_cluster_bootstrap.py --campaign-root work/cpp_per_results

Printed lines (one per point set):
    <name> | clusters N | errors rg/ow/ls [a b c] | reduction vs openwifi X% [lo, hi] | vs LS Y% [lo, hi]
Point sets: the five a-priori waterfall points (openwifi PER in (0.1, 0.9); the set quoted in the manuscript), the eleven points
that the three campaigns share, and the eight points that the board also ran (point estimates; the manuscript quotes 13.9 % and 29.9 %).
numpy is required; run time about 10 s for three sets of 20,000 resamples.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root()
DEFAULT_TABLE = HERE / "recorded" / "per_packet_cpp.csv"
CAMPAIGN_FILES = [
    "iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/per_packet.csv",
    "iscas2027_system_tgnb_mcs3_dense200_20261010/reports/combined200/per_packet.csv",
    "iscas2027_system_tgnb300_20261008/reports/cumulative200/per_packet.csv",
]
# points at which the openwifi estimator's PER lies in (0.1, 0.9) (a-priori rule): MCS3 9/10/11 dB, MCS7 20/22 dB
WF = [(3, 9.0), (3, 10.0), (3, 11.0), (7, 20.0), (7, 22.0)]
# points shared by the three campaigns (RG-BRN, openwifi estimator and LS all present)
ALL = [(3, 9.0), (3, 10.0), (3, 11.0), (3, 13.0), (3, 15.0), (7, 20.0), (7, 22.0), (7, 25.0), (7, 30.0), (7, 35.0), (7, 40.0)]
# the eight points that the board also ran
BOARD8 = [(3, 9.0), (3, 10.0), (3, 11.0), (3, 13.0), (7, 18.0), (7, 20.0), (7, 22.0), (7, 25.0)]
METHODS = {"rg": "binary_cpp", "ow": "original_openwifi", "ls": "ls"}
# (name, points, with_interval): the third set is a point estimate only (the manuscript quotes no interval for it)
SETS = (("waterfall 5 points", WF, True),
        ("all measured points shared by C++ campaign (rg,ow,ls present)", ALL, True),
        ("eight points that the board also ran (point estimates, no interval)", BOARD8, False))


def load_table(path):
    v = {}
    with open(path, encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            v[(int(r["mcs"]), float(r["snr_db"]), r["waveform_id"], r["method"])] = int(r["packet_error"])
    return v


def load_campaigns(root):
    v = {}
    for rel in CAMPAIGN_FILES:
        with open(Path(root) / rel, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                v[(int(r["mcs"]), float(r["snr_db"]), r["waveform_id"], r["method"])] = int(r["packet_error"])
    return v


def build(V, points):
    """clusters: (mcs, waveform_id); vector of errors per method summed over the points of that mcs."""
    clus = {}
    for (m, s) in points:
        waves = sorted({k[2] for k in V if k[0] == m and k[1] == s and k[3] == "binary_cpp"})
        for w in waves:
            vec = clus.setdefault((m, w), np.zeros(3))
            for i, mm in enumerate(METHODS.values()):
                x = V.get((m, s, w, mm))
                if x is not None:
                    vec[i] += x
    keys = sorted(clus)
    M = np.array([clus[k] for k in keys])
    grp = np.array([k[0] for k in keys])
    return M, grp


def boot(V, points, B=20000, seed=1, interval=True):
    M, grp = build(V, points)
    tot = M.sum(0)
    red_ow = 1 - tot[0] / tot[1]
    red_ls = 1 - tot[0] / tot[2]
    if not interval:
        return tot, red_ow, None, red_ls, None, len(M)
    rng = np.random.default_rng(seed)
    idx3 = np.where(grp == 3)[0]
    idx7 = np.where(grp == 7)[0]
    ro, rl = [], []
    for _ in range(B):
        s = []
        if len(idx3):
            s.append(rng.choice(idx3, len(idx3)))
        if len(idx7):
            s.append(rng.choice(idx7, len(idx7)))
        s = np.concatenate(s)
        t = M[s].sum(0)
        ro.append(1 - t[0] / t[1])
        rl.append(1 - t[0] / t[2])

    def q(a):
        return (np.percentile(a, 2.5), np.percentile(a, 97.5))

    return tot, red_ow, q(ro), red_ls, q(rl), len(M)


def line(name, res):
    tot, ro, qo, rl, ql, n = res
    if qo is None:
        return ("%s | clusters %d | errors rg/ow/ls %s | reduction vs openwifi %.1f%% | vs LS %.1f%%"
                % (name, n, tot.astype(int), 100 * ro, 100 * rl))
    return ("%s | clusters %d | errors rg/ow/ls %s | reduction vs openwifi %.1f%% [%.1f, %.1f] | vs LS %.1f%% [%.1f, %.1f]"
            % (name, n, tot.astype(int), 100 * ro, 100 * qo[0], 100 * qo[1], 100 * rl, 100 * ql[0], 100 * ql[1]))


def run(V, B=20000, seed=1, sets=SETS):
    out = []
    for name, pts, interval in sets:
        out.append((name, boot(V, pts, B, seed, interval)))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", type=Path, default=DEFAULT_TABLE, help="compact per-packet table (default recorded/per_packet_cpp.csv)")
    ap.add_argument("--campaign-root", type=Path, default=None,
                    help="read the three campaign per_packet.csv files below this directory instead of --table")
    ap.add_argument("--resamples", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path, default=None, help="also write the result lines here (must not exist)")
    a = ap.parse_args(argv)
    if a.out is not None and a.out.exists():
        raise SystemExit("refusing to overwrite " + str(a.out))
    V = load_campaigns(a.campaign_root) if a.campaign_root else load_table(a.table)
    lines = [line(name, res) for name, res in run(V, a.resamples, a.seed)]
    for ln in lines:
        print(ln)
    if a.out is not None:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
