#!/usr/bin/env python3
"""CPU check of the zero-shot TGn A-F scoring of the retrained variants (Table II, column "Zero-shot A-F"; Sec. VI-B).
Standard library only, about 1 s.

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. Per run: A-F and B-F macro = 10 log10 of the mean of the linear per-profile macros (1e-9 dB); the checkpoint SHA-256 equals
     the one of ../ablation/recorded/ablation_summary.csv; the TGn-B macro carried in the summary equals the ablation record (1e-4 dB).
  3. LS and the deployed V3: the recorded maximum differences to the tracked per-sample errors are below 1e-12, and their
     per-profile macros equal those recomputed here from ../tgn_af/eval/af_test/per_sample_errors.csv (1e-9 dB).
  4. Table II cells (seed means, two decimals) and the statements of Sec. VI-B that rest on this column.
  5. With --fresh DIR (output of eval_af_zero_shot.py): every run present there agrees with the recorded values (--tol, 1e-3 dB).

    python -B 6_experiments/ablation_af/check_ablation_af.py
    python -B 6_experiments/ablation_af/check_ablation_af.py --fresh work/ablation_af/results
Exit status 0 = every check passed, 1 = a check failed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE / "recorded"
ABL = HERE.parent / "ablation" / "recorded"
RETAINED = HERE.parent / "tgn_af" / "eval" / "af_test" / "per_sample_errors.csv"
PROFILES = ["tgn_a", "tgn_b", "tgn_c", "tgn_d", "tgn_e", "tgn_f"]
# printed cells of Table II (seed means) and the deployed row
TABLE_II = {"binary_pc": "-15.76", "fp32_pc": "-15.64", "binary_none": "-13.86", "binary_l2": "-15.72", "deployed_V3": "-17.58"}


def db(x):
    return 10.0 * math.log10(x)


def lin(x):
    return 10.0 ** (x / 10.0)


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fresh", type=Path, default=None)
    ap.add_argument("--tol", type=float, default=1e-3)
    a = ap.parse_args(argv)
    fails = []

    def check(ok, msg):
        if not ok:
            fails.append(msg)

    n = 0
    for ln in (HERE / "RECORDED.sha256").read_text(encoding="utf-8").splitlines():
        if ln.strip():
            digest, name = ln.split(None, 1)
            n += 1
            f = HERE / name.strip()
            check(f.is_file() and sha256_file(f) == digest, "recorded file missing or changed: " + name.strip())
    print("RECORDED.sha256: %d files" % n)

    summary = {r["run"]: r for r in read(REC / "af_zero_shot_summary.csv")}
    per = {}
    for r in read(REC / "af_zero_shot_per_profile.csv"):
        per.setdefault(r["run"], {})[r["profile"]] = float(r["macro_nmse_db"])
    meta = json.loads((REC / "check.json").read_text(encoding="utf-8"))
    abl = {r["run"]: r for r in read(ABL / "ablation_summary.csv")}

    for run, s in summary.items():
        vals = [per[run][p] for p in PROFILES]
        check(abs(db(sum(map(lin, vals)) / 6) - float(s["af_macro_db"])) < 1e-9, run + ": A-F macro")
        check(abs(db(sum(map(lin, vals[1:])) / 5) - float(s["bf_macro_db"])) < 1e-9, run + ": B-F macro")
        if run.startswith("_"):
            continue
        check(run in abl, run + ": not in the ablation summary")
        if run in abl:
            check(meta["runs"].get(run) == abl[run]["checkpoint_sha256"], run + ": checkpoint SHA-256 differs from the ablation record")
            check(abs(float(s["tgnb_v3_test_macro_db"]) - float(abl[run]["macro_nmse_db"])) < 1e-4, run + ": TGn-B macro")
    check(sorted(r for r in summary if not r.startswith("_")) == sorted(abl), "the scored runs differ from the finished ablation runs")
    print("per run: %d series recomputed; %d retrained checkpoints match the ablation record" % (len(summary), len(meta["runs"])))

    check(meta["ls_max_abs_diff_linear"] < 1e-12 and meta["v3_max_abs_diff_linear_vs_retained"] < 1e-12, "LS / V3 differences in check.json")
    cells = {}
    for r in read(RETAINED):
        for run, col in (("_ls", "ls:linear_nmse"), ("_v3", "RG-BRN-TGnB:linear_nmse")):
            cells.setdefault((run, r["profile"], float(r["snr_db"])), []).append(float(r[col]))
    for run in ("_ls", "_v3"):
        for p in PROFILES:
            levels = [v for (rr, pp, _), v in cells.items() if rr == run and pp == p]
            if not check_len(levels, check, run, p):
                continue
            m = sum(math.fsum(v) / len(v) for v in levels) / len(levels)
            check(abs(db(m) - per[run][p]) < 1e-9, "%s %s: tracked per-sample errors give %.9f, recorded %.9f" % (run, p, db(m), per[run][p]))
    print("LS and deployed V3: per-profile macros equal to the tracked per-sample errors of ../tgn_af")

    groups = {}
    for run, s in summary.items():
        if run != "_ls":
            groups.setdefault(s["variant"], []).append(s)
    mean = {}
    for variant, rows in groups.items():
        mean[variant] = sum(float(r["af_macro_db"]) for r in rows) / len(rows)
        printed = "%.2f" % mean[variant]
        check(printed == TABLE_II.get(variant), "Table II cell of %s: %s, printed %s" % (variant, printed, TABLE_II.get(variant)))
        hi = sum(float(r["af_highsnr_ge25_db"]) for r in rows) / len(rows)
        print("  %-12s n=%d  A-F macro %.4f dB (printed %s)   A-F >= 25 dB %.4f dB" % (variant, len(rows), mean[variant], printed, hi))
    ls = float(summary["_ls"]["af_macro_db"])
    print("  %-12s      A-F macro %.4f dB                     A-F >= 25 dB %.4f dB" % ("LS", ls, float(summary["_ls"]["af_highsnr_ge25_db"])))
    gate_lead = mean["binary_none"] - mean["binary_pc"]
    dep_lead = mean["binary_pc"] - mean["deployed_V3"]
    check("%.1f" % gate_lead == "1.9", "gate lead on A-F %.4f dB (printed 1.9)" % gate_lead)
    check("%.1f" % dep_lead == "1.8", "deployed weights ahead of the single-stage retraining by %.4f dB (printed 1.8)" % dep_lead)
    check(abs(mean["binary_pc"] - mean["fp32_pc"]) < 0.15, "1-bit and FP32 twin level on A-F")
    print("Sec. VI-B: gate lead %.3f dB; 1-bit minus FP32 %.3f dB; deployed ahead of the single-stage retraining by %.3f dB"
          % (gate_lead, mean["binary_pc"] - mean["fp32_pc"], dep_lead))

    if a.fresh is not None:
        fresh = {r["run"]: r for r in read(a.fresh / "af_zero_shot_summary.csv")}
        worst = 0.0
        for run, s in fresh.items():
            check(run in summary, "fresh run %s is not recorded" % run)
            if run in summary:
                for k in ("af_macro_db", "bf_macro_db", "af_highsnr_ge25_db", "af_band_0_15_db", "tgnb_subset_macro_db"):
                    worst = max(worst, abs(float(s[k]) - float(summary[run][k])))
        check(worst <= a.tol, "fresh values differ by %.3e dB (tolerance %g)" % (worst, a.tol))
        print("fresh run: %d series (%s), largest difference %.3e dB" % (len(fresh), " ".join(fresh), worst))

    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


def check_len(levels, check, run, profile):
    ok = len(levels) == 9
    check(ok, "%s %s: %d SNR levels in the tracked table" % (run, profile, len(levels)))
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
