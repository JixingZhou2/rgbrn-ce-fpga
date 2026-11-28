#!/usr/bin/env python3
"""CPU check of the recorded A-F training seeds (about 1 s, standard library only).

Recorded results: the four trainings of seeds 12 and 13 of the two A-F arms (`b_only_control`: TGn-B split, `mixed_af`: mixed
A-F split), with the recipe of the campaign run of seed 11 (`../tgn_af/runs/<arm>/`), their VALIDATION NMSE of the selected epoch
(the selection criterion, 6,912 pairs), and the A-F TEST-set evaluation of seeds 11, 12, 13 (`recorded/af_test/`), whose seed
means, SDs and the Sec. VI-G statement "A-F macro SD at most 0.05 dB" are checked.

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. Per run: status completed, 40 epochs, seed equal to the run name, selected epoch = argmin of the per-epoch validation NMSE,
     dB value = 10 log10 of the linear value, the nine per-SNR values (and, for the mixed arm, the six per-profile values) average to the
     overall value (balanced splits, relative tolerance 1e-9), the selected value is better than the warm start's.
  3. The recipe (`training_config`, model, loss, optimiser, scheduler, source hashes, data hashes, warm start) equals the one of seed 11
     except for the seed and the paths.
  4. `recorded/logs/progress.jsonl`: every run started and ended with return code 0; wall time at least the committed epoch seconds.
  5. The table of validation NMSE by arm and seed (seed 11 read from ../tgn_af/runs) with mean and SD (n - 1).

    python -B 6_experiments/seeds/check_seed_runs.py
    python -B 6_experiments/seeds/check_seed_runs.py --write-table recorded/training_runs.csv        # maintainers: derived table
Exit status 0 = every check passed, 1 = a check failed.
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
TGN_AF = HERE.parent / "tgn_af" / "runs"
ARMS = {"b_only_control": "Model-B control (TGn-B split)", "mixed_af": "mixed A-F split"}
SEEDS_NEW = (12, 13)
SNRS = ["0", "5", "10", "15", "20", "25", "30", "35", "40"]
PATH_KEYS = {"train", "val", "out", "seed"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Report:
    def __init__(self):
        self.fails = []

    def check(self, ok, msg):
        if not ok:
            self.fails.append(msg)
        return ok


def verify_recorded(rep):
    listing = HERE / "RECORDED.sha256"
    if not listing.is_file():
        rep.check(False, "RECORDED.sha256 missing")
        return
    n = 0
    for ln in listing.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            digest, name = ln.split(None, 1)
            f = HERE / name.strip()
            n += 1
            if not f.is_file():
                rep.check(False, "missing recorded file " + name.strip())
            else:
                rep.check(sha256_file(f) == digest.lower(), "SHA-256 differs: " + name.strip())
    print("RECORDED.sha256: %d files" % n)


def rel_close(a, b, tol=1e-9):
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-300)


def check_run(rep, name, run_dir, seed, arm, ref_cfg):
    s = load(run_dir / "summary.json")
    hist = load(run_dir / "history.json")
    cfg = load(run_dir / "run_config.json")
    rep.check(s["status"] == "completed" and int(s["epochs"]) == 40 and len(hist) == 40, name + ": not a completed 40-epoch run")
    rep.check(int(cfg["training_config"]["seed"]) == seed, name + ": seed in run_config")
    bv = s["best_validation"]
    rep.check(rel_close(10 * math.log10(s["best_linear_nmse"]), bv["linear_mean_nmse_db"], 1e-12), name + ": dB value")
    rep.check(rel_close(bv["mean_linear_nmse"], s["best_linear_nmse"]), name + ": best_linear_nmse")
    vals = [h["validation"]["mean_linear_nmse"] for h in hist]
    rep.check(vals.index(min(vals)) + 1 == int(s["best_epoch"]), name + ": selected epoch is not the argmin of the validation curve")
    rep.check(rel_close(vals[int(s["best_epoch"]) - 1], s["best_linear_nmse"]), name + ": history value at the selected epoch")
    snr_mean = sum(bv["by_snr"][k]["mean_linear_nmse"] for k in SNRS) / len(SNRS)
    rep.check(rel_close(snr_mean, bv["mean_linear_nmse"]), name + ": per-SNR values do not average to the overall value")
    prof = bv["by_profile"]
    rep.check(len(prof) == (6 if arm == "mixed_af" else 1), name + ": profile count")
    rep.check(rel_close(sum(p["mean_linear_nmse"] for p in prof.values()) / len(prof), bv["mean_linear_nmse"]), name + ": per-profile values do not average to the overall value")
    rep.check(bv["linear_mean_nmse_db"] < s["baseline_validation"]["linear_mean_nmse_db"], name + ": not better than the warm start")
    # recipe equals the one of seed 11 except seed and paths
    tc, rc = cfg["training_config"], ref_cfg["training_config"]
    diff = {k for k in set(tc) | set(rc) if k not in PATH_KEYS and tc.get(k) != rc.get(k)}
    rep.check(not diff, "%s: training_config differs from seed 11 in %s" % (name, sorted(diff)))
    for k in ("model_config", "initialization", "loss", "optimizer", "scheduler", "selection_metric", "source_sha256", "training_domain"):
        rep.check(cfg.get(k) == ref_cfg.get(k), "%s: %s differs from seed 11" % (name, k))
    for part in ("train", "validation", "pretrained"):
        rep.check(cfg["data"][part]["sha256"] == ref_cfg["data"][part]["sha256"], "%s: data hash of %s differs from seed 11" % (name, part))
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write-table", type=Path, default=None, help="write the derived table (refuses to overwrite)")
    a = ap.parse_args(argv)
    rep = Report()
    verify_recorded(rep)
    table, per_profile = [], {}
    for arm in ARMS:
        ref_dir = TGN_AF / arm
        ref_cfg = load(ref_dir / "run_config.json")
        s11 = load(ref_dir / "summary.json")
        rows = [(11, s11, "6_experiments/tgn_af/runs/%s" % arm)]
        for seed in SEEDS_NEW:
            name = "%s_s%d" % (arm, seed)
            rows.append((seed, check_run(rep, name, REC / "runs" / name, seed, arm, ref_cfg), "6_experiments/seeds/recorded/runs/%s" % name))
        for seed, s, src in rows:
            bv, bl = s["best_validation"], s["baseline_validation"]
            table.append(dict(arm=arm, seed=seed, source=src, best_epoch=s["best_epoch"], validation_nmse_db=bv["linear_mean_nmse_db"],
                              warm_start_validation_nmse_db=bl["linear_mean_nmse_db"], validation_high_snr_ge25_db=bv["high_snr"]["linear_mean_nmse_db"],
                              checkpoint_sha256=s["checkpoint_sha256"], train_elapsed_seconds=s["elapsed_seconds"],
                              started_at=s["started_at"], finished_at=s["finished_at"]))
            for p, v in bv["by_profile"].items():
                per_profile.setdefault((arm, p), {})[seed] = v["linear_mean_nmse_db"]
    # progress log
    events = [json.loads(ln) for ln in (REC / "logs" / "progress.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    for arm in ARMS:
        for seed in SEEDS_NEW:
            name = "%s_s%d" % (arm, seed)
            st_ = [e for e in events if e.get("run") == name and e["event"] == "start"]
            en = [e for e in events if e.get("run") == name and e["event"] == "end"]
            if rep.check(len(st_) == 1 and len(en) == 1, name + ": start/end events in progress.jsonl"):
                rep.check(en[0]["returncode"] == 0, name + ": return code")
                elapsed = next(t["train_elapsed_seconds"] for t in table if t["arm"] == arm and t["seed"] == seed)
                rep.check(en[0]["wall_seconds"] >= elapsed - 1.0, name + ": wall time shorter than the committed epoch seconds")
    rep.check(any(e["event"] == "all_done" for e in events), "progress.jsonl has no all_done event")

    print("validation NMSE (dB) of the selected epoch, 6,912 validation pairs (seed 11: ../tgn_af/runs; seeds 12, 13: recorded/runs)")
    for arm, label in ARMS.items():
        sel = [t for t in table if t["arm"] == arm]
        v = [t["validation_nmse_db"] for t in sel]
        print("  %-15s %s | mean %.4f dB, SD (n - 1) %.4f dB, range %.4f ... %.4f dB" % (
            arm, "; ".join("seed %d: %.4f (epoch %d)" % (t["seed"], t["validation_nmse_db"], t["best_epoch"]) for t in sel), st.mean(v), st.stdev(v), min(v), max(v)))
    for (arm, p), d in sorted(per_profile.items()):
        if arm == "mixed_af":
            v = [d[k] for k in sorted(d)]
            print("  mixed_af validation, profile %-6s %s | mean %.3f dB, SD %.3f dB" % (p, ", ".join("%.3f" % x for x in v), st.mean(v), st.stdev(v)))

    # test-set slot
    tst = REC / "af_test"
    if tst.is_dir() and (tst / "per_seed_table.csv").is_file():
        per = list(csv.DictReader(open(tst / "per_seed_table.csv", encoding="utf-8", newline="")))
        summ = list(csv.DictReader(open(tst / "seed_summary.csv", encoding="utf-8", newline="")))
        for r in summ:
            xs = [float(p["macro_nmse_db"]) for p in per if p["arm"] == r["arm"] and p["profile"] == r["profile"]]
            rep.check(int(r["n_seeds"]) == len(xs), "af_test %s %s: n_seeds" % (r["arm"], r["profile"]))
            rep.check(abs(st.mean(xs) - float(r["macro_mean_db"])) < 1e-9, "af_test %s %s: mean" % (r["arm"], r["profile"]))
            if len(xs) > 1:
                rep.check(abs(st.stdev(xs) - float(r["macro_std_db"])) < 1e-9, "af_test %s %s: SD" % (r["arm"], r["profile"]))
        print("A-F TEST evaluation of the seeds: %d summary rows recomputed from recorded/af_test/per_seed_table.csv" % len(summ))
        # Sec. VI-G: the printed A-F numbers are those of the first of three final-stage seeds; A-F macro SD at most 0.05 dB
        printed = {"B-only control": "-17.58", "Mixed A-F": "-19.97"}
        for r in summ:
            if r["profile"] == "A-F":
                sd = float(r["macro_std_db"])
                first = next(float(p["macro_nmse_db"]) for p in per if p["arm"] == r["arm"] and p["profile"] == "A-F" and p["seed"] == "11")
                rep.check(sd <= 0.05, "%s: A-F macro SD %.4f dB exceeds the printed bound 0.05" % (r["arm"], sd))
                rep.check("%.2f" % first == printed[r["arm"]], "%s: seed 11 A-F macro %.4f (printed %s)" % (r["arm"], first, printed[r["arm"]]))
                print("  %-15s A-F macro: seed 11 %.3f dB (printed %s), mean %.3f dB, SD %.4f dB over seeds %s"
                      % (r["arm"], first, printed[r["arm"]], float(r["macro_mean_db"]), sd, r["seeds"]))
    else:
        print("A-F TEST evaluation of seeds 12 and 13: not recorded yet (recorded/af_test/ absent); no test-set number exists for these seeds")

    if a.write_table is not None:
        if a.write_table.exists():
            rep.check(False, "refusing to overwrite " + str(a.write_table))
        else:
            with open(a.write_table, "w", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(table[0]), lineterminator="\n")
                w.writeheader()
                w.writerows(table)
            print("wrote", a.write_table)
    if rep.fails:
        print("FAIL")
        for f in rep.fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
