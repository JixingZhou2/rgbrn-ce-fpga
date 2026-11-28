#!/usr/bin/env python3
"""Board PER campaign driver for the A-F cohorts (copy-adapted from 5_board/harness/run_per_campaign.py + run_paired_per.py; the Tcl batch
runner board_per_batch.tcl and hwaxi_lib.tcl of 5_board/harness are used UNCHANGED).

* one Vivado hw_axi session per call: program the given bitstream once, then every batch of the case list
* REC_MASK = 0x04 (FCS records + END) for every batch -> per-packet FCS flags + per-batch counters
* writes PL BRAM and AXI registers only (never the ARM DAP); nothing here power-cycles, resets or re-flashes the board:
  the bitstream is programmed into the PL once per session and the session ends
* hw_server: started only if localhost:3121 is closed, and then stopped again by this driver (the instance it started; a running one is never touched)
* new output directory only (refuses an existing directory); every Vivado call is under a hard wall-clock timeout (--timeout-s)

Usage (repository root; Vivado 2025.2 via $env:VIVADO, cable via $env:RGBRN_JTAG_SERIAL or --cable, bitstreams are not distributed: own builds):
  run_board_campaign.py --cases CASES.json --bit X.bit --ltx X.ltx --name NAME --outdir DIR
                        [--only-case-ids a,b] [--timeout-s 1800] [--cable SERIAL] [--cohort-dir DIR] [--iqdir DIR]
                        [--expect-bit-sha256 HEX] [--prepare-only | --dry]
--prepare-only validates the case list and every stimulus (SHA-256, sample count against the packet manifest), builds the IQ word files and the job, and
starts neither Vivado nor hw_server (exit code 3); --dry additionally runs the batch Tcl with "-dry 1" inside batch Vivado (no hardware access).
Case lists: plans/stage{S,M}_cases.json of the campaign (stimuli below work/board_af2/stimuli, made by gen_cohorts_af2.py) and 5_board/per_campaign/cases_p0_2_per_200_resolved.json
for the sanity replays (stimuli of the IQ cohort asset, 5_board/per_campaign/iq_cohort).  Stimulus paths: absolute, or starting with iq_cohort/ (cohort directory), or relative to the repository root.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, str(next(p for p in Path(HERE).parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = str(rr.repo_root(HERE))
HARNESS = os.path.join(REPO, "5_board", "harness")
sys.path.insert(0, HARNESS)
import hwaxi_run as H  # noqa: E402
import board_case as BC  # noqa: E402
import run_per_campaign as RPC  # noqa: E402  (port_open / ensure_hw_server / stop_hw_server: the harness conventions)

RUN_ROOT = os.path.join(REPO, "work", "board_af2")
TCL = os.path.join(HARNESS, "board_per_batch.tcl")
DEFAULT_COHORT = os.environ.get("RGBRN_COHORT") or os.path.join(REPO, "5_board", "per_campaign", "iq_cohort")
REC_MASK = 0x04
REC_BYTES = 4096


def reg_writes(rec_bytes, mm2s_bytes):
    seq = [
        ("rx_slv_reg1_smoothing", 0x000A0004, 0x00000001), ("rx_slv_reg2", 0x000A0008, 0x00400000),
        ("rx_sensitivity", 0x000A000C, 100), ("rx_fc", 0x000A0010, 0x06A4E001), ("rx_trigger", 0x000A0014, 0x00000304),
        ("rx_sym", 0x000A0048, 22), ("rx_start_1", 0x000A0000, 1), ("rx_start_0", 0x000A0000, 0),
        ("bridge_ctrl_reset", 0x00080000, 2), ("bridge_rec_mask", 0x00080018, REC_MASK),
        ("bridge_drain", 0x0008001C, 20000), ("dma_s2mm_sr_clear", 0x00090034, 0x1000),
        ("dma_s2mm_dmacr", 0x00090030, 0x1001), ("dma_s2mm_da", 0x00090048, 0x00040000), ("dma_s2mm_da_msb", 0x0009004C, 0),
        ("dma_s2mm_length", 0x00090058, rec_bytes), ("dma_mm2s_sr_clear", 0x00090004, 0x1000),
        ("dma_mm2s_dmacr", 0x00090000, 0x1001), ("dma_mm2s_sa", 0x00090018, 0), ("dma_mm2s_sa_msb", 0x0009001C, 0),
        ("dma_mm2s_length", 0x00090028, mm2s_bytes)]
    return [{"name": n, "addr": "0x%08x" % a, "value": "0x%08x" % v} for n, a, v in seq]


def resolve_stimulus(stim, cohort_dir, cases_path):
    """absolute path; 'iq_cohort/...' below the cohort directory; else relative to the repository root, then to the case list."""
    if os.path.isabs(stim):
        return stim
    norm = stim.replace("\\", "/")
    if norm.startswith("iq_cohort/"):
        return os.path.normpath(os.path.join(cohort_dir, norm[len("iq_cohort/"):]))
    cand = os.path.normpath(os.path.join(REPO, norm))
    if os.path.isfile(cand):
        return cand
    near = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(cases_path)), norm))
    return near if os.path.isfile(near) else cand      # a missing stimulus is reported by its repository path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--bit", default=None, help="bitstream (not needed for --prepare-only)")
    ap.add_argument("--ltx", default=None)
    ap.add_argument("--name", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--iqdir", default=os.path.join(RUN_ROOT, "iq_words"))
    ap.add_argument("--cohort-dir", default=DEFAULT_COHORT)
    ap.add_argument("--only-case-ids", default="")
    ap.add_argument("--timeout-s", type=float, default=1800.0)
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL; empty = first cable)")
    ap.add_argument("--expect-bit-sha256", default="", help="refuse a bitstream with another SHA-256 (the recorded campaign used B355228F... and 7BD2762D...)")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--prepare-only", action="store_true")
    a = ap.parse_args()
    if not a.prepare_only and (not a.bit or not a.ltx):
        raise SystemExit("--bit and --ltx are required unless --prepare-only is given")

    outdir = os.path.abspath(a.outdir)
    if os.path.exists(outdir):
        raise SystemExit("output directory exists (run products are never overwritten; choose a new directory): %s" % outdir)
    os.makedirs(a.iqdir, exist_ok=True)
    t0 = time.time()
    bit_sha = H.sha256_file(a.bit) if a.bit else ""
    if a.expect_bit_sha256 and bit_sha.lower() != a.expect_bit_sha256.lower():
        raise SystemExit("bitstream SHA-256 %s differs from --expect-bit-sha256" % bit_sha)
    doc = json.load(open(a.cases, encoding="utf-8"))
    cases = doc["cases"]
    if a.only_case_ids:
        want = a.only_case_ids.split(",")
        cases = [c for c in cases if c["case_id"] in want]
        order = {k: i for i, k in enumerate(want)}
        cases.sort(key=lambda c: order[c["case_id"]])
    seen, batches = set(), []
    for c in cases:
        stim = resolve_stimulus(c["stimulus"], a.cohort_dir, a.cases)
        if not os.path.isfile(stim):
            raise SystemExit("stimulus missing for %s: %s (stage cohorts: gen_cohorts_af2.py; sanity replays: asset iq_cohort_8x200)" % (c["case_id"], stim))
        if H.sha256_file(stim).lower() != c["stimulus_sha256"].lower():
            raise ValueError("stimulus sha256 mismatch " + c["case_id"])
        samples = BC.parse_stimulus(stim)
        n = len(samples)
        man = os.path.join(os.path.dirname(stim), "packet_manifest.json")
        if os.path.isfile(man):
            pm = json.load(open(man, encoding="utf-8"))
            if len(pm["packets"]) * int(pm["stride_samples"]) != n:
                raise ValueError("%s sample count %d != packets x stride" % (c["case_id"], n))
        iqf = os.path.join(a.iqdir, c["case_id"] + ".hex")
        if not os.path.isfile(iqf):
            BC.write_iq_hex(iqf, samples)
        if os.path.getsize(iqf) != n * 9:
            raise ValueError("IQ file malformed " + c["case_id"])
        point = c.get("point") or "m%d_snr%g" % (c["mcs"], c["snr_db"])
        full = point not in seen
        seen.add(point)
        batches.append({"case_id": c["case_id"], "point": point, "mcs": int(c["mcs"]), "snr_db": float(c["snr_db"]),
                        "batch": int(c["batch"]), "stimulus": stim, "stimulus_sha256": c["stimulus_sha256"],
                        "iq_words_file": os.path.abspath(iqf), "samples": n, "iq_bytes": 4 * n, "mm2s_bytes": 4 * n,
                        "rec_mask": REC_MASK, "rec_bytes": REC_BYTES, "export_records": 1,
                        "expected_pkts": int(c["expected_pkts"]), "full_verify": 1 if full else 0})
    exp = os.path.join(outdir, "records")
    job = {"schema": "p0_2.batch_job/1", "name": a.name, "bit": a.bit, "ltx": a.ltx, "bitstream_sha256": bit_sha,
           "iq_base": "0x00000000", "rec_base": "0x00040000", "bridge_base": "0x00080000", "dma_base": "0x00090000",
           "rx_base": "0x000A0000", "status_base": "0x000B0000", "rec_bytes": REC_BYTES, "rec_mask": REC_MASK,
           "drain_cycles": 20000, "settle_ms": 5, "end_timeout_ms": 20000, "dma_timeout_ms": 20000,
           "poll_interval_ms": 2, "max_batches": 0, "dma_clean_restart": 1,
           "reg_writes": reg_writes(REC_BYTES, 4 * 21000),
           "csv_file": os.path.join(outdir, "board_per_batches.csv"),
           "jsonl_file": os.path.join(outdir, "board_per_runs.jsonl"),
           "record_export_dir": exp, "paired_csv_file": os.path.join(outdir, "fcs_flags.csv"),
           "batches": batches}
    job_path = os.path.join(outdir, "job.json")
    os.makedirs(outdir)
    H.write_json(job_path, job)
    if a.prepare_only:
        print("PREPARED %d batches validated, IQ word files in %s, job %s (no Vivado, no hw_server, no hardware)" % (len(batches), a.iqdir, job_path))
        return 3
    vivado = H.find_vivado(None)
    run_name = a.name + ("_dry" if a.dry else "")
    tcl_args = ["-job", job_path, "-outdir", outdir, "-name", run_name, "-url", "localhost:3121", "-device", "xczu9*"]
    if a.cable:
        tcl_args += ["-cable", a.cable]
    if a.dry:
        tcl_args += ["-dry", "1"]
    vlog = os.path.join(outdir, run_name + "_vivado.log")
    launcher = H.write_launcher(vivado=vivado, tcl_script=TCL, tcl_args=tcl_args, outdir=outdir, name=run_name, log_path=vlog)
    hw_proc = None
    if not a.dry:
        hw_proc = RPC.ensure_hw_server(os.path.join(outdir, "hw_server.log"), vivado)
    started_hw = hw_proc is not None
    print("%s starting: %d batches, bit sha256 %s, hw_server started by driver: %s"
          % (time.strftime("%H:%M:%S"), len(batches), bit_sha, started_hw), flush=True)
    try:
        run = H.run_launcher(launcher, a.timeout_s, vlog)
    finally:
        RPC.stop_hw_server(hw_proc)      # only an instance started above; None otherwise
    tclres = H.parse_result_json(H.read_text(vlog))
    status = "TIMEOUT" if run["timed_out"] else ("ERROR" if tclres is None else str(tclres.get("status", "ERROR")))
    rows = list(csv.DictReader(open(job["csv_file"], encoding="utf-8"))) if os.path.isfile(job["csv_file"]) else []
    summary = {"schema": "tcas1_new_board_af2.run/1", "name": a.name, "status": status,
               "error": (tclres or {}).get("error", ""), "command": " ".join([sys.executable] + sys.argv),
               "bitstream": a.bit, "bitstream_sha256": bit_sha, "ltx": a.ltx, "ltx_sha256": H.sha256_file(a.ltx),
               "cases": a.cases, "cases_sha256": H.sha256_file(a.cases), "rec_mask": "0x%02x" % REC_MASK,
               "hw_server_started_by_driver": started_hw, "batches_planned": len(batches), "csv_rows": len(rows),
               "wall_s": round(time.time() - t0, 1), "vivado": run, "tcl_result": tclres,
               "csv_sha256": H.sha256_file(job["csv_file"]) if rows else "",
               "fcs_flags_sha256": H.sha256_file(job["paired_csv_file"]) if os.path.isfile(job["paired_csv_file"]) else ""}
    H.write_json(os.path.join(outdir, "summary.json"), summary)
    print("RESULT %s rows=%d/%d wall=%.1fs batches_passed=%s failed=%s" % (
        status, len(rows), len(batches), summary["wall_s"], (tclres or {}).get("batches_passed"),
        (tclres or {}).get("batches_failed")), flush=True)
    return 0 if status in ("PASS", "DRY_RUN") else 1


if __name__ == "__main__":
    sys.exit(main())
