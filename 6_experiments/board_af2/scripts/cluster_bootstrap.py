#!/usr/bin/env python3
"""Channel-cluster bootstrap and sign test for the stage-M board outcomes (TGn-B weights against mixture weights).

Packet index i of a profile always uses the same channel (DESIGN_FIXED_BEFORE_RESULTS.md: channel order[i]), so the packets
of one (profile, index) share a channel across the SNR points and MCSs: these packets are one cluster.  The pooled exact
McNemar test treats them as independent; this script gives the cluster-aware statements (cluster bootstrap of the error
reduction, sign test on clusters).  Input: analysis/M_packet_outcomes.csv (point, packet_index, v3_ok, mixed_ok), 4,800
packet pairs.  Sec. VI-G of the manuscript prints the 95 % interval [11.4, 15.6] of the pooled reduction ("all").

usage (repository root):
  python -B 6_experiments/board_af2/scripts/cluster_bootstrap.py [--analysis DIR] [--out FILE]
default output work/board_af2/cluster_bootstrap.json; needs numpy; seconds.

Differences to the script of the campaign (same random stream and same output): the standard csv module replaces pandas,
locations are options.
"""
from __future__ import annotations

import argparse
import csv
import json
from math import comb
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
B = 20000
SEED = 20261125


def clusters(path):
    """sorted list of (profile, packet_index, V3 errors, mixture errors, points of the cluster)"""
    g = {}
    n = 0
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            k = (r["point"][0], int(r["packet_index"]))
            c = g.setdefault(k, [0, 0, 0])
            c[0] += 1 - int(r["v3_ok"])
            c[1] += 1 - int(r["mixed_ok"])
            c[2] += 1
            n += 1
    return [(k[0], k[1], *g[k]) for k in sorted(g)], n


def compute(path):
    g, pairs = clusters(path)
    rng = np.random.default_rng(SEED)
    res = {"packet_pairs": pairs, "clusters": len(g), "resamples": B, "seed": SEED}

    def boot(sub):
        v3 = np.array([c[2] for c in sub], float)
        mx = np.array([c[3] for c in sub], float)
        n = len(sub)
        idx = rng.integers(0, n, size=(B, n))
        r = 100.0 * (1.0 - mx[idx].sum(1) / v3[idx].sum(1))
        d = v3 - mx
        # sign test on clusters (ties dropped): H0 P(mixture has fewer errors) = 0.5
        pos, neg = int((d > 0).sum()), int((d < 0).sum())
        m = pos + neg
        k = max(pos, neg)
        p = min(1.0, 2.0 * sum(comb(m, i) for i in range(k, m + 1)) / 2.0 ** m)
        return {"clusters": int(n), "v3_errors": int(v3.sum()), "mixed_errors": int(mx.sum()),
                "reduction_pct": round(100.0 * (1.0 - mx.sum() / v3.sum()), 2),
                "ci95_pct": [round(float(np.percentile(r, 2.5)), 2), round(float(np.percentile(r, 97.5)), 2)],
                "clusters_mixed_fewer_errors": pos, "clusters_mixed_more_errors": neg, "clusters_equal": int(n - m),
                "sign_test_p_two_sided": p}

    profiles = sorted({c[0] for c in g})
    res["all"] = boot(g)
    res["by_profile"] = {p: boot([c for c in g if c[0] == p]) for p in profiles}
    # stratified bootstrap over profiles (resample clusters inside each profile) for the pooled statement
    v3s = [np.array([c[2] for c in g if c[0] == p], float) for p in profiles]
    mxs = [np.array([c[3] for c in g if c[0] == p], float) for p in profiles]
    rs = np.empty(B)
    for b in range(B):
        s3 = m3 = 0.0
        for v, m_ in zip(v3s, mxs):
            i = rng.integers(0, len(v), len(v))
            s3 += v[i].sum()
            m3 += m_[i].sum()
        rs[b] = 100.0 * (1.0 - m3 / s3)
    res["all_stratified_by_profile"] = {"reduction_pct": res["all"]["reduction_pct"],
                                        "ci95_pct": [round(float(np.percentile(rs, 2.5)), 2), round(float(np.percentile(rs, 97.5)), 2)]}
    return res, sorted({c[4] for c in g})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--analysis", type=Path, default=EXP / "analysis")
    ap.add_argument("--out", type=Path, default=EXP.parents[1] / "work" / "board_af2" / "cluster_bootstrap.json")
    a = ap.parse_args(argv)
    if a.out.exists():
        raise SystemExit("refusing to overwrite " + str(a.out))
    res, points = compute(a.analysis / "M_packet_outcomes.csv")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    x = res["all"]
    print("packet pairs %d, clusters %d, points per cluster %s" % (res["packet_pairs"], res["clusters"], points))
    print("ALL: -%.2f%% [%.2f, %.2f]; clusters mixture fewer / more / equal: %d / %d / %d; sign test p=%.3g"
          % (x["reduction_pct"], *x["ci95_pct"], x["clusters_mixed_fewer_errors"], x["clusters_mixed_more_errors"], x["clusters_equal"],
             x["sign_test_p_two_sided"]))
    print("stratified by profile:", res["all_stratified_by_profile"])
    for p, r in res["by_profile"].items():
        print("  %s: %d clusters, %d -> %d errors, -%.1f%% [%.1f, %.1f]; sign p=%.3g"
              % (p, r["clusters"], r["v3_errors"], r["mixed_errors"], r["reduction_pct"], *r["ci95_pct"], r["sign_test_p_two_sided"]))


if __name__ == "__main__":
    main()
