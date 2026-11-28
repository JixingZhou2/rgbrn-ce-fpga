#!/usr/bin/env python3
"""CPU check of the recorded dense baseline (campaign name LS-DNN; Table II rows "Dense, 1 layer" / "Dense, 2 layers", Sec. VI-B, intro).
Standard library only, about 1 s; it trains and evaluates nothing (see check_independent.py for the re-scoring).

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. The result CSVs are byte-identical to the files hashed by the evaluation itself (recorded/check.json results_sha256);
     the shipped checkpoint copies match recorded/checkpoints/provenance.json and name the checkpoint of each run.
  3. Per run: TGn-B macro and 60-degree macro = 10 log10 of the mean of the nine linear per-SNR values; A-F macro = the same
     over the six profile macros; 80 epochs completed; the best epoch is the minimum of the recorded validation curve.
  4. Harness checks recorded by the evaluation (pipeline_check.csv) all passed.
  5. Comparator rows equal the records of ../ablation and ../ablation_af.
  6. Table II cells (means over seeds 1-3, two decimals; storage in KiB) and the statements of Sec. VI-B.

    python -B 6_experiments/lsdnn_baseline/check_lsdnn.py
Exit status 0 = every check passed, 1 = a check failed.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE / "recorded"
ABL = HERE.parent / "ablation" / "recorded"
AF = HERE.parent / "ablation_af" / "recorded"
SNRS = [0, 5, 10, 15, 20, 25, 30, 35, 40]
PROFILES = ["tgn_a", "tgn_b", "tgn_c", "tgn_d", "tgn_e", "tgn_f"]
# Table II as printed: macro, 40 dB, 60 degrees, zero-shot A-F, KiB
TABLE_II = {"lsdnn1": ("-22.02", "-31.05", "-20.67", "-10.23", "42.86"), "lsdnn2": ("-22.54", "-30.88", "-21.16", "-10.17", "128.0")}
COLS = ("tgnb_test_macro_db", "tgnb_test_snr40_db", "phase60_macro_db", "af_macro_db")


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def db_mean(values):
    return 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in values) / len(values))


def main():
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

    meta = json.loads((REC / "check.json").read_text(encoding="utf-8"))
    for name, digest in meta["results_sha256"].items():
        check(sha256_file(REC / name) == digest, name + ": differs from the file hashed by the evaluation")
    print("result CSVs: %d byte-identical to the hashes written by the evaluation" % len(meta["results_sha256"]))

    runs = {r["run"]: r for r in read(REC / "mlp_baseline_results.csv")}
    check(sorted(runs) == ["lsdnn%d_s%d" % (v, s) for v in (1, 2) for s in (1, 2, 3)], "runs recorded: %s" % sorted(runs))
    phase = {(r["run"], int(float(r["phase_deg"]))): r for r in read(REC / "phase_stress.csv")}
    af = {}
    for r in read(REC / "af_zero_shot_per_profile.csv"):
        af.setdefault(r["run"], {})[r["profile"]] = float(r["macro_nmse_db"])
    curves = {}
    for r in read(REC / "training_curves.csv"):
        curves.setdefault(r["run"], []).append((int(r["epoch"]), float(r["val_nmse_db"])))
    prov = json.loads((REC / "checkpoints/provenance.json").read_text(encoding="utf-8"))["checkpoints"]
    for name, r in runs.items():
        check(abs(db_mean([float(r["tgnb_test_snr%d_db" % s]) for s in SNRS]) - float(r["tgnb_test_macro_db"])) < 1e-6, name + ": TGn-B macro")
        check(abs(db_mean([float(phase[(name, 60)]["nmse_db_snr%d" % s]) for s in SNRS]) - float(r["phase60_macro_db"])) < 1e-6, name + ": 60-degree macro")
        check(abs(db_mean([af[name][p] for p in PROFILES]) - float(r["af_macro_db"])) < 1e-9, name + ": A-F macro")
        c = curves.get(name, [])
        check(len(c) == 80 and min(c, key=lambda x: x[1])[0] == int(r["best_epoch"]), name + ": 80 epochs / best epoch")
        check(r["resumed"] == "False", name + ": resumed")
        summary = json.loads((REC / "runs" / name / "train/summary.json").read_text(encoding="utf-8"))
        check(summary["status"] == "completed" and summary["checkpoint_sha256"] == r["checkpoint_sha256"], name + ": summary.json")
        p = prov[name]
        check(p["source_checkpoint_sha256"] == r["checkpoint_sha256"] and
              sha256_file(REC / "checkpoints" / p["file"]) == p["portable_checkpoint_sha256"], name + ": checkpoint copy")
    print("per run: 6 runs recomputed (macro, 60 degrees, A-F, epochs, checkpoint identity)")

    pipeline = read(REC / "pipeline_check.csv")
    check(all(r["passed"] == "True" for r in pipeline), "a recorded harness check did not pass")
    print("recorded harness checks: %d of %d passed" % (sum(r["passed"] == "True" for r in pipeline), len(pipeline)))

    abl = {r["run"]: r for r in read(ABL / "ablation_summary.csv")}
    abl_stress = {(r["run"], int(float(r["phase_deg"]))): float(r["macro_nmse_db"]) for r in read(ABL / "ablation_phase_stress.csv")}
    abl_af = {r["run"]: float(r["af_macro_db"]) for r in read(AF / "af_zero_shot_summary.csv")}
    allv = {r["run"]: r for r in read(REC / "all_runs_values.csv")}
    n_cmp = 0
    for run, r in allv.items():
        if run in abl:
            n_cmp += 1
            check(abs(float(r["tgnb_test_macro_db"]) - float(abl[run]["macro_nmse_db"])) < 1e-4, run + ": comparator TGn-B macro")
            check(abs(float(r["phase60_macro_db"]) - abl_stress[(run, 60)]) < 1e-6, run + ": comparator 60 degrees")
            check(abs(float(r["af_macro_db"]) - abl_af[run]) < 1e-9, run + ": comparator A-F")
    check(n_cmp == 7, "comparator runs found: %d (expected bin_pc x3, fp32 x2, no gate x2)" % n_cmp)
    print("comparators: %d ablation runs equal to ../ablation and ../ablation_af" % n_cmp)

    mean = {}
    for group in ("lsdnn1", "lsdnn2", "bin_pc"):
        members = [r for run, r in allv.items() if run.startswith(group + "_")]
        check(len(members) == 3, group + ": three seeds")
        mean[group] = {c: sum(float(r[c]) for r in members) / len(members) for c in COLS}
    for group, cells in TABLE_II.items():
        members = [r for r in runs.values() if r["variant"] == group]
        printed = tuple("%.2f" % mean[group][c] for c in COLS)
        kib = int(members[0]["storage_bytes"]) / 1024.0
        printed += ("%.2f" % kib if kib < 100 else "%.1f" % kib,)
        check(printed == cells, "%s: Table II cells %s, printed %s" % (group, printed, cells))
        sd = [st.stdev(float(r[c]) for r in members) for c in COLS]
        print("  %-7s Table II %s   SD over seeds %s" % (group, "  ".join(printed), "  ".join("%.3f" % v for v in sd)))
    ls_af = float(read(REC / "af_zero_shot_summary.csv")[0]["af_macro_db"])
    d_macro = [mean[g]["tgnb_test_macro_db"] - mean["bin_pc"]["tgnb_test_macro_db"] for g in ("lsdnn1", "lsdnn2")]
    d_40 = [mean[g]["tgnb_test_snr40_db"] - mean["bin_pc"]["tgnb_test_snr40_db"] for g in ("lsdnn1", "lsdnn2")]
    d_af = [mean[g]["af_macro_db"] - mean["bin_pc"]["af_macro_db"] for g in ("lsdnn1", "lsdnn2")]
    check(["%.2f" % v for v in d_macro] == ["0.84", "0.32"], "TGn-B macro differences %s (printed 0.84 and 0.32)" % d_macro)
    check(all("%.0f" % v == "9" for v in d_40), "40 dB differences %s (printed 9)" % d_40)
    check(all(v >= 5.5 for v in d_af) and "%.1f" % min(d_af) == "5.5", "A-F differences %s (printed 5.5)" % d_af)
    check(all(mean[g]["af_macro_db"] > ls_af for g in ("lsdnn1", "lsdnn2")), "both dense networks behind LS on A-F")
    # per-SNR A-F values of every seed (check_independent.py): from 10 dB upward within 0.2 dB of -10.4 dB
    dense = [(r["run"], int(r["snr_db"]), float(r["af_nmse_db"])) for r in read(REC / "af_per_snr.csv") if r["run"] != "LS"]
    check(sorted((run, s) for run, s, _ in dense) == sorted((run, s) for run in runs for s in SNRS), "af_per_snr.csv: one row per run and SNR")
    for name in runs:
        per = {s: v for run, s, v in dense if run == name}
        af_all = 10.0 * math.log10(sum(10.0 ** (per[s] / 10.0) for s in SNRS) / len(SNRS))
        check(abs(af_all - float(runs[name]["af_macro_db"])) < 1e-6, name + ": af_per_snr.csv differs from the A-F macro")
    far = max(abs(v + 10.4) for _, s, v in dense if s >= 10)
    check(far <= 0.2, "Sec. VI-B: A-F NMSE from 10 dB upward within 0.2 dB of -10.4 dB (largest distance %.3f dB)" % far)
    print("A-F per SNR: every seed within %.3f dB of -10.4 dB from 10 dB upward" % far)
    print("Sec. VI-B: behind the 1-bit single-stage network by %.3f / %.3f dB (TGn-B macro), %.2f / %.2f dB (40 dB), "
          "%.2f / %.2f dB (zero-shot A-F; LS %.2f dB, networks %.2f / %.2f dB)"
          % (*d_macro, *d_40, *d_af, ls_af, mean["lsdnn1"]["af_macro_db"], mean["lsdnn2"]["af_macro_db"]))
    bin_snr = {s: sum(float(allv["bin_pc_s%d" % k]["tgnb_test_snr%d_db" % s]) for k in (1, 2, 3)) / 3 for s in SNRS}
    for g in ("lsdnn1", "lsdnn2"):
        better = {s: bin_snr[s] - sum(float(runs["%s_s%d" % (g, k)]["tgnb_test_snr%d_db" % s]) for k in (1, 2, 3)) / 3 for s in SNRS}
        print("  %s lower NMSE than the 1-bit mean at: %s" % (g, ", ".join("%d dB (by %.2f dB)" % (s, v) for s, v in better.items() if v > 0) or "no SNR point"))

    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
