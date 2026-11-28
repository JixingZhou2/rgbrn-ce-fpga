#!/usr/bin/env python3
"""Board verification of a timing-closed mixture-weight bitstream (TGn A-F weights), JTAG only, no power cycle.

usage (repository root):
  python -B 6_experiments/board_tc/run_tc_board.py --bit <timing-closed .bit> --ltx <.ltx>
         [--out NEW_DIR] [--skip-sanity] [--skip-main] [--skip-ce] [--cable SERIAL] [--prepare-only]

1. sanity : 5 earlier TGn-B batches (m3_snr11 b000-b002, m7_snr22 b000-b001) against the recorded mixture-weight outcomes
            of ../mixed_weights/per_mixed (checked by ../board_af2/scripts/sanity_check.py; a mismatch stops the run, and
            so does a session that does not end with board driver exit 0 and all five batches)
2. main   : the 480 batches (24 points, 4,800 packets) of stage M of ../board_af2, same stimuli, mixture weights
            -> per-packet FCS flags compared with the functional-build run ../board_af2/raw/M_campaign_mixed
3. CE     : CSI read-back of three cases (m7_snr22_b000, m3_snr11_b000, m3_snr13_b000) against the mixed-weight RTL capture

The board driver is ../board_af2/scripts/run_board_campaign.py (the campaign used a byte-identical copy of the original of
that driver); the CE step uses 5_board/harness/board_case.py and 5_board/ce_coverage/compare_ce_h.py.  PL BRAM and AXI
registers only; the PL is programmed with the bitstream given on the command line; nothing power-cycles or re-flashes the
board.  Needs a ZCU102, a JTAG cable, Vivado 2025.2 ($VIVADO), the asset iq_cohort_8x200 (sanity, CE) and the stage-M
stimuli below work/board_af2/stimuli (../board_af2/scripts/gen_cohorts_af2.py M).  --prepare-only validates the case lists
and stimuli of steps 1 and 2 and starts neither Vivado nor hw_server (exit code 3 = prepared, 1 = a preparation step failed).
Output (default work/board_tc/run_<time>) must be a new directory.
Exit code of a board run: 0 = every step that ran passed (sanity: five batches, board driver exit 0; main: exit 0 and
4,800 packets; CE: board and comparator exit 0, status PASS), 2 = sanity mismatch (run stopped), else 1 (a failed or
incomplete sanity session also stops the run).  A difference of main-stage FCS results from the recorded runs is
reported in analysis/ and does not change the exit code; a missed packet makes the board session FAIL (exit code 1).

Differences to the script of the campaign: repository locations; options --out, --cable, --prepare-only; hw_server is
started for the CE step only if none is listening and only the started instance is stopped (harness convention).
Not executed for this repository.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
AF2 = REPO / "6_experiments" / "board_af2"
MW = REPO / "6_experiments" / "mixed_weights"
HARNESS = REPO / "5_board" / "harness"
DRIVER = AF2 / "scripts" / "run_board_campaign.py"
SANITY_CHECK = AF2 / "scripts" / "sanity_check.py"
COMPARE = REPO / "5_board" / "ce_coverage" / "compare_ce_h.py"
SANITY_CASES = REPO / "5_board" / "per_campaign" / "cases_p0_2_per_200_resolved.json"
SANITY_IDS = "m3_snr11_b000,m3_snr11_b001,m3_snr11_b002,m7_snr22_b000,m7_snr22_b001"
CE_CASES = ("m7_snr22_b000", "m3_snr11_b000", "m3_snr13_b000")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def fcs_map(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {(r["point"], int(r["batch"]), int(r["packet_ordinal"])): int(r["fcs_ok"]) for r in csv.DictReader(f)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bit")
    ap.add_argument("--ltx")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""))
    ap.add_argument("--skip-sanity", action="store_true")
    ap.add_argument("--skip-main", action="store_true")
    ap.add_argument("--skip-ce", action="store_true")
    ap.add_argument("--prepare-only", action="store_true")
    a = ap.parse_args(argv)
    if not a.prepare_only and (not a.bit or not a.ltx):
        raise SystemExit("--bit and --ltx are required unless --prepare-only is given")
    bit = Path(a.bit).resolve() if a.bit else None
    ltx = Path(a.ltx).resolve() if a.ltx else None
    out = (a.out or REPO / "work" / "board_tc" / ("run_" + time.strftime("%Y%m%d_%H%M%S"))).resolve()
    if HERE in (out, *out.parents):
        raise SystemExit("run products do not go into the tracked experiment folder")
    if out.exists():
        raise SystemExit("output directory exists (choose a new one): %s" % out)
    for sub in ("analysis", "cases", "raw"):
        (out / sub).mkdir(parents=True)
    result = {"bit_sha256": sha(bit) if bit else None, "ltx_sha256": sha(ltx) if ltx else None,
              "started": time.strftime("%Y-%m-%dT%H:%M:%S")}

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(out / "run.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def run(cmd, name, timeout):
        t = time.time()
        with open(out / "raw" / (name + "_console.log"), "w", encoding="utf-8") as f:
            p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=str(REPO), timeout=timeout)
        log("%s exit=%d wall=%.1fs" % (name, p.returncode, time.time() - t))
        return p.returncode

    def save():
        (out / "analysis" / "tc_result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")

    def campaign(cases, name, extra, timeout):
        d = out / "raw" / name
        cmd = [sys.executable, "-B", str(DRIVER), "--cases", str(cases), "--name", name, "--outdir", str(d),
               "--iqdir", str(out / "raw" / "iq_words"), "--timeout-s", str(timeout), "--cable", a.cable] + extra
        if a.prepare_only:
            cmd.append("--prepare-only")
        else:
            cmd += ["--bit", str(bit), "--ltx", str(ltx)]
        return d, run(cmd, name, timeout + 300)

    log("bit sha256 %s" % result["bit_sha256"])
    if not a.skip_sanity:
        d, rc = campaign(SANITY_CASES, "sanity_mixed_tc", ["--only-case-ids", SANITY_IDS], 900)
        if a.prepare_only:
            result["sanity"] = {"prepared": rc == 3}
        else:
            subprocess.run([sys.executable, "-B", str(SANITY_CHECK), str(d), "mixed"], capture_output=True, text=True)
            check = d / "sanity_check.json"     # not written when the session left no batch table
            chk = json.loads(check.read_text(encoding="utf-8")) if check.is_file() else {"all_match": None, "batches": []}
            result["sanity"] = {"exit": rc, "all_match": chk["all_match"], "batches": chk["batches"]}
            log("sanity all_match=%s" % chk["all_match"])
            if chk["all_match"] is False:
                save()
                log("STOP: sanity mismatch")
                return 2
            incomplete = sanity_failure(result["sanity"])    # all_match is also True for a session without batches
            if incomplete:
                save()
                log("STOP: " + incomplete)
                return 1

    if not a.skip_main:
        d, rc = campaign(AF2 / "plans" / "stageM_cases.json", "M_campaign_mixed_tc", [], 2400)
        if a.prepare_only:
            result["main"] = {"prepared": rc == 3}
        else:
            old = fcs_map(AF2 / "raw" / "M_campaign_mixed" / "fcs_flags.csv")
            v3 = fcs_map(AF2 / "raw" / "M_campaign_v3" / "fcs_flags.csv")
            new = fcs_map(d / "fcs_flags.csv") if (d / "fcs_flags.csv").is_file() else {}    # no file: nothing ran
            keys = sorted(set(old) | set(new))
            diff = [k for k in keys if old.get(k) != new.get(k)]
            with open(out / "analysis" / "tc_vs_functional.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["point", "batch", "packet_ordinal", "fcs_ok_functional", "fcs_ok_timing_closed", "fcs_ok_v3"])
                for k in keys:
                    w.writerow([*k, old.get(k), new.get(k), v3.get(k)])

            def errors(m):
                return sum(1 - m[k] for k in keys if k in m)

            result["main"] = {"exit": rc, "packets_planned": 4800, "packets_functional": len(old),
                              "packets_timing_closed": len(new), "differences_vs_functional": len(diff),
                              "errors_functional": errors(old), "errors_timing_closed": errors(new), "errors_v3": errors(v3),
                              "difference_keys": [list(k) for k in diff][:200]}
            log("main: planned 4800 old=%d new=%d differences=%d errors old=%d new=%d v3=%d"
                % (len(old), len(new), len(diff), errors(old), errors(new), errors(v3)))

    if not a.skip_ce and not a.prepare_only:
        sys.path.insert(0, str(HARNESS))
        import run_per_campaign as RPC  # noqa: E402  (ensure_hw_server / stop_hw_server of the harness)
        hw = RPC.ensure_hw_server(str(out / "raw" / "hw_server_ce.log"))
        ce = {}
        try:
            for case in CE_CASES:
                base = json.loads((MW / "cases_mixed" / (case + ".json")).read_text(encoding="utf-8"))
                cj = MW / "cases_mixed" / (case + ".json")
                base["description"] = "CSI read-back of the timing-closed mixture-weight bitstream vs mixed-weight RTL capture"
                (out / "cases" / (case + ".used.json")).write_text(json.dumps(base, indent=2), encoding="utf-8")
                od = out / "raw" / "ce"
                od.mkdir(parents=True, exist_ok=True)
                br = od / "board_result.json"
                br.unlink(missing_ok=True)       # one file for all cases: the previous case's must not pass for this one
                rc = run([sys.executable, "-B", str(HARNESS / "board_case.py"), "--case", str(cj), "--outdir", str(od),
                          "--name", case, "--bit", str(bit), "--ltx", str(ltx), "--cable", a.cable,
                          "--timeout-s", "900", "--no-compare"], "ce_" + case, 1200)
                if br.is_file():
                    (od / (case + "_board_result.json")).write_text(br.read_text(encoding="utf-8"), encoding="utf-8")
                rec = od / (case + "_records.txt")
                cmp_json = od / (case + "_ce_h.json")
                p = subprocess.run([sys.executable, "-B", str(COMPARE), "--case", case, "--board", str(rec),
                                    "--campaign", str(MW / "rtl_mixed_run_20261124" / "cases"), "--json", str(cmp_json)],
                                   capture_output=True, text=True, timeout=600)
                info = {"board_exit": rc, "compare_exit": p.returncode}
                if cmp_json.is_file():
                    j = json.loads(cmp_json.read_text(encoding="utf-8"))
                    info.update({k: j.get(k) for k in ("status", "board_csi_words", "payload_mismatches", "sample_index_mismatches",
                                                       "full_stream_identical", "board_stream_sha256", "rtl_stream_sha256")})
                ce[case] = info
                log("CE %s status=%s words=%s mismatches=%s" % (case, info.get("status"), info.get("board_csi_words"),
                                                              info.get("payload_mismatches")))
        finally:
            RPC.stop_hw_server(hw)
        result["ce"] = ce
    result["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    save()
    log("done -> analysis/tc_result.json")
    if a.prepare_only:          # harness convention: 3 = prepared; 1 = a preparation step failed
        prepared = all(result.get(k, {}).get("prepared", True) for k in ("sanity", "main"))
        return 3 if prepared else 1
    failed = failed_steps(result)
    if failed:
        log("FAILED: " + "; ".join(failed))
        return 1
    return 0


def sanity_failure(sanity) -> str:
    """'' for a sanity session that ended with exit code 0 and recorded every batch, else what is wrong."""
    if sanity["exit"] != 0 or len(sanity["batches"]) != len(SANITY_IDS.split(",")):
        return "sanity (exit %s, %d batches)" % (sanity["exit"], len(sanity["batches"]))
    return ""


def failed_steps(result) -> list:
    """The steps of a board run that failed or are incomplete ([] = every step that ran passed)."""
    failed = []
    sanity, campaign = result.get("sanity"), result.get("main")
    if sanity and sanity_failure(sanity):
        failed.append(sanity_failure(sanity))
    if campaign and (campaign["exit"] != 0 or campaign["packets_timing_closed"] != campaign["packets_planned"]):
        failed.append("main campaign (exit %s, %d of %d packets)" % (campaign["exit"], campaign["packets_timing_closed"],
                                                                     campaign["packets_planned"]))
    for case, info in result.get("ce", {}).items():
        if not (info.get("board_exit") == 0 and info.get("compare_exit") == 0 and info.get("status") == "PASS"):
            failed.append("CE %s (board exit %s, comparator exit %s, status %s)"
                          % (case, info.get("board_exit"), info.get("compare_exit"), info.get("status")))
    return failed


if __name__ == "__main__":
    sys.exit(main())
