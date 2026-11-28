#!/usr/bin/env python3
"""CPU check of the recorded board campaign on TGn A-F (about 15 s, standard library only; no Vivado, no board).

Nothing here touches hardware.  It re-derives the analysis from the recorded per-batch / per-packet CSV files of the eight board sessions:

  1. RECORDED.sha256: every recorded file has the listed SHA-256.
  2. The sessions: the SHA-256 of the two bitstreams and of the probe file in every summary.json equals the recorded value; stage S campaigns report
     5 batches with 9 packets (the same slot 18 of profile B in both bitstreams), every other batch PKTS = 10; stage M and sanity sessions PASS; UNDERFLOW 0, DROPS 0.
  3. The sanity replays (sanity_check.py on raw/*_sanity_*): per-batch FCS_OK equal to the earlier TGn-B campaigns, per-packet flags of V3 equal (40 / 40).
  4. The mechanical selection rule (select_points.py on the two screening sessions) reproduces the recorded screening table and selected_points, and the
     selected points are exactly the points of plans/stageM_cases.json (24 points x 20 batches = 480 batches per bitstream).  With numpy available, the seeded channel
     permutation of ../af_per/scripts/af_stimuli.py assigns the planned channel to all 7,680 packets of the two case lists.
  5. analyze_af2.py for stage S and stage M and compare_campaign1.py are re-run into a scratch directory; every recorded file of analysis/ (S_*, M_*, analysis_*.json,
     replay_vs_campaign1.*) must be identical to the re-run (text equality, line ends normalised; selected_points.json without its source-path field).
  6. Headline numbers of the manuscript (Sec. VI-G) and of the README, recomputed from the re-run: 24 main points, 4,800 packets per bitstream, 2,207 (V3) and
     1,909 (mixture) errors (-13.5 %), 120 packets decoded only by V3 and 418 only by the mixture (exact McNemar p = 1.31e-39), per-profile changes F -33.8 %, E -16.7 %,
     D -7.6 %, A -4.6 %, B +5.1 %, C -2.4 %, eight Holm-significant points all in favour of the mixture; the 920 replayed packets of campaign 1 differ in 0 outcomes.
  7. The pilot (campaign 1, pilot_campaign1/): 1,400 packets of the seven primary points: 484 (V3) and 395 (mixture) errors, 24 / 113 discordant packets, exact p = 5.25e-15.

    python -B 6_experiments/board_af2/check_board_af2.py
Exit status 0 = every check passed, 1 = a check failed.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"
V3_BIT = "B355228FCE9F7C441D0B2ADFA0916A6A5A4A85B7004B35D5E5BBFCC042AEA8C1"
MIXED_BIT = "7BD2762D0AA2FC540FB31DB0FD65ACDBBFAE4084A8D859043EAF5D41AB845E44"
LTX = "94E904718AAF44B4B1B26AF2E4844BB0F5D2D3ACC40E6A9D3A8A89B8619837DF"
SESSIONS = {"S_sanity_v3": V3_BIT, "S_campaign_v3": V3_BIT, "S_sanity_mixed": MIXED_BIT, "S_campaign_mixed": MIXED_BIT,
            "M_sanity_v3": V3_BIT, "M_campaign_v3": V3_BIT, "M_sanity_mixed": MIXED_BIT, "M_campaign_mixed": MIXED_BIT}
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
    check(r.returncode == 0, "%s failed: %s" % (Path(str(args[0])).name, (r.stderr or r.stdout).strip()[-300:]))
    return r


def rows(path):
    return list(csv.DictReader(open(path, encoding="utf-8", newline="")))


def mcnemar(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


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

    # 2. sessions
    for s, bit in SESSIONS.items():
        j = json.loads((HERE / "raw" / s / "summary.json").read_text(encoding="utf-8"))
        check(j["bitstream_sha256"].upper() == bit and j["ltx_sha256"].upper() == LTX, s + ": bitstream / probe file hash")
        b = rows(HERE / "raw" / s / "board_per_batches.csv")
        check(all(int(r["underflow"]) == 0 and int(r["drops"]) == 0 for r in b), s + ": UNDERFLOW / DROPS")
        short = [r for r in b if int(r["packets"]) != 10]
        if s == "S_campaign_v3" or s == "S_campaign_mixed":
            check(len(short) == 5 and all(int(r["packets"]) == 9 for r in short) and all(r["point"].startswith("B_") for r in short), s + ": the five 9-packet batches of profile B")
            check(j["status"] == "FAIL" and int(j["csv_rows"]) == 288, s + ": status %s rows %s" % (j["status"], j["csv_rows"]))
        else:
            check(not short and j["status"] == "PASS", s + ": status %s, short batches %d" % (j["status"], len(short)))
    print("sessions: 8 sessions, bitstream hashes, counters")

    with tempfile.TemporaryDirectory() as td:
        T = Path(td)
        an = T / "analysis"
        # 3. sanity replays
        for s in SESSIONS:
            if "_sanity_" in s:
                weights = "v3" if s.endswith("v3") else "mixed"
                run([SCRIPTS / "sanity_check.py", HERE / "raw" / s, weights, "--out", T / (s + ".json")])
                new = json.loads((T / (s + ".json")).read_text(encoding="utf-8"))
                old = json.loads((HERE / "raw" / s / "sanity_check.json").read_text(encoding="utf-8"))
                check(new["all_match"] is True and new["batches"] == old["batches"] and new["packet_level"] == old["packet_level"], s + ": sanity replay")
        print("sanity replays: 4 sessions equal to the earlier campaigns (V3: per batch and per packet)")
        # 4. selection rule
        run([SCRIPTS / "select_points.py", HERE / "raw" / "S_campaign_v3", HERE / "raw" / "S_campaign_mixed", "--out", an])
        for name in ("screening_by_point.csv", "selected_points.csv"):
            check(text(an / name) == text(HERE / "analysis" / name), "re-run %s differs from the recorded file" % name)
        sel_new = json.loads((an / "selected_points.json").read_text(encoding="utf-8"))
        sel_old = json.loads((HERE / "analysis" / "selected_points.json").read_text(encoding="utf-8"))
        sel_new.pop("screening_runs", None)
        sel_old.pop("screening_runs", None)
        check(sel_new == sel_old, "re-run selected_points.json differs from the recorded file")
        planM = json.loads((HERE / "plans" / "stageM_cases.json").read_text(encoding="utf-8"))
        chosen = sorted("%s_m%d_snr%g" % (g["profile"], g["mcs"], s) for g in sel_new["groups"] for s in g["main_snr_db"])
        check(chosen == sorted(planM["point_list"]) and len(chosen) == 24 and planM["total_batches"] == 480, "selected points differ from the stage M case list")
        planS = json.loads((HERE / "plans" / "stageS_cases.json").read_text(encoding="utf-8"))
        check(planS["total_batches"] == 288 and len(planS["point_list"]) == 72, "stage S case list")
        print("selection rule: %d main points reproduced; stage S %d batches, stage M %d batches" % (len(chosen), planS["total_batches"], planM["total_batches"]))
        # 4b. the channel of every planned packet is the one the seeded permutation of the stimulus generator assigns (numpy; skipped without it)
        try:
            sys.path.insert(0, str(HERE.parent / "af_per" / "scripts"))
            import af_stimuli as S
        except ImportError as exc:
            print("channel permutation check skipped (%s)" % exc)
        else:
            ind = json.loads((HERE.parent / "af_per" / "assets" / "independence.json").read_text(encoding="utf-8"))
            start = {p: ind["profiles"][p]["test_seed_range"][0] for p in S.PROFILES}
            orders = {p: S.channel_order(p) for p in S.PROFILES}
            bad = tot = 0
            for plan in (planS, planM):
                for c in plan["cases"]:
                    for pid, cid in zip(c["packet_ids"], c["channel_ids"]):
                        idx = int(pid.split(":")[1].split("@")[0])
                        tot += 1
                        bad += cid != "tgn_%s:test:%d" % (c["profile"].lower(), start[c["profile"]] + int(orders[c["profile"]][idx]))
            check(bad == 0 and tot == 7680, "%d of %d planned packets use another channel than the seeded permutation assigns" % (bad, tot))
            print("stimulus generator: the seeded channel permutation assigns the planned channel to all %d packets of both case lists" % tot)
        # 5. analysis
        run([SCRIPTS / "analyze_af2.py", "S", HERE / "raw" / "S_campaign_v3", HERE / "raw" / "S_campaign_mixed", "--root", HERE, "--out", an])
        run([SCRIPTS / "analyze_af2.py", "M", HERE / "raw" / "M_campaign_v3", HERE / "raw" / "M_campaign_mixed", "--root", HERE, "--out", an])
        run([SCRIPTS / "compare_campaign1.py", "--analysis", an, "--out", an])
        same = 0
        recorded = sorted(p.name for p in (HERE / "analysis").iterdir() if p.is_file())
        for name in recorded:
            if name in ("screening_by_point.csv", "selected_points.csv", "selected_points.json"):
                continue
            f = an / name
            if check(f.is_file(), "not produced by the re-run: " + name):
                if check(text(f) == text(HERE / "analysis" / name), "re-run %s differs from the recorded file" % name):
                    same += 1
        print("analysis re-run: %d recorded analysis files identical to the re-run (plus the three selection files)" % same)

        # 6. headline numbers
        pooled = {(r["scope"], r.get("profile", "")): r for r in rows(an / "M_pooled_overall.csv")}
        allm = pooled[("all main points", "")]
        check(int(allm["points"]) == 24 and int(allm["packets"]) == 4800, "pooled: points / packets")
        check(int(allm["v3_errors"]) == 2207 and int(allm["mixed_errors"]) == 1909, "pooled errors %s / %s (2207 / 1909)" % (allm["v3_errors"], allm["mixed_errors"]))
        check(int(allm["v3_only_ok"]) == 120 and int(allm["mixed_only_ok"]) == 418, "discordant packets %s / %s (120 / 418)" % (allm["v3_only_ok"], allm["mixed_only_ok"]))
        p = mcnemar(int(allm["v3_only_ok"]), int(allm["mixed_only_ok"]))
        check(abs(p / 1.31e-39 - 1.0) < 0.01, "exact McNemar p = %.3g (1.31e-39)" % p)
        check("%.1f" % float(allm["pct_change_errors"]) == "-13.5", "change %.3f (-13.5)" % float(allm["pct_change_errors"]))
        want = {"A": "-4.6", "B": "5.1", "C": "-2.4", "D": "-7.6", "E": "-16.7", "F": "-33.8"}
        for prof, w in want.items():
            r = pooled[("profile, both MCS", prof)]
            check("%.1f" % float(r["pct_change_errors"]) == w, "profile %s change %s (%s)" % (prof, r["pct_change_errors"], w))
        pair = rows(an / "M_paired_by_point.csv")
        sig = [r for r in pair if float(r["holm_p_all_main_points"]) < 0.05]
        check(len(sig) == 8 and all(int(r["mixed_only_ok"]) > int(r["v3_only_ok"]) for r in sig) and
              sorted((r["profile"], int(r["mcs"]), float(r["snr_db"])) for r in sig) ==
              sorted([("E", 3, 10.0), ("E", 3, 12.0), ("E", 7, 24.0), ("F", 3, 10.0), ("F", 3, 12.0), ("F", 7, 28.0), ("F", 7, 32.0), ("F", 7, 36.0)]),
              "Holm-significant points: %s" % sorted((r["profile"], r["mcs"], r["snr_db"]) for r in sig))
        cnt = {r["weights"]: r for r in rows(an / "M_counters.csv")}
        for w in ("v3", "mixed"):
            c = cnt[w]
            check(int(c["batches"]) == 480 and int(c["pkts"]) == 4800 and int(c["underflow"]) == 0 and int(c["drops"]) == 0 and int(c["status_not_pass"]) == 0
                  and int(c["batches_pkts_lt10"]) == 0 and int(c["counter_flag_mismatch"]) == 0, "stage M counters of " + w)
        check(int(cnt["v3"]["fcs_ok"]) == 2593 and int(cnt["mixed"]["fcs_ok"]) == 2891, "stage M FCS_OK counts")
        scr = {(r["scope"], r.get("profile", "")): r for r in rows(an / "S_pooled_overall.csv")}["all screening points", ""]
        check(int(scr["packets"]) == 2880 and int(scr["v3_errors"]) == 768 and int(scr["mixed_errors"]) == 704, "screening totals")
        rep = json.loads((an / "replay_vs_campaign1.json").read_text(encoding="utf-8"))["total"]
        check(rep == dict(shared_packets=920, v3_differences=0, mixed_differences=0), "replay of campaign 1: %s" % rep)
        print("headline: 24 points, 4800 packets/bitstream, errors V3 %s / mixture %s (%.1f %%), discordant %s / %s, p = %.2e, 8 Holm-significant points (E, F), replay %d packets, 0 and 0 differences"
              % (allm["v3_errors"], allm["mixed_errors"], float(allm["pct_change_errors"]), allm["v3_only_ok"], allm["mixed_only_ok"], p, rep["shared_packets"]))

    # 6b. channel-cluster bootstrap (Sec. VI-G: 95 % interval [11.4, 15.6] of the pooled reduction); needs numpy
    try:
        sys.path.insert(0, str(SCRIPTS))
        import cluster_bootstrap as CB
    except ImportError as exc:
        print("channel-cluster bootstrap skipped (%s)" % exc)
    else:
        res, _ = CB.compute(HERE / "analysis" / "M_packet_outcomes.csv")
        rec = json.loads((HERE / "cluster_bootstrap" / "cluster_bootstrap.json").read_text(encoding="utf-8"))
        check(res == rec, "channel-cluster bootstrap differs from cluster_bootstrap/cluster_bootstrap.json")
        a_ = res["all"]
        check(res["clusters"] == 1200 and ["%.1f" % v for v in a_["ci95_pct"]] == ["11.4", "15.6"] and "%.1f" % a_["reduction_pct"] == "13.5",
              "cluster bootstrap headline: %s %s" % (a_["reduction_pct"], a_["ci95_pct"]))
        print("channel-cluster bootstrap: %d clusters, reduction %.1f %% [%.1f, %.1f], equal to the recorded file"
              % (res["clusters"], a_["reduction_pct"], *a_["ci95_pct"]))

    # 7. pilot (campaign 1)
    po = rows(HERE / "pilot_campaign1" / "analysis" / "packet_outcomes_v3_mixed.csv")
    primary = {"F_snr10", "F_snr12", "F_snr14", "F_snr16", "D_snr10", "D_snr12", "D_snr14"}
    sel = [r for r in po if r["point"] in primary]
    e3 = sum(1 - int(r["v3_ok"]) for r in sel)
    em = sum(1 - int(r["mixed_ok"]) for r in sel)
    b = sum(1 for r in sel if int(r["v3_ok"]) and not int(r["mixed_ok"]))
    c = sum(1 for r in sel if not int(r["v3_ok"]) and int(r["mixed_ok"]))
    pp = mcnemar(b, c)
    check(len(sel) == 1400 and e3 == 484 and em == 395 and (b, c) == (24, 113) and abs(pp / 5.25e-15 - 1.0) < 0.01, "pilot: %d packets, errors %d / %d, discordant %d / %d, p %.3g" % (len(sel), e3, em, b, c, pp))
    print("pilot campaign 1: %d packets, errors V3 %d / mixture %d, discordant %d / %d, p = %.2e" % (len(sel), e3, em, b, c, pp))

    if fails:
        print("FAIL")
        for f in fails:
            print("  -", f)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
