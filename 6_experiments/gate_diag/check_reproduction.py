#!/usr/bin/env python3
"""CPU reproduction check of the gate diagnostics against the recorded results (``6_experiments/gate_diag/results/``).

The recorded results come from one full GPU run (13,824 pairs, about 40 forward passes of the network).  A full CPU run of all
variants takes about an hour, so this check has two parts, together about 2 minutes on 3 CPU threads:

  Part A  full test split, no network forward pass (``gate_diag_phase.py --proxy-only``): the SNR proxies, the gate and the
          phase drift of both proxies depend on the observations only.  Every statistic is compared with the recorded table.
  Part B  stratified subset (default 64 pairs per SNR level = 576 pairs), all variants (``gate_diag_phase.py --subset-per-snr 64``):
          (B1) per-sample q / g of the subset against the same samples of Part A;
          (B2) identities that hold for every sample (g = 1 equals LS, the gate is the sigmoid of the PC proxy);
          (B3) the per-level gate mean against the recorded value (z-score of the subset mean);
          (B4) every gate-replacement delta of the recorded table and every common-phase change relative to phi = 0, each as a
               paired difference of macro NMSE with a bootstrap standard error (SNR-stratified resampling of the subset).
          A subset estimate agrees when |subset - recorded| <= max(3 SE, 0.02 dB).

Usage (repository root; the test split comes from the release asset ``data_tgnb_v3``)::

    python -B tools/fetch_assets.py --extract --only data_tgnb_v3
    python -B 6_experiments/gate_diag/check_reproduction.py                     # writes work/gate_diag_check/
    python -B 6_experiments/gate_diag/check_reproduction.py --data <dataset.npz> --work <new dir>

Exit status 0 = PASS, 1 = a check failed, 2 = usage / input error.  Nothing recorded is overwritten (``--work`` must not exist).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_ROOT = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())
sys.path.insert(0, str(_ROOT / "tools"))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root(HERE)
RECORDED = HERE / "results"
DEFAULT_DATA = ROOT / "work" / "data" / "test" / "dataset.npz"
DEFAULT_WORK = ROOT / "work" / "gate_diag_check"

TOL_DB_MOMENT = 1e-2     # dB: float32 CPU vs GPU rounding of the PC proxy (per-sample f32-f64 differences reach 1.3e-2 dB at 40 dB)
TOL_G = 1e-4             # gate (unitless)
TOL_SAMPLE = 1e-4        # per-sample agreement between the subset run and the full proxy-only run
SE_FLOOR_DB = 0.02
SE_MULT = 3.0
Z_GATE = 4.0
EXACT_COLS = {"snr_db", "n", "phase_deg", "equivalent_cfo_khz"}


def rd(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def fnum(x):
    return float(x)


def classify(col):
    if col in EXACT_COLS:
        return "exact"
    if col.startswith("g_"):
        return "g"
    return "db"


def compare_table(new_rows, rec_rows, label):
    """Max absolute deviation per column of the columns present in both tables (rows matched in order)."""
    if len(new_rows) != len(rec_rows):
        raise SystemExit("%s: %d rows against %d recorded rows" % (label, len(new_rows), len(rec_rows)))
    worst, where = {}, {}
    for a, b in zip(new_rows, rec_rows):
        for col in a:
            if col not in b:
                continue
            d = abs(fnum(a[col]) - fnum(b[col]))
            if d > worst.get(col, -1.0):
                worst[col], where[col] = d, a.get("snr_db", a.get("phase_deg"))
    return worst, where


def macro_db(level_means):
    return 10.0 * math.log10(sum(level_means) / len(level_means))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("RGBRN_GATE_DIAG_DATA", DEFAULT_DATA)),
                    help="TGn-B test dataset.npz (default: $RGBRN_GATE_DIAG_DATA or work/data/test/dataset.npz)")
    ap.add_argument("--work", type=Path, default=DEFAULT_WORK, help="new directory for the two runs and repro_check.json")
    ap.add_argument("--recorded", type=Path, default=RECORDED)
    ap.add_argument("--per-snr", type=int, default=64)
    ap.add_argument("--phases", nargs="+", default=["0", "30", "60"])
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--reuse", action="store_true", help="skip the two runs and compare the existing <work>/proxy_full and <work>/subset")
    args = ap.parse_args(argv)

    if not args.data.is_file():
        ap.error("test dataset not found: %s (python -B tools/fetch_assets.py --extract --only data_tgnb_v3)" % args.data)
    if args.work.exists() and not args.reuse:
        print("ERROR: --work exists already: %s" % args.work, file=sys.stderr)
        return 2
    t0 = time.time()
    proxy_dir, sub_dir = args.work / "proxy_full", args.work / "subset"
    script = str(HERE / "gate_diag_phase.py")
    timings = {}
    if not args.reuse:
        args.work.mkdir(parents=True)
        common = [sys.executable, "-B", script, "--data", str(args.data), "--threads", str(args.threads), "--per-sample"]
        for name, cmd, out in (("proxy_full", common + ["--proxy-only"], proxy_dir),
                               ("subset", common + ["--subset-per-snr", str(args.per_snr), "--phases"] + args.phases, sub_dir)):
            t1 = time.time()
            rc = subprocess.call(cmd + ["--out", str(out)], stdout=subprocess.DEVNULL if name == "proxy_full" else None)
            timings[name] = round(time.time() - t1, 1)
            if rc != 0:
                print("ERROR: run %s failed (exit %d)" % (name, rc), file=sys.stderr)
                return 2
    import numpy as np

    rec = args.recorded
    report = dict(checks={}, timings_s=timings)
    failures = []

    def verdict(name, ok, **info):
        report["checks"][name] = dict(ok=bool(ok), **info)
        print("%-4s %-34s %s" % ("PASS" if ok else "FAIL", name, " ".join("%s=%s" % (k, v) for k, v in info.items() if k != "detail")))
        if not ok:
            failures.append(name)

    # ------------------------------------------------------------------ Part A: tables on the full split
    tables = [("proxy_vs_snr", proxy_dir / "proxy_vs_snr.csv", rec / "proxy_vs_snr.csv"),
              ("gate_g_vs_snr", proxy_dir / "gate_g_vs_snr.csv", rec / "gate_vs_snr.csv"),
              ("phase_feature_drift", proxy_dir / "phase_feature_drift.csv", rec / "phase_feature_drift.csv")]
    worst_db_moment = worst_db_extreme = worst_g = 0.0
    worst_l2 = 0.0
    detail = {}
    exact_ok = True
    for label, new, old in tables:
        worst, where = compare_table(rd(new), rd(old), label)
        detail[label] = {c: worst[c] for c in worst}
        for col, d in worst.items():
            kind = classify(col)
            if kind == "exact":
                exact_ok &= d == 0.0
            elif kind == "g":
                worst_g = max(worst_g, d)
            else:
                extreme = any(t in col for t in ("p05", "p95", "max_abs"))
                if "q_l2" in col:
                    worst_l2 = max(worst_l2, d)
                if extreme:
                    worst_db_extreme = max(worst_db_extreme, d)
                else:
                    worst_db_moment = max(worst_db_moment, d)
    verdict("A1 row keys (snr, n, phase) exact", exact_ok)
    verdict("A2 proxy moments (dB)", worst_db_moment <= TOL_DB_MOMENT, max_dev_db="%.2e" % worst_db_moment, tol=TOL_DB_MOMENT)
    verdict("A3 proxy percentiles / extremes (dB)", worst_db_extreme <= TOL_DB_MOMENT, max_dev_db="%.2e" % worst_db_extreme, tol=TOL_DB_MOMENT)
    verdict("A4 gate statistics", worst_g <= TOL_G, max_dev="%.2e" % worst_g, tol=TOL_G)
    # the RMSE-under-rotation columns are new in the portable script: at phi = 0 they must equal the recorded RMSE ranges
    row0 = next(r for r in rd(proxy_dir / "phase_feature_drift.csv") if float(r["phase_deg"]) == 0.0)
    rsum = json.loads((rec / "summary.json").read_text(encoding="utf-8"))
    d0 = max(abs(float(row0["q_pc_rmse_min_db"]) - rsum["proxy_rmse_range_pc_db"][0]), abs(float(row0["q_pc_rmse_max_db"]) - rsum["proxy_rmse_range_pc_db"][1]),
             abs(float(row0["q_l2_rmse_min_db"]) - rsum["proxy_rmse_range_l2_db"][0]), abs(float(row0["q_l2_rmse_max_db"]) - rsum["proxy_rmse_range_l2_db"][1]))
    verdict("A5 proxy RMSE ranges at phi = 0 (dB)", d0 <= TOL_DB_MOMENT, max_dev_db="%.2e" % d0, tol=TOL_DB_MOMENT)
    report["A_tables_max_dev"] =dict(proxy_moments_db=worst_db_moment, proxy_extremes_db=worst_db_extreme, gate=worst_g,
                                      l2_proxy_columns_db=worst_l2, per_column=detail)

    # float32 rounding of the PC proxy (CPU here, GPU in the recorded run): per-sample difference to a float64 evaluation
    sys.path.insert(0, str(ROOT / "3_simulation"))
    import torch
    from paper_experiments.data import load_dataset, normalize_observations
    from paper_experiments.models import reliability_db
    torch.set_num_threads(args.threads)
    ds = load_dataset(str(args.data))
    x, _, _ = normalize_observations(ds)
    xb = torch.as_tensor(x)
    with torch.inference_mode():
        q32 = reliability_db(xb, "pc").numpy().astype(float)
        q64 = reliability_db(xb.double(), "pc", force_fp32=False).numpy()
    snr_all = np.asarray(ds["snr_db"], float)
    f32 = {float(l): float(np.abs(q32 - q64)[snr_all == l].max()) for l in np.unique(snr_all)}
    report["f32_vs_f64_q_pc_max_dev_db_by_snr"] = f32
    print("     float32 vs float64 PC proxy, max per-sample deviation (dB): " + ", ".join("%g dB: %.1e" % (k, v) for k, v in f32.items()))

    # ------------------------------------------------------------------ Part B: subset
    ps_full = {r["sample_id"]: r for r in rd(proxy_dir / "per_sample.csv")}
    ps_sub = rd(sub_dir / "per_sample.csv")
    d_sub = 0.0
    for r in ps_sub:
        f = ps_full[r["sample_id"]]
        for c in ("q_pc_db", "q_l2_db", "g"):
            d_sub = max(d_sub, abs(float(r[c]) - float(f[c])))
    verdict("B1 per-sample q_pc, q_l2, g vs full run", d_sub <= TOL_SAMPLE, samples=len(ps_sub), max_dev="%.2e" % d_sub, tol=TOL_SAMPLE)

    cols = list(ps_sub[0].keys())
    data = {c: np.array([float(r[c]) for r in ps_sub]) for c in cols if c != "sample_id"}
    snr = data["snr_db"]
    levels = np.unique(snr)
    summ = json.loads((sub_dir / "summary.json").read_text(encoding="utf-8"))
    mu, width = summ["gate"]["mu_db"], summ["gate"]["width_db"]
    g_pred = 1.0 / (1.0 + np.exp(-(data["q_pc_db"] - mu) / width))
    d_gate = float(np.abs(g_pred - data["g"]).max())
    colmap = json.loads((sub_dir / "per_sample_columns.json").read_text(encoding="utf-8"))
    vkey = {name: k for k, name in colmap.items() if k.startswith("nmse_v")}
    ls_gap = float(np.abs(10 * np.log10(data[vkey["g = 1 (pure LS)"]] / data["nmse_ls"])).max())
    verdict("B2 gate = sigmoid((q_pc-mu)/width)", d_gate <= TOL_G, max_dev="%.2e" % d_gate, tol=TOL_G)
    verdict("B2 g = 1 equals LS per sample (dB)", ls_gap <= 1e-3, max_dev_db="%.2e" % ls_gap, tol=1e-3)

    rec_gate = {float(r["snr_db"]): r for r in rd(rec / "gate_vs_snr.csv")}
    sub_gate = {float(r["snr_db"]): r for r in rd(sub_dir / "gate_vs_snr.csv")}
    zs = {}
    for lv, r in sub_gate.items():
        zs[lv] = (float(r["g_mean"]) - float(rec_gate[lv]["g_mean"])) / (float(rec_gate[lv]["g_std"]) / math.sqrt(float(r["n"])))
    zmax = max(abs(v) for v in zs.values())
    verdict("B3 per-level gate mean (z of subset mean)", zmax <= Z_GATE, max_abs_z="%.2f" % zmax, limit=Z_GATE)
    report["B3_gate_mean_z"] = zs

    # B4 paired macro differences with a bootstrap standard error
    rng = np.random.default_rng(20261125)
    idx_by_level = [np.flatnonzero(snr == lv) for lv in levels]
    resamples = [rng.integers(0, len(ix), size=(args.bootstrap, len(ix))) for ix in idx_by_level]

    def macro_boot(col):
        v = data[col]
        lm = np.stack([v[ix][rs].mean(axis=1) for ix, rs in zip(idx_by_level, resamples)], axis=1)   # [R, L]
        return 10 * np.log10(lm.mean(axis=1))

    def macro_pt(col):
        v = data[col]
        return float(10 * np.log10(np.mean([v[ix].mean() for ix in idx_by_level])))

    rows = []
    rec_swap = rd(rec / "gate_swap_frozen.csv")
    dep = macro_boot("nmse_v00")
    for r in rec_swap:
        col = vkey[r["variant"]]
        if col == "nmse_v00":          # the deployed gate is the reference of every delta
            continue
        est = macro_pt(col) - macro_pt("nmse_v00")
        se = float(np.std(macro_boot(col) - dep))
        dev = est - float(r["delta_vs_deployed_db"])
        ok = abs(dev) <= max(SE_MULT * se, SE_FLOOR_DB)
        rows.append(dict(item="gate: " + r["variant"], recorded_db=float(r["delta_vs_deployed_db"]), subset_db=est, se_db=se, dev_db=dev, ok=bool(ok)))
    rec_ph = {(float(r["phase_deg"]), r["method"]): float(r["macro_nmse_db"]) for r in rd(rec / "phase_stress.csv")}
    method_key = {"LS (pair average)": "ls", "RG-BRN V3 (deployed PC gate)": "v3", "V3 weights, L2-proxy gate (frozen)": "l2gate",
                  "V3 + observation-only phase alignment (diagnostic)": "aligned"}
    for phi in sorted({float(p) for p in args.phases} - {0.0}):
        for mname, key in method_key.items():
            c1, c0 = "nmse_phi%g_%s" % (phi, key), "nmse_phi0_%s" % key
            if c1 not in data or c0 not in data:
                continue
            est = macro_pt(c1) - macro_pt(c0)
            se = float(np.std(macro_boot(c1) - macro_boot(c0)))
            ref = rec_ph[(phi, mname)] - rec_ph[(0.0, mname)]
            dev = est - ref
            rows.append(dict(item="phase %g deg minus 0 deg: %s" % (phi, mname), recorded_db=ref, subset_db=est, se_db=se, dev_db=dev,
                             ok=bool(abs(dev) <= max(SE_MULT * se, SE_FLOOR_DB))))
    bad = [r for r in rows if not r["ok"]]
    verdict("B4 paired deltas (gate swap, phase)", not bad, items=len(rows), failed=len(bad),
            max_abs_dev_db="%.3f" % max(abs(r["dev_db"]) for r in rows))
    report["B4_rows"] = rows
    report["subset_macro_db"] = dict(deployed=summ["reproduced_macro_v3_db"], ls=summ["reproduced_macro_ls_db"], n=summ["n"])
    for r in rows:
        print("     %-92s rec %8.3f  sub %8.3f  SE %.3f  %s" % (r["item"][:92], r["recorded_db"], r["subset_db"], r["se_db"], "ok" if r["ok"] else "OUT"))

    report["seconds_total"] = round(time.time() - t0, 1)
    report["verdict"] = "PASS" if not failures else "FAIL: " + ", ".join(failures)
    (args.work / "repro_check.json").write_text(json.dumps(report, indent=1, default=float), encoding="utf-8")
    print("verdict: %s  (%.1f s; details in %s)" % (report["verdict"], report["seconds_total"],
                                                     (args.work / "repro_check.json").relative_to(ROOT).as_posix()
                                                     if str(args.work).startswith(str(ROOT)) else "repro_check.json"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
