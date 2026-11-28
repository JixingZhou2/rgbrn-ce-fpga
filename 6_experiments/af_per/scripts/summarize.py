"""Aggregate per-job results into summary.csv / paired.csv / snr_gain.csv (Wilson z = 1.959964).

usage: summarize.py --plans main1 main2 --out <new dir> [--root <dir with results/<plan>/*.json>]
Every number is a count over the per-packet records stored in results/<plan>/*.json.  --root defaults to this folder
(the recorded results); the output directory (summary.csv, paired.csv, snr_gain_DERIVED.csv) is new or empty and is never the recorded folder.
Exit status 1: a named plan has no result file (nothing is written), or a job has a .FAILED.json and no result (the tables
are written and do not include it).
    python -B 6_experiments/af_per/scripts/summarize.py --plans main1 main2 --out work/af_per_summary
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

OUT = Path(__file__).resolve().parent.parent
Z95 = 1.959964
METHOD_ORDER = ["original", "ls", "v3", "mixed"]
METHOD_LABEL = {"original": "Original openwifi CE", "ls": "LS", "v3": "RG-BRN TGn-B (V3)", "mixed": "RG-BRN mixed A-F"}


def wilson(k, n, z=Z95):
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def sign_test_p(b, c):
    """Exact two-sided binomial sign test on discordant pairs (b: only A fails, c: only B fails)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def load(plans, root=None):
    rows = []
    for plan in plans:
        for f in sorted(((Path(root) if root else OUT) / "results" / plan).glob("*.json")):
            if f.name.endswith(".FAILED.json"):
                continue
            rows.append(json.loads(f.read_text(encoding="utf-8")))
    return rows


def without_result(plans, root=None):
    """Plans without a single result file, and jobs that failed and have no result."""
    base = (Path(root) if root else OUT) / "results"
    empty = [plan for plan in plans if not load([plan], root)]
    failed = [f for plan in plans for f in sorted((base / plan).glob("*.FAILED.json"))
              if not f.with_name(f.name[:-len(".FAILED.json")] + ".json").is_file()]
    return empty, failed


def aggregate(rows):
    agg = defaultdict(lambda: dict(packets=0, errors=0, ids={}))
    for r in rows:
        for p in r["per_packet"]:
            a = agg[(r["profile"], r["mcs"], float(p["snr_db"]), r["method"])]
            a["packets"] += 1
            a["errors"] += 0 if p["success"] else 1
            a["ids"][p["packet_id"]] = p["success"]
    return agg

def interp_snr(points, target):
    """points: list of (snr, per); first crossing of target from above (log10 PER interpolation). None if not bracketed."""
    pts = sorted(points)
    for (s0, p0), (s1, p1) in zip(pts, pts[1:]):
        if p0 >= target > p1 and p1 > 0 and p0 > p1:
            l0, l1, lt = math.log10(max(p0, 1e-9)), math.log10(p1), math.log10(target)
            return s0 + (s1 - s0) * (l0 - lt) / (l0 - l1)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plans", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prefix", default="")
    ap.add_argument("--root", default=None, help="directory that holds results/<plan>/*.json (default: this folder)")
    a = ap.parse_args()
    out = Path(a.out)
    if Path(a.out).resolve() == OUT:
        raise SystemExit("refusing to write into the folder of the recorded results; use another --out")
    empty, failed = without_result(a.plans, a.root)
    if empty:
        raise SystemExit("summarize: no result file results/<plan>/*.json below %s for: %s" % (a.root or OUT, ", ".join(empty)))
    out.mkdir(parents=True, exist_ok=True)
    rows = load(a.plans, a.root)
    agg = aggregate(rows)
    keys = sorted(agg, key=lambda k: (k[0], k[1], k[2], METHOD_ORDER.index(k[3])))
    with (out / f"{a.prefix}summary.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["profile", "mcs", "snr_db", "method", "packets", "errors", "per", "wilson95_low", "wilson95_high"])
        for k in keys:
            v = agg[k]
            lo, hi = wilson(v["errors"], v["packets"])
            w.writerow([k[0], k[1], f"{k[2]:g}", k[3], v["packets"], v["errors"], f"{v['errors'] / v['packets']:.6f}",
                        f"{lo:.6f}", f"{hi:.6f}"])
    # paired comparisons on identical packets (same channel, payload, noise)
    pairs = [("v3", "ls"), ("mixed", "ls"), ("mixed", "v3"), ("original", "ls"), ("v3", "original"), ("mixed", "original")]
    with (out / f"{a.prefix}paired.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["profile", "mcs", "snr_db", "method_a", "method_b", "packets_common", "errors_a", "errors_b",
                    "only_a_fails", "only_b_fails", "both_fail", "sign_test_p"])
        points = sorted({k[:3] for k in keys})
        for pt in points:
            for ma, mb in pairs:
                ka, kb = pt + (ma,), pt + (mb,)
                if ka not in agg or kb not in agg:
                    continue
                ia, ib = agg[ka]["ids"], agg[kb]["ids"]
                common = sorted(set(ia) & set(ib))
                if not common:
                    continue
                oa = sum((not ia[i]) and ib[i] for i in common)
                ob = sum(ia[i] and (not ib[i]) for i in common)
                both = sum((not ia[i]) and (not ib[i]) for i in common)
                w.writerow([*pt[:2], f"{pt[2]:g}", ma, mb, len(common), sum(not ia[i] for i in common),
                            sum(not ib[i] for i in common), oa, ob, both, f"{sign_test_p(oa, ob):.4g}"])
    # DERIVED SNR crossing / gain
    curves = defaultdict(list)
    for k in keys:
        v = agg[k]
        curves[(k[0], k[1], k[3])].append((k[2], v["errors"] / v["packets"]))
    with (out / f"{a.prefix}snr_gain_DERIVED.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["profile", "mcs", "target_per", "method", "snr_at_target_db", "gain_vs_ls_db", "gain_mixed_vs_v3_db",
                    "label"])
        for (prof, mcs) in sorted({(k[0], k[1]) for k in curves}):
            for target in (0.5, 0.1):
                cross = {m: interp_snr(curves[(prof, mcs, m)], target) for m in METHOD_ORDER if (prof, mcs, m) in curves}
                for m, s in cross.items():
                    g_ls = (cross["ls"] - s) if (s is not None and cross.get("ls") is not None) else None
                    g_mv = (cross["v3"] - s) if (m == "mixed" and s is not None and cross.get("v3") is not None) else None
                    w.writerow([prof, mcs, target, m, "" if s is None else f"{s:.2f}", "" if g_ls is None else f"{g_ls:.2f}",
                                "" if g_mv is None else f"{g_mv:.2f}", "DERIVED: log10-PER linear interpolation between bracketing measured points"])
    print(len(rows), "jobs;", len(keys), "points x methods")
    if failed:
        print("summarize: %d job(s) failed and have no result; the tables do not include them: %s"
              % (len(failed), ", ".join(f.name for f in failed)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
