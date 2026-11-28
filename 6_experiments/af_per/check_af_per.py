#!/usr/bin/env python3
"""CPU check of the recorded TGn A-F C++ system-PER pilot (about 1 s; standard library only, numpy optional for step 6; no Vivado, no simulation).

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. Every per-job result (results/main1, main2: 20 files): packets = number of per-packet records, errors = number of failed
     records, no ADC-clipped component, window-guard counters rejects 0 and unknowns 0, stimulus SHA-256 equal to the one in plans/<plan>_cases.json,
     the methods of one stimulus share it.
  3. The analysis scripts are re-run on the recorded per-packet records into a scratch directory (summarize.py, pooled.py, make_analysis.py,
     failure_report.py) and their outputs are compared with the recorded summary.csv, paired.csv, snr_gain_DERIVED.csv, pooled_paired.csv,
     alignment_nmse_per.csv, analysis_tables.md, failure_reasons.csv, jobs.csv (text equality, line ends normalised).
  4. Headline counts of the README, recomputed from summary.csv / pooled_paired.csv: F 12 and 15 dB, D 12 and 15 dB per method, the pooled F waterfall
     (mixed 11, TGn-B weights 15, LS 15 errors of 50 paired packets; exact sign test mixed against TGn-B weights p = 0.2188), 400 packet simulations in 20 jobs.
  5. assets/independence.json: all_passed, and for every profile disjoint seeds and no exact FIR shared between the TEST split and train / validation.
  6. With numpy available: the seeded channel permutation of scripts/af_stimuli.py reproduces the first five main channel indices recorded for the six profiles and the
     channel of every one of the 400 recorded packets (channel id = first TEST seed of the bank + permuted bank index).

    python -B 6_experiments/af_per/check_af_per.py
Exit status 0 = every check passed, 1 = a check failed.  The plot (plot_per.py, needs matplotlib) and the stimulus / receiver steps are not part of the check.
"""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"
PLANS = ("main1", "main2")
fails = []


def check(ok, msg):
    if not ok:
        fails.append(msg)
    return ok


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def text(path):
    return Path(path).read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def run(args):
    r = subprocess.run([sys.executable, "-B", *[str(a) for a in args]], capture_output=True, text=True, cwd=str(HERE))
    check(r.returncode == 0, "%s failed: %s" % (Path(args[0]).name, (r.stderr or r.stdout).strip()[-300:]))
    return r


