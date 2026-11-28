#!/usr/bin/env python3
"""Analysis of campaign 2 (V3 versus mixture weights on the board, paired packets).

usage: analyze_af2.py <stage S|M> <v3 run dir> <mixed run dir> [--root DIR] [--out DIR]
Stage M -> DIR/M_*.csv, DIR/analysis_M.json   (200 packets per point: indices 40..239)
Stage S -> DIR/S_*.csv, DIR/analysis_S.json   (40 packets per point: indices 0..39)
Fixed analysis as written in DESIGN_FIXED_BEFORE_RESULTS.md.  The case list <root>/plans/stage<stage>_cases.json gives the point list
(--root defaults to work/board_af2; pass 6_experiments/board_af2 for the recorded plans); the output directory --out (default <root>/analysis)
is never the recorded analysis folder.  Exact tests only (binomial sign test = exact McNemar, Clopper-Pearson, Holm); standard library.
    python -B 6_experiments/board_af2/scripts/analyze_af2.py M 6_experiments/board_af2/raw/M_campaign_v3 6_experiments/board_af2/raw/M_campaign_mixed --root 6_experiments/board_af2 --out work/board_af2_check
"""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
RECORDED = HERE.parent
Z = 1.959964
STRIDE = {3: 2100, 7: 1620}
BATCH = 10


def wilson(k, n, z=Z):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def cp(k, n, alpha=0.05):
    """Clopper-Pearson exact interval for a binomial proportion k/n."""
    def cdf(x, p):
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, x + 1))
    if n == 0:
        return (None, None)
    lo, hi = 0.0, 1.0
    if k > 0:
        a, b = 0.0, 1.0
        for _ in range(80):
            m = (a + b) / 2
            if 1 - cdf(k - 1, m) < alpha / 2:
                a = m
            else:
                b = m
        lo = (a + b) / 2
    if k < n:
        a, b = 0.0, 1.0
        for _ in range(80):
            m = (a + b) / 2
            if cdf(k, m) > alpha / 2:
                a = m
            else:
                b = m
        hi = (a + b) / 2
    return lo, hi


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n)


def holm(p):
    order = sorted(range(len(p)), key=lambda i: p[i])
    m, adj, run = len(p), [None] * len(p), 0.0
    for rank, i in enumerate(order):
        run = max(run, (m - rank) * p[i])
        adj[i] = min(1.0, run)
    return adj


def split_point(point):
    prof, m, s = point.split("_")
    return prof, int(m[1:]), float(s[3:])


def outcomes(d, base):
    """-> ({(point, packet_index): 0/1}, counters). A packet without FCS record counts as an error."""
    d = Path(d)
    batches = list(csv.DictReader(open(d / "board_per_batches.csv", encoding="utf-8")))
    flags = list(csv.DictReader(open(d / "fcs_flags.csv", encoding="utf-8")))
    by = {}
    for r in flags:
        by.setdefault((r["point"], int(r["batch"])), []).append(r)
    res = {}
    cnt = dict(batches=0, expected_packets=0, pkts=0, fcs_ok=0, underflow=0, drops=0, status_not_pass=0,
               batches_pkts_lt10=0, missed_packets=0, records=0, flag_rows=len(flags), slot_conflicts=0, counter_flag_mismatch=0)
    for b in batches:
        pt, bi = b["point"], int(b["batch"])
        mcs = split_point(pt)[1]
        stride = STRIDE[mcs]
        pk, ok = int(b["packets"]), int(b["fcs_ok"])
        cnt["batches"] += 1
        cnt["expected_packets"] += BATCH
        cnt["pkts"] += pk
        cnt["fcs_ok"] += ok
        cnt["underflow"] += int(b["underflow"])
        cnt["drops"] += int(b["drops"])
        cnt["records"] += int(b["records"])
        if b["status"] != "PASS":
            cnt["status_not_pass"] += 1
        if pk != BATCH:
            cnt["batches_pkts_lt10"] += 1
            cnt["missed_packets"] += BATCH - pk
        slots = {}
        for r in by.get((pt, bi), []):
            s = int(r["sample_index"]) // stride
            if s in slots or not 0 <= s < BATCH:
                cnt["slot_conflicts"] += 1
            slots[s] = int(r["fcs_ok"])
        if sum(slots.values()) != ok or len(slots) != pk:
            cnt["counter_flag_mismatch"] += 1
        for s in range(BATCH):
            res[(pt, base + bi * BATCH + s)] = slots.get(s, 0)
    return res, cnt


