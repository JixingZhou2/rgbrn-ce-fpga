#!/usr/bin/env python3
"""CPU check of the recorded ablation (Table II, Fig. 6c, Sec. VI-B): about 1 s, standard library only.

It recomputes the headline numbers from the recorded files and exits 0 inside the stated tolerances; it does not train anything.

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. Per run (recorded/ablation_summary.csv): macro NMSE = 10 log10 of the mean of the nine linear per-SNR values and the
     25-40 dB value likewise (tolerance 2e-3 dB: the CSV holds 4 decimals); 80 epochs; 179,544 parameters; packed bytes 62,816 (1-bit
     body) or 725,856 (FP32 twin); the per-run result.json agrees with the CSV row (checkpoint SHA-256, macro within 6e-5 dB).
  3. recorded/ablation_per_snr_curves.csv equals the per-SNR columns of the summary (1e-4 dB), every 95 % interval contains its value;
     the reference rows reproduce the deployed V3 (macro -22.566 dB) and dual-L-LTF LS (-11.906 dB) of the manuscript within 2e-3 dB.
  4. recorded/ablation_variant_aggregate.csv equals mean, SD (n - 1), min, max and the per-SNR means recomputed from the rows (1e-4).
  5. recorded/ablation_phase_stress.csv: macro / high-SNR recomputed from the nine per-SNR values (1e-6 dB); phase 0 equals the
     summary (5e-4 dB); the gate of every PC-gated run is unchanged by the rotation (1e-6); the deployed V3 and LS rows equal the common-phase
     table of 6_experiments/gate_diag (1e-3 dB) when that folder is present.
  6. Table II of the manuscript (retrained rows and the deployed row): seed means of the TGn-B macro NMSE, the 40 dB value, the
     macro NMSE at 60 degrees and the zero-shot TGn A-F macro (the last read from ../ablation_af/recorded), the storage in KiB,
     and the largest standard deviation over seeds named in the table note.
  7. The statements of Sec. VI-B that rest on these runs: the gate gain at 40 dB and on A-F, the phase-consistent against the L2
     proxy at 0 and 60 degrees, and the 1-bit-body network against its FP32 twin.

    python -B 6_experiments/ablation/check_ablation.py
    python -B 6_experiments/ablation/check_ablation.py --headline                     # also print the Markdown tables of the recorded state
    python -B 6_experiments/ablation/check_ablation.py --write-status recorded/STATUS.json --source-time 2026-11-26T02:59:37Z   # maintainers
Exit status 0 = every check inside tolerance, 1 = a check failed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REC = HERE / "recorded"
SNRS = [0, 5, 10, 15, 20, 25, 30, 35, 40]
PACKED = {"binary": 62816, "fp32": 725856}
PARAMS = 179544
VARIANT_OF = {("binary", "pc"): "binary_gated_pc", ("fp32", "pc"): "fp32_gated_pc", ("binary", "none"): "binary_nogate",
              ("binary", "l2"): "binary_l2gate"}
LABEL = {"binary_gated_pc": "Single-stage reference (1-bit, PC gate)", "fp32_gated_pc": "FP32 twin", "binary_nogate": "No gate",
         "binary_l2gate": "L2-proxy gate"}
# cells of Table II of the final manuscript: (seeds, TGn-B macro, 40 dB, 60 degrees macro, zero-shot A-F macro, KiB)
TABLE_II = {"binary_gated_pc": (3, "-22.86", "-40.08", "-21.41", "-15.76", "61.34"),
            "fp32_gated_pc": (2, "-23.37", "-42.28", "-19.25", "-15.64", "708.8"),
            "binary_nogate": (2, "-22.78", "-34.96", "-21.36", "-13.86", "61.34"),
            "binary_l2gate": (1, "-22.84", "-40.22", "-20.53", "-15.72", "61.34"),
            "deployed": (1, "-22.57", "-40.56", "-21.25", "-17.58", "61.34")}
AF_SUMMARY = HERE.parent / "ablation_af" / "recorded" / "af_zero_shot_summary.csv"


def db_mean(vals):
    return 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in vals) / len(vals))


def rnd2(x):
    """round half away from zero to two decimals of the printed decimal value (the rule of the manuscript tables)"""
    s = "%.6f" % x
    q = math.floor(abs(float(s)) * 100 + 0.5 + 1e-9) / 100.0
    return math.copysign(q, x)


def fmt(x):
    return "%.2f" % rnd2(x)


def read_csv(name):
    with open(REC / name, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


class Report:
    def __init__(self):
        self.fails, self.notes = [], []

    def check(self, ok, msg):
        if not ok:
            self.fails.append(msg)
        return ok

    def close(self, got, want, tol, msg):
        return self.check(abs(got - want) <= tol, "%s: %.6f vs %.6f (tol %g)" % (msg, got, want, tol))


def verify_recorded(rep):
    listing = HERE / "RECORDED.sha256"
    if not listing.is_file():
        rep.check(False, "RECORDED.sha256 missing")
        return
    n = 0
    for ln in listing.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        digest, name = ln.split(None, 1)
        f = HERE / name.strip()
        n += 1
        if not f.is_file():
            rep.check(False, "missing recorded file " + name.strip())
        else:
            rep.check(sha256_file(f) == digest.lower(), "SHA-256 differs: " + name.strip())
    print("RECORDED.sha256: %d files" % n)


def per_snr(row):
    return [float(row["nmse_db_%ddB" % s]) for s in SNRS]


def derive_status(summary, curves, source_time=None):
    queue = json.loads((HERE / "queue.json").read_text(encoding="utf-8-sig"))
    done = {r["run"]: r for r in summary}
    last_epoch = {}
    for r in curves:
        last_epoch[r["run"]] = max(last_epoch.get(r["run"], 0), int(r["epoch"]))
    expected, complete, incomplete, not_started = [], [], [], []
    seeds = {v: [] for v in VARIANT_OF.values()}
    for j in queue:
        v = VARIANT_OF[(j["model"], j["gate"])]
        expected.append(dict(run=j["name"], variant=v, seed=j["seed"]))
        if j["name"] in done:
            r = done[j["name"]]
            complete.append(dict(run=j["name"], variant=v, seed=j["seed"], epochs=int(r["epochs"]),
                                 train_finished_utc=r["train_finished_utc"], macro_nmse_db=float(r["macro_nmse_db"])))
            seeds[v].append(j["seed"])
        elif j["name"] in last_epoch:
            incomplete.append(dict(run=j["name"], variant=v, seed=j["seed"], epochs_logged_when_recorded=last_epoch[j["name"]], epochs=80))
        else:
            not_started.append(dict(run=j["name"], variant=v, seed=j["seed"]))
    return dict(schema="rgbrn.ablation.status/1",
                derived_from=["recorded/ablation_summary.csv", "recorded/ablation_training_curves.csv", "queue.json"],
                source_files_written_utc=source_time, expected_runs=expected, complete_runs=complete,
                incomplete_runs_training_when_recorded=incomplete, not_started_runs=not_started,
                seeds_complete_by_variant=seeds, all_expected_runs_complete=bool(not incomplete and not not_started))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headline", action="store_true", help="print the Markdown tables of the recorded state")
    ap.add_argument("--write-status", type=Path, default=None, help="write recorded/STATUS.json (maintainers; refuses to overwrite unless --force)")
    ap.add_argument("--source-time", default=None, help="UTC time at which the source CSV files were written (goes into STATUS.json)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    rep = Report()
    verify_recorded(rep)

    summary = read_csv("ablation_summary.csv")
    curves_rows = read_csv("ablation_per_snr_curves.csv")
    agg = read_csv("ablation_variant_aggregate.csv")
    stress = read_csv("ablation_phase_stress.csv")
    train_curves = read_csv("ablation_training_curves.csv")

    # 2. per run
    for r in summary:
        pv = per_snr(r)
        rep.close(db_mean(pv), float(r["macro_nmse_db"]), 2e-3, r["run"] + " macro")
        rep.close(db_mean(pv[5:]), float(r["high_snr_ge25_nmse_db"]), 2e-3, r["run"] + " >=25 dB")
        rep.check(int(r["epochs"]) == 80, r["run"] + ": epochs != 80")
        rep.check(int(r["params_total"]) == PARAMS, r["run"] + ": parameter count")
        rep.check(int(r["packed_bytes"]) == PACKED[r["model"]], r["run"] + ": packed bytes")
        rj = REC / "runs" / r["run"] / "result.json"
        if rep.check(rj.is_file(), "missing " + str(rj.relative_to(HERE))):
            res = json.loads(rj.read_text(encoding="utf-8"))
            rep.check(res["checkpoint_sha256"] == r["checkpoint_sha256"], r["run"] + ": checkpoint sha256 differs from result.json")
            rep.close(res["test_macro_nmse_db"], float(r["macro_nmse_db"]), 6e-5, r["run"] + " macro vs result.json")
    print("per run: %d runs recomputed (macro, >=25 dB, epochs, size)" % len(summary))

    # 3. curves
    by_run = {(r["variant"], r["seed"]): r for r in summary}
    for (variant, seed), r in by_run.items():
        rows = [c for c in curves_rows if c["variant"] == variant and c["seed"] == seed]
        rep.check(len(rows) == 9, "%s seed %s: %d curve rows" % (variant, seed, len(rows)))
        for c in rows:
            s = int(c["snr_db"])
            rep.close(float(c["nmse_db"]), float(r["nmse_db_%ddB" % s]), 1e-4, "%s seed %s curve at %d dB" % (variant, seed, s))
            rep.check(float(c["ci_low_db"]) <= float(c["nmse_db"]) <= float(c["ci_high_db"]), "%s seed %s: interval at %d dB" % (variant, seed, s))
    ref = {}
    for c in curves_rows:
        if c["variant"].startswith("reference_"):
            ref.setdefault(c["variant"], {})[int(c["snr_db"])] = float(c["nmse_db"])
    v3 = [ref["reference_V3_deployed_warmstart_chain"][s] for s in SNRS]
    ls = [ref["reference_LS_dual_LLTF"][s] for s in SNRS]
    rep.close(db_mean(v3), -22.566, 2e-3, "reference V3 macro (manuscript -22.57)")
    rep.close(db_mean(ls), -11.906, 2e-3, "reference LS macro (manuscript -11.91)")
    rep.close(db_mean(v3[5:]), -35.266, 2e-3, "reference V3 >=25 dB (Table II -35.27)")
    rep.close(v3[-1], -40.56, 6e-3, "reference V3 at 40 dB (Table II -40.56)")
    print("curves: %d (variant, seed) series; V3 macro %.3f dB, LS macro %.3f dB" % (len(by_run), db_mean(v3), db_mean(ls)))

    # 4. aggregate
    variants = sorted({r["variant"] for r in summary})
    rep.check(sorted(r["variant"] for r in agg) == variants, "aggregate variants differ from the summary")
    for g in agg:
        rs = sorted((r for r in summary if r["variant"] == g["variant"]), key=lambda r: int(r["seed"]))
        m = [float(r["macro_nmse_db"]) for r in rs]
        rep.check(int(g["n_seeds"]) == len(rs) and g["seeds"].split() == [r["seed"] for r in rs], g["variant"] + ": seeds / n differ")
        rep.close(st.mean(m), float(g["macro_nmse_db_mean"]), 1e-4, g["variant"] + " mean")
        if len(m) > 1:
            rep.close(st.stdev(m), float(g["macro_nmse_db_sd"]), 1e-4, g["variant"] + " SD")
        rep.close(min(m), float(g["macro_nmse_db_min"]), 1e-9, g["variant"] + " min")
        rep.close(max(m), float(g["macro_nmse_db_max"]), 1e-9, g["variant"] + " max")
        for s in SNRS:
            rep.close(st.mean(float(r["nmse_db_%ddB" % s]) for r in rs), float(g["nmse_db_%ddB_mean" % s]), 1e-4, "%s mean at %d dB" % (g["variant"], s))
    print("aggregate: %d variants recomputed" % len(agg))

    # 5. common-phase stress
    runs = {}
    for r in stress:
        runs.setdefault(r["run"], []).append(r)
    summary_by_run = {r["run"]: r for r in summary}
    ref_csv = HERE.parent / "gate_diag" / "results" / "phase_stress.csv"
    ref_tab = {}
    if ref_csv.is_file():
        for r in csv.DictReader(open(ref_csv, encoding="utf-8", newline="")):
            ref_tab[(float(r["phase_deg"]), r["method"])] = r
    for run, rows in runs.items():
        rep.check(len(rows) == 9, "%s: %d phase rows" % (run, len(rows)))
        rows.sort(key=lambda r: float(r["phase_deg"]))
        for r in rows:
            pv = [float(r["nmse_db_snr%d" % s]) for s in SNRS]
            rep.close(db_mean(pv), float(r["macro_nmse_db"]), 1e-6, "%s phase %s macro" % (run, r["phase_deg"]))
            rep.close(db_mean(pv[5:]), float(r["highsnr_ge25_db"]), 1e-6, "%s phase %s >=25 dB" % (run, r["phase_deg"]))
        if run in summary_by_run:
            rep.close(float(rows[0]["macro_nmse_db"]), float(summary_by_run[run]["macro_nmse_db"]), 5e-4, run + " phase 0 vs summary")
        if rows[0]["variant"] in ("binary_gated_pc", "fp32_gated_pc", "reference_V3_deployed_warmstart_chain"):
            rep.close(float(rows[-1]["gate_mean"]), float(rows[0]["gate_mean"]), 1e-6, run + " PC gate under rotation")
        if ref_tab and run in ("_v3", "_ls"):
            method = "RG-BRN V3 (deployed PC gate)" if run == "_v3" else "LS (pair average)"
            for r in rows:
                t = ref_tab[(float(r["phase_deg"]), method)]
                rep.close(float(r["macro_nmse_db"]), float(t["macro_nmse_db"]), 1e-3, "%s phase %s vs gate_diag" % (run, r["phase_deg"]))
    print("phase stress: %d series (macro and >=25 dB recomputed%s)" % (len(runs), "; V3 and LS equal to 6_experiments/gate_diag" if ref_tab else ""))

    # 6. Table II
    stress_at = {(r["run"], int(float(r["phase_deg"]))): r for r in stress}
    af = {}
    if AF_SUMMARY.is_file():
        with open(AF_SUMMARY, encoding="utf-8", newline="") as fh:
            af = {r["run"]: float(r["af_macro_db"]) for r in csv.DictReader(fh)}
    else:
        rep.check(False, "../ablation_af/recorded/af_zero_shot_summary.csv missing (A-F column of Table II)")
    columns = ("TGn-B macro", "40 dB", "60 degrees", "zero-shot A-F")
    mean, spread = {}, []
    for v in ("binary_gated_pc", "fp32_gated_pc", "binary_nogate", "binary_l2gate"):
        rs = sorted((r for r in summary if r["variant"] == v), key=lambda r: int(r["seed"]))
        vals = [[float(r["macro_nmse_db"]) for r in rs], [float(r["nmse_db_40dB"]) for r in rs],
                [float(stress_at[(r["run"], 60)]["macro_nmse_db"]) for r in rs], [af.get(r["run"], float("nan")) for r in rs]]
        mean[v] = [st.mean(x) for x in vals]
        spread += [(st.stdev(x), v, c) for x, c in zip(vals, columns) if len(x) > 1]
        kib = int(rs[0]["packed_bytes"]) / 1024.0
        cells = (len(rs),) + tuple(fmt(x) for x in mean[v]) + ("%.2f" % kib if kib < 100 else "%.1f" % kib,)
        rep.check(cells == TABLE_II[v], "Table II row %s: %s, printed %s" % (v, cells, TABLE_II[v]))
        print("Table II row %-16s n=%d  macro %s  40 dB %s  60 deg %s  A-F %s  %s KiB" % ((v,) + cells))
    dep_af = af.get("_v3", float("nan"))
    mean["deployed"] = [db_mean(v3), v3[-1], float(stress_at[("_v3", 60)]["macro_nmse_db"]), dep_af]
    cells = (1,) + tuple(fmt(x) for x in mean["deployed"]) + ("61.34",)
    rep.check(cells == TABLE_II["deployed"], "Table II deployed row: %s, printed %s" % (cells, TABLE_II["deployed"]))
    print("Table II row %-16s n=%d  macro %s  40 dB %s  60 deg %s  A-F %s  %s KiB" % (("deployed",) + cells))
    sd, who, col = max(spread)
    rep.check(("%.2f" % sd, who, col) == ("0.62", "fp32_gated_pc", "60 degrees"),
              "largest seed SD %.3f dB (%s, %s); table note: 0.62 dB, FP32 twin, 60 degrees" % (sd, who, col))
    print("largest standard deviation over seeds: %.2f dB (%s, %s)" % (sd, who, col))

    # 7. Sec. VI-B
    def at60(v, snr):
        rs = [r["run"] for r in summary if r["variant"] == v]
        return st.mean(float(stress_at[(x, 60)]["nmse_db_snr%d" % snr]) for x in rs)

    ref, fp, ng, l2 = (mean[k] for k in ("binary_gated_pc", "fp32_gated_pc", "binary_nogate", "binary_l2gate"))
    params = {r["variant"]: int(r["packed_bytes"]) for r in summary}
    claims = [("gate gain at 40 dB on TGn-B", ng[1] - ref[1], "5.1", 1),
              ("gate lead on A-F zero-shot", ng[3] - ref[3], "1.9", 1),
              ("phase-consistent over L2 proxy, 60 degrees macro", l2[2] - ref[2], "0.88", 2),
              ("phase-consistent over L2 proxy, 60 degrees at 40 dB", at60("binary_l2gate", 40) - at60("binary_gated_pc", 40), "13.0", 1),
              ("1-bit over FP32 twin, 60 degrees macro", fp[2] - ref[2], "2.2", 1),
              ("TGn-B macro NMSE given up against the FP32 twin", ref[0] - fp[0], "0.51", 2),
              ("packed-size ratio FP32 / 1-bit", params["fp32_gated_pc"] / params["binary_gated_pc"], "11.6", 1)]
    for name, got, printed, digits in claims:
        rep.check("%.*f" % (digits, got) == printed, "%s: %.4f, printed %s" % (name, got, printed))
        print("Sec. VI-B  %-52s %.3f (printed %s)" % (name, got, printed))
    rep.check(("%.2f" % at60("binary_gated_pc", 40), "%.2f" % at60("binary_l2gate", 40)) == ("-39.10", "-26.13"),
              "40 dB values at 60 degrees: %.3f / %.3f (printed -39.10 / -26.13)" % (at60("binary_gated_pc", 40), at60("binary_l2gate", 40)))
    rep.check(abs(ref[0] - l2[0]) < 0.05, "proxies equal at 0 degrees")

    print("seed spread (mean +/- SD, n - 1; macro / >= 25 dB / 40 dB):")
    table = {}
    for v in ("binary_gated_pc", "fp32_gated_pc", "binary_nogate", "binary_l2gate"):
        rs = [r for r in summary if r["variant"] == v]
        if not rs:
            table[v] = None
            continue
        cols = []
        for key in ("macro_nmse_db", "high_snr_ge25_nmse_db", "nmse_db_40dB"):
            vals = [float(r[key]) for r in rs]
            m = st.mean(vals)
            cols.append(fmt(m) if len(vals) == 1 else "%s +/- %.2f" % (fmt(m), abs(rnd2(st.stdev(vals)))))
        table[v] = (cols, sorted(int(r["seed"]) for r in rs))
        print("  %-16s seeds %s: %s" % (v, table[v][1], " / ".join(cols)))

    status = derive_status(summary, train_curves, a.source_time)
    print("status: complete %s; training when recorded %s; not started %s" % (
        [c["run"] for c in status["complete_runs"]], [c["run"] + "@%d" % c["epochs_logged_when_recorded"] for c in status["incomplete_runs_training_when_recorded"]],
        [c["run"] for c in status["not_started_runs"]]))
    if a.write_status is not None:
        if a.write_status.exists() and not a.force:
            rep.check(False, "refusing to overwrite " + str(a.write_status))
        else:
            a.write_status.write_bytes((json.dumps(status, indent=1) + "\n").encode("utf-8"))
            print("wrote", a.write_status)
    if a.headline:
        print("\n| variant | seeds | macro NMSE (dB) | >=25 dB | 40 dB | packed bytes |\n|---|---|---|---|---|---|")
        for v, t in table.items():
            if t is not None:
                rs = [r for r in summary if r["variant"] == v]
                print("| %s | %s | %s | %s | %s | %s |" % (LABEL[v], " ".join(str(s) for s in t[1]), t[0][0], t[0][1], t[0][2], rs[0]["packed_bytes"]))
    if rep.fails:
        print("FAIL")
        for f in rep.fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