def main():
    # 1. recorded files
    listing = HERE / "RECORDED.sha256"
    n = 0
    if check(listing.is_file(), "RECORDED.sha256 missing"):
        for ln in listing.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                digest, name = ln.split(None, 1)
                f = HERE / name.strip()
                n += 1
                if check(f.is_file(), "missing recorded file " + name.strip()):
                    check(sha256_file(f) == digest.lower(), "SHA-256 differs: " + name.strip())
    print("RECORDED.sha256: %d files" % n)

    # 2. per-job consistency
    cases = {}
    for plan in PLANS:
        for c in json.loads((HERE / "plans" / (plan + "_cases.json")).read_text(encoding="utf-8")):
            cases[c["case_id"]] = c
    jobs = []
    for plan in PLANS:
        for f in sorted((HERE / "results" / plan).glob("*.json")):
            r = json.loads(f.read_text(encoding="utf-8"))
            jobs.append((plan, r))
            pk = r["per_packet"]
            check(r["status"] == "completed", f.name + ": status")
            check(r["packets"] == len(pk), f.name + ": packets != records")
            check(r["errors"] == sum(1 for p in pk if not p["success"]), f.name + ": errors != failed records")
            check(r["clipped"] == 0, f.name + ": clipped components")
            g = r["guard"] or {}
            check(g.get("rejects") == "0" and g.get("unknowns") == "0", f.name + ": window-guard counters %s" % g)
            c = cases.get(r["case_id"])
            if check(c is not None, f.name + ": case missing in the plan"):
                check(c["stimulus_sha256"] == r["stimulus_sha256"], f.name + ": stimulus sha256 differs from the case list")
    main_jobs = [r for plan, r in jobs]
    sims = sum(r["packets"] for r in main_jobs)
    check(len(main_jobs) == 20 and sims == 400, "main jobs %d, packet simulations %d (README: 20 and 400)" % (len(main_jobs), sims))
    print("per-job: %d result files (%d packet simulations)" % (len(main_jobs), sims))

    # 3. re-run the analysis scripts
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "summary"
        run([SCRIPTS / "summarize.py", "--plans", "main1", "main2", "--out", out])
        run([SCRIPTS / "pooled.py", "--out", out])
        run([SCRIPTS / "make_analysis.py", "--out", out, "--summary-dir", out])
        run([SCRIPTS / "failure_report.py", "main1", "main2", "--out", out])
        same = 0
        for name in ("summary.csv", "paired.csv", "snr_gain_DERIVED.csv", "pooled_paired.csv", "alignment_nmse_per.csv", "analysis_tables.md",
                     "failure_reasons.csv", "jobs.csv"):
            f = out / name
            if check(f.is_file(), "not produced: " + name):
                if check(text(f) == text(HERE / name), "recomputed %s differs from the recorded file" % name):
                    same += 1
        print("analysis scripts re-run: %d of 8 outputs identical to the recorded files" % same)

    # 4. headline counts
    S = {(r["profile"], int(r["snr_db"]), r["method"]): r for r in csv.DictReader(open(HERE / "summary.csv", encoding="utf-8", newline=""))}
    want = {("F", 12, "original"): (25, 11), ("F", 12, "ls"): (25, 13), ("F", 12, "v3"): (25, 12), ("F", 12, "mixed"): (25, 10),
            ("F", 15, "original"): (15, 3), ("F", 15, "ls"): (25, 2), ("F", 15, "v3"): (25, 3), ("F", 15, "mixed"): (25, 1),
            ("F", 18, "ls"): (15, 1), ("F", 18, "v3"): (15, 1), ("F", 18, "mixed"): (15, 1),
            ("F", 21, "ls"): (15, 0), ("F", 21, "v3"): (15, 1), ("F", 21, "mixed"): (15, 1),
            ("D", 12, "ls"): (25, 10), ("D", 12, "v3"): (25, 7), ("D", 12, "mixed"): (25, 7),
            ("D", 15, "ls"): (15, 2), ("D", 15, "v3"): (15, 1), ("D", 15, "mixed"): (15, 1)}
    for k, (pk, er) in want.items():
        r = S.get(k)
        check(r is not None and int(r["packets"]) == pk and int(r["errors"]) == er, "summary cell %s: %s vs %d/%d" % (k, None if r is None else (r["errors"], r["packets"]), er, pk))
    P = {(r["group"], r["method_a"], r["method_b"]): r for r in csv.DictReader(open(HERE / "pooled_paired.csv", encoding="utf-8", newline=""))}
    g = P[("F 12+15 dB (waterfall)", "mixed", "v3")]
    check(int(g["packets_common"]) == 50 and int(g["errors_a"]) == 11 and int(g["errors_b"]) == 15 and abs(float(g["sign_test_p"]) - 0.2188) < 5e-5,
          "pooled F waterfall mixed vs TGn-B weights: %s" % dict(g))
    g = P[("F 12+15 dB (waterfall)", "v3", "ls")]
    check(int(g["errors_a"]) == 15 and int(g["errors_b"]) == 15, "pooled F waterfall TGn-B weights vs LS")
    print("headline counts: %d summary cells and the pooled F waterfall (11 / 15 / 15 errors of 50 paired packets) recomputed" % len(want))

    # 5. independence evidence
    ind = json.loads((HERE / "assets" / "independence.json").read_text(encoding="utf-8"))
    check(ind["all_passed"] is True, "independence.json: all_passed")
    for p, v in ind["profiles"].items():
        check(v["seeds_disjoint"] and v["exact_fir_overlap_test_train"] == 0 and v["exact_fir_overlap_test_val"] == 0 and v["main_pilot_channels_disjoint"],
              "independence.json profile " + p)
    print("independence evidence: %d profiles, all_passed = %s" % (len(ind["profiles"]), ind["all_passed"]))

    # 6. the seeded channel permutation of the stimulus generator (needs numpy; skipped without it)
    try:
        sys.path.insert(0, str(SCRIPTS))
        import af_stimuli as S
    except ImportError as exc:
        print("channel permutation check skipped (%s)" % exc)
    else:
        good = [p for p in S.PROFILES if [int(i) for i in S.channel_order(p)[:5]] == ind["profiles"][p]["first5_main_bank_indices"]]
        check(len(good) == len(S.PROFILES), "af_stimuli.channel_order differs from first5_main_bank_indices of independence.json for %s"
              % sorted(set(S.PROFILES) - set(good)))
        # every recorded packet uses the channel the permutation assigns to its packet index (channel id = first test seed of the bank + bank index)
        start = {p: ind["profiles"][p]["test_seed_range"][0] for p in S.PROFILES}
        orders = {p: S.channel_order(p) for p in S.PROFILES}
        bad = tot = 0
        for _plan, r in jobs:
            for p in r["per_packet"]:
                idx = int(p["packet_id"].split(":")[1].split("@")[0])
                tot += 1
                bad += p["channel_id"] != "tgn_%s:test:%d" % (r["profile"].lower(), start[r["profile"]] + int(orders[r["profile"]][idx]))
        check(bad == 0, "%d of %d recorded packets use another channel than the seeded permutation assigns" % (bad, tot))
        print("stimulus generator: the seeded channel permutation of %d profiles reproduces the recorded first five channel indices and the channel of all %d recorded packets" % (len(good), tot))

    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