def snr50(pts):
    """pts: [(snr, per)] sorted by snr -> SNR at PER 0.5 by linear interpolation in the first bracketing adjacent pair, else None."""
    for (s0, p0), (s1, p1) in zip(pts, pts[1:]):
        if p0 >= 0.5 > p1:
            return s0 + (p0 - 0.5) / (p0 - p1) * (s1 - s0)
    return None


def wcsv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        names = []
        for r in rows:
            names += [k for k in r if k not in names]
        w = csv.DictWriter(fh, fieldnames=names, restval="")
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.6g}" if isinstance(v, float) else ("" if v is None else v)) for k, v in r.items()})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["S", "M"])
    ap.add_argument("v3_run")
    ap.add_argument("mixed_run")
    ap.add_argument("--root", type=Path, default=REPO / "work" / "board_af2")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    stage, d3, dm = args.stage, args.v3_run, args.mixed_run
    kind = "screening" if stage == "S" else "main"
    base = 0 if stage == "S" else 40
    n = 40 if stage == "S" else 200
    A = (args.out or (args.root / "analysis")).resolve()
    if A == (RECORDED / "analysis").resolve():
        raise SystemExit("refusing to write into the recorded analysis folder; use another --out")
    A.mkdir(parents=True, exist_ok=True)
    plan = json.loads((args.root / "plans" / f"stage{stage}_cases.json").read_text(encoding="utf-8"))
    points = plan["point_list"]
    v3, c3 = outcomes(d3, base)
    mx, cm = outcomes(dm, base)
    per, pair, long_rows = [], [], []
    for pt in points:
        prof, mcs, snr = split_point(pt)
        a = [v3[(pt, base + i)] for i in range(n)]
        b = [mx[(pt, base + i)] for i in range(n)]
        for i in range(n):
            long_rows.append(dict(point=pt, packet_index=base + i, v3_ok=a[i], mixed_ok=b[i]))
        for w, arr in (("v3", a), ("mixed", b)):
            e = n - sum(arr)
            lo, hi = wilson(e, n)
            per.append(dict(point=pt, profile=prof, mcs=mcs, snr_db=snr, weights=w, packets=n, errors=e, per=e / n,
                            wilson_low=lo, wilson_high=hi))
        both = sum(1 for x, y in zip(a, b) if x and y)
        vo = sum(1 for x, y in zip(a, b) if x and not y)
        mo = sum(1 for x, y in zip(a, b) if not x and y)
        nf = sum(1 for x, y in zip(a, b) if not x and not y)
        pair.append(dict(point=pt, profile=prof, mcs=mcs, snr_db=snr, packets=n, both_ok=both, v3_only_ok=vo, mixed_only_ok=mo,
                         both_fail=nf, v3_errors=n - sum(a), mixed_errors=n - sum(b), per_v3=(n - sum(a)) / n,
                         per_mixed=(n - sum(b)) / n, mcnemar_p_exact=mcnemar_exact(vo, mo)))
    for r, h in zip(pair, holm([r["mcnemar_p_exact"] for r in pair])):
        r["holm_p_all_main_points"] = h
    pair.sort(key=lambda r: (r["profile"], r["mcs"], r["snr_db"]))

    def pooled(rr_, label, prof="", mcs=""):
        b = sum(r["v3_only_ok"] for r in rr_)
        c = sum(r["mixed_only_ok"] for r in rr_)
        e3, em = sum(r["v3_errors"] for r in rr_), sum(r["mixed_errors"] for r in rr_)
        tot = sum(r["packets"] for r in rr_)
        lo, hi = cp(c, b + c) if b + c else (None, None)
        return dict(scope=label, profile=prof, mcs=mcs, points=len(rr_), packets=tot, v3_errors=e3, mixed_errors=em,
                    per_v3=e3 / tot if tot else None, per_mixed=em / tot if tot else None,
                    pct_change_errors=(100.0 * (em - e3) / e3) if e3 else None, v3_only_ok=b, mixed_only_ok=c, discordant=b + c,
                    share_discordant_for_mixed=(c / (b + c)) if b + c else None, cp95_low=lo, cp95_high=hi,
                    mcnemar_p_pooled=mcnemar_exact(b, c))

    prow, shift_rows = [], []
    for prof in "ABCDEF":
        for mcs in (3, 7):
            rr_ = [r for r in pair if r["profile"] == prof and r["mcs"] == mcs]
            if not rr_:
                prow.append(dict(scope="profile x MCS", profile=prof, mcs=mcs, points=0, packets=0, note="no transition on the grid (no main points)"))
                continue
            row = pooled(rr_, "profile x MCS", prof, mcs)
            p3 = sorted((r["snr_db"], r["per_v3"]) for r in rr_)
            pm = sorted((r["snr_db"], r["per_mixed"]) for r in rr_)
            s3, sm = snr50(p3), snr50(pm)
            shift = (sm - s3) if (s3 is not None and sm is not None) else None
            row["snr50_v3_db"], row["snr50_mixed_db"], row["snr_shift_db"] = s3, sm, shift
            prow.append(row)
            shift_rows.append(dict(profile=prof, mcs=mcs, main_snr_db=" ".join("%g" % s for s, _ in p3),
                                   per_v3=" ".join("%.3f" % q for _, q in p3), per_mixed=" ".join("%.3f" % q for _, q in pm),
                                   snr50_v3_db=s3, snr50_mixed_db=sm, snr_shift_db=shift))
    orows = [pooled(pair, f"all {kind} points"), pooled([r for r in pair if r["mcs"] == 3], f"MCS3 {kind} points", mcs=3),
             pooled([r for r in pair if r["mcs"] == 7], f"MCS7 {kind} points", mcs=7)]
    for prof in "ABCDEF":
        rr_ = [r for r in pair if r["profile"] == prof]
        if rr_:
            orows.append(pooled(rr_, "profile, both MCS", prof))
    counters = [dict(weights="v3", stage=stage, **c3), dict(weights="mixed", stage=stage, **cm)]

    wcsv(A / f"{stage}_per_by_point.csv", per)
    wcsv(A / f"{stage}_paired_by_point.csv", pair)
    wcsv(A / f"{stage}_pooled_by_profile_mcs.csv", prow)
    wcsv(A / f"{stage}_pooled_overall.csv", orows)
    wcsv(A / f"{stage}_snr_shift.csv", shift_rows) if shift_rows else None
    wcsv(A / f"{stage}_counters.csv", counters)
    wcsv(A / f"{stage}_packet_outcomes.csv", long_rows)
    (A / f"analysis_{stage}.json").write_text(json.dumps(dict(per=per, paired=pair, pooled_profile_mcs=prow, pooled_overall=orows,
                                                              snr_shift=shift_rows, counters=counters), indent=1), encoding="utf-8")
    for r in per:
        print("%-14s %-5s PER %.3f [%.3f,%.3f] err %d/%d" % (r["point"], r["weights"], r["per"], r["wilson_low"], r["wilson_high"], r["errors"], n))
    for r in pair:
        print("%-14s b=%d c=%d p=%.4g holm=%.4g" % (r["point"], r["v3_only_ok"], r["mixed_only_ok"], r["mcnemar_p_exact"], r["holm_p_all_main_points"]))
    for r in prow + orows:
        print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    print(counters)


if __name__ == "__main__":
    main()
