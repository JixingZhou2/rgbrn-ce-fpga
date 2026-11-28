#!/usr/bin/env python3
"""Mechanical selection of the main points from the screening data (rule in DESIGN_FIXED_BEFORE_RESULTS.md).

usage: select_points.py <v3 screening run dir> <mixed screening run dir> [--out DIR]
Writes DIR/screening_by_point.csv, DIR/selected_points.json, DIR/selected_points.csv   (DIR default work/board_af2/analysis; never the recorded folder)
The run directories hold board_per_batches.csv of the two screening sessions (raw/S_campaign_v3 and raw/S_campaign_mixed).
    python -B 6_experiments/board_af2/scripts/select_points.py 6_experiments/board_af2/raw/S_campaign_v3 6_experiments/board_af2/raw/S_campaign_mixed --out work/board_af2_check
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
RECORDED = HERE.parent
PROFILES = ["A", "B", "C", "D", "E", "F"]
GRID = {3: [8, 10, 12, 14, 16, 18, 20], 7: [20, 24, 28, 32, 36]}
N = 40
LO, HI = 0.08, 0.92


def errors(run):
    """-> {(profile, mcs, snr): errors of 40}; a missing packet counts as an error."""
    rows = list(csv.DictReader(open(Path(run) / "board_per_batches.csv", encoding="utf-8")))
    out = {}
    for r in rows:
        prof, m, s = r["point"].split("_")
        k = (prof, int(m[1:]), float(s[3:]))
        out[k] = out.get(k, 0) + (10 - int(r["fcs_ok"]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("v3_run")
    ap.add_argument("mixed_run")
    ap.add_argument("--out", type=Path, default=REPO / "work" / "board_af2" / "analysis")
    a = ap.parse_args()
    OUT = a.out.resolve()
    if OUT == (RECORDED / "analysis").resolve():
        raise SystemExit("refusing to write into the recorded analysis folder; use another --out")
    OUT.mkdir(parents=True, exist_ok=True)
    e3, em = errors(a.v3_run), errors(a.mixed_run)
    table, groups = [], []
    for p in PROFILES:
        for mcs in (3, 7):
            rows = []
            for s in GRID[mcs]:
                k = (p, mcs, float(s))
                x, y = e3[k], em[k]
                pv, pm = x / N, y / N
                rows.append(dict(profile=p, mcs=mcs, snr_db=s, v3_errors=x, mixed_errors=y, per_v3=pv, per_mixed=pm,
                                 mean_per=(pv + pm) / 2, qualifies=(LO <= pv <= HI and LO <= pm <= HI)))
            table += rows
            qual = [r for r in rows if r["qualifies"]]
            if len(qual) > 3:
                chosen = sorted(qual, key=lambda r: (abs(r["mean_per"] - 0.5), r["snr_db"]))[:3]
                rule = "more than 3 qualify: 3 with mean PER nearest 0.5"
            elif len(qual) >= 2:
                chosen, rule = qual, f"{len(qual)} qualify: all taken"
            else:
                cross = next((i for i in range(len(rows) - 1)
                              if rows[i]["mean_per"] >= 0.5 > rows[i + 1]["mean_per"]), None)
                if cross is None:
                    chosen, rule = [], "no transition on the grid"
                else:
                    chosen, rule = [rows[cross], rows[cross + 1]], f"{len(qual)} qualify: two grid points around the first 0.5 crossing"
            chosen = sorted(chosen, key=lambda r: r["snr_db"])
            groups.append(dict(profile=p, mcs=mcs, n_qualifying=len(qual), qualifying_snr_db=[r["snr_db"] for r in qual],
                               rule=rule, main_snr_db=[r["snr_db"] for r in chosen]))
    with open(OUT / "screening_by_point.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(table[0].keys()))
        w.writeheader()
        for r in table:
            w.writerow({k: (f"{v:.4f}" if isinstance(v, float) and k.startswith(("per", "mean")) else v) for k, v in r.items()})
    with open(OUT / "selected_points.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["profile", "mcs", "n_qualifying", "qualifying_snr_db", "rule", "main_snr_db"])
        for g in groups:
            w.writerow([g["profile"], g["mcs"], g["n_qualifying"], " ".join("%g" % s for s in g["qualifying_snr_db"]), g["rule"],
                        " ".join("%g" % s for s in g["main_snr_db"])])
    doc = dict(rule="DESIGN_FIXED_BEFORE_RESULTS.md", screening_runs=[str(a.v3_run), str(a.mixed_run)], groups=groups,
               main_points=sum(len(g["main_snr_db"]) for g in groups))
    (OUT / "selected_points.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    for g in groups:
        print(g["profile"], "MCS%d" % g["mcs"], "qualifying", g["qualifying_snr_db"], "->", g["main_snr_db"], "|", g["rule"])
    print("main points:", doc["main_points"])


if __name__ == "__main__":
    main()
