#!/usr/bin/env python
"""run_paired_per.py -- paired packet-level PER evidence (16 batches, REC_MASK=0x04).

For the b000/b001 batches of all 8 P0-2 SNR points (16 batches, the overlap with
the 2026-11-19 RTL campaign) this runs ONE hw_axi session that programs the
bitstream once and, per batch:
  IQ write -> openofdm_rx config -> bridge soft reset with REC_MASK=0x04
  (FCS + END records only) / DRAIN=20000 -> DMA S2MM armed (rec_bytes 4096)
  -> DMA MM2S -> settle -> run -> poll END -> poll DMA idle -> read counters
  -> read the S2MM record stream from the record BRAM and write
     paired/<case_id>_fcs_records.txt (16 hex digits/line)
     + one row per FCS record in paired/paired_fcs_flags.csv
       (point, snr_db, batch, packet_ordinal, sample_index, fcs_ok)

Per batch it asserts PKTS==10, UNDERFLOW==0, DROPS==0, SAMPLES==(asset size),
bridge ID==0x0FD12409, FCS-record count==PKTS, END record last.

Needs the IQ cohort (release asset) and your build of the bitstream (see 5_board/per_campaign/README.md
and 5_board/bitstreams/ASSETS.md).  Run products go to <repo>/work/board_paired
(git-ignored); the recorded evidence of 2026-11-21 is shipped in 5_board/per_campaign/paired/.

Usage: python run_paired_per.py [--timeout-s 600] [--dry] [--prepare-only] [--max-batches N]
                                [--cohort-dir DIR] [--outdir DIR] [--cable SERIAL]
--prepare-only builds the job and IQ word files only (no Vivado, no bitstream needed).
Exit codes: 0 PASS, 1 FAIL, 2 ERROR/TIMEOUT, 3 DRY_RUN / PREPARED.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hwaxi_run as H  # noqa: E402
import board_case as BC  # noqa: E402
import run_per_campaign as RPC  # noqa: E402  (hw_server helpers, stimulus resolver)

ROOT = BC.REPO
PER_DIR = RPC.PER_DIR                                 # 5_board/per_campaign (recorded results, tracked)
PAIRED_DIR = os.path.join(ROOT, "work", "board_paired")   # run products (git-ignored)
RESOLVED_CASES = os.path.join(PER_DIR, "cases_p0_2_per_200_resolved.json")
ORIG_CASES = os.path.join(PER_DIR, "cases_p0_2_per_200.json")
BIT = BC.DEFAULT_BIT
LTX = BC.DEFAULT_LTX
BIT_SHA256 = "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1"
REC_MASK = 0x04       # bridge RTL: ev_valid[t] = strobe & r_mask[t]; FCS is type 2 -> bit 2 = 0x04 (+ END always)
REC_BYTES = 4096
POLL_MS = 2


def build_reg_writes(mm2s_bytes, rec_bytes):
    seq = [
        ("rx_slv_reg1_smoothing", 0x000A0004, 0x00000001),
        ("rx_slv_reg2", 0x000A0008, 0x00400000),
        ("rx_sensitivity", 0x000A000C, 100),
        ("rx_fc", 0x000A0010, 0x06A4E001),
        ("rx_trigger", 0x000A0014, 0x00000304),
        ("rx_sym", 0x000A0048, 22),
        ("rx_start_1", 0x000A0000, 0x00000001),
        ("rx_start_0", 0x000A0000, 0x00000000),
        ("bridge_ctrl_reset", 0x00080000, 0x00000002),
        ("bridge_rec_mask", 0x00080018, REC_MASK),
        ("bridge_drain", 0x0008001C, 20000),
        ("dma_s2mm_sr_clear", 0x00090034, 0x00001000),
        ("dma_s2mm_dmacr", 0x00090030, 0x00001001),
        ("dma_s2mm_da", 0x00090048, 0x00040000),
        ("dma_s2mm_da_msb", 0x0009004C, 0),
        ("dma_s2mm_length", 0x00090058, rec_bytes),
        ("dma_mm2s_sr_clear", 0x00090004, 0x00001000),
        ("dma_mm2s_dmacr", 0x00090000, 0x00001001),
        ("dma_mm2s_sa", 0x00090018, 0x00000000),
        ("dma_mm2s_sa_msb", 0x0009001C, 0),
        ("dma_mm2s_length", 0x00090028, mm2s_bytes),
    ]
    return [{"name": n, "addr": "0x%08x" % a, "value": "0x%08x" % v} for n, a, v in seq]


def main(argv=None) -> int:
    global PAIRED_DIR
    ap = argparse.ArgumentParser(description="Paired packet-level PER evidence (REC_MASK=0x04)")
    ap.add_argument("--timeout-s", type=float, default=600.0)
    ap.add_argument("--max-batches", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--prepare-only", action="store_true",
                    help="build job + IQ words, do not start Vivado (no bitstream needed)")
    ap.add_argument("--outdir", default=PAIRED_DIR, help="run products (default: <repo>/work/board_paired)")
    ap.add_argument("--cohort-dir", default=RPC.DEFAULT_COHORT,
                    help="directory that replaces the 'iq_cohort/' prefix of the stimulus paths")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, "
                         "empty = first/only cable)")
    ap.add_argument("--url", default="localhost:3121")
    ap.add_argument("--vivado", default=None)
    ap.add_argument("--expect-bit-sha256", default=BIT_SHA256,
                    help="SHA-256 that the bitstream file must have (default: the recorded paper bitstream); use it for your own build")
    args = ap.parse_args(argv)
    expect_sha = args.expect_bit_sha256.strip().lower()
    if len(expect_sha) != 64 or set(expect_sha) - set("0123456789abcdef"):
        ap.error("--expect-bit-sha256 needs 64 hexadecimal digits")
    PAIRED_DIR = os.path.abspath(args.outdir)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    t0 = time.time()
    os.makedirs(PAIRED_DIR, exist_ok=True)
    summary_path = os.path.join(PAIRED_DIR, "paired_summary.json")
    log_path = os.path.join(PAIRED_DIR, "paired_run.log")

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    summary = {
        "schema": "p0_2.paired_per_summary/1",
        "status": "ERROR", "started": started,
        "purpose": "packet-level paired PER vs the 2026-11-19 RTL campaign (b000/b001, 8 points)",
        "bitstream": BIT, "bitstream_sha256": expect_sha,
        "rec_mask": "0x%08x" % REC_MASK, "rec_bytes": REC_BYTES,
        "case_list": RESOLVED_CASES,
        "paired_dir": PAIRED_DIR,
        "paired_csv_file": os.path.join(PAIRED_DIR, "paired_fcs_flags.csv"),
        "command": " ".join([sys.executable, os.path.abspath(__file__)] + sys.argv[1:]),
        "cases": [], "error": "",
    }
    try:
        # select b000/b001 batches; prefer the resolved list, fall back to original
        src = RESOLVED_CASES if os.path.isfile(RESOLVED_CASES) else ORIG_CASES
        with open(src, "r", encoding="utf-8") as fh:
            cases_doc = json.load(fh)
        summary["case_list"] = src
        summary["case_list_sha256"] = H.sha256_file(src)
        sel = [c for c in cases_doc["cases"] if int(c["batch"]) in (0, 1)]
        if len(sel) != 16:
            raise ValueError("expected 16 b000/b001 batches, got %d" % len(sel))
        # IQ words: reuse the campaign work dir if present, else generate
        work_iq = os.path.join(PAIRED_DIR, "iq_words")
        os.makedirs(work_iq, exist_ok=True)
        batch_list = []
        for c in sel:
            cid = c["case_id"]
            stim = RPC.resolve_stimulus(c["stimulus"], PER_DIR, args.cohort_dir)
            if not os.path.isfile(stim):
                raise FileNotFoundError("stimulus missing for %s: %s (IQ cohort release asset)" % (cid, stim))
            iqf = os.path.join(work_iq, cid + ".hex")
            if not os.path.isfile(iqf):
                samples = BC.parse_stimulus(stim)
                BC.write_iq_hex(iqf, samples)
            n = int(c["samples"])
            if os.path.getsize(iqf) != n * 9:
                # resolved size may disagree only if the asset changed; recompute
                samples = BC.parse_stimulus(stim)
                BC.write_iq_hex(iqf, samples)
                n = len(samples)
            batch_list.append({
                "case_id": cid,
                "point": "%s_snr%s" % (c.get("family", "m%d" % c["mcs"]), c["snr_db"]),
                "mcs": int(c["mcs"]), "snr_db": float(c["snr_db"]), "batch": int(c["batch"]),
                "stimulus": stim,
                "stimulus_sha256": c["stimulus_sha256"],
                "iq_words_file": os.path.abspath(iqf),
                "samples": n, "iq_bytes": 4 * n, "mm2s_bytes": 4 * n,
                "rec_mask": REC_MASK, "rec_bytes": REC_BYTES,
                "export_records": 1,
                "expected_pkts": 10,
                "full_verify": 0,
            })
        if args.max_batches:
            batch_list = batch_list[:args.max_batches]
        job = {
            "schema": "p0_2.batch_job/1",
            "name": "p0_2_paired",
            "bit": BIT, "ltx": LTX, "bitstream_sha256": expect_sha,
            "iq_base": "0x00000000", "rec_base": "0x00040000",
            "bridge_base": "0x00080000", "dma_base": "0x00090000",
            "rx_base": "0x000A0000", "status_base": "0x000B0000",
            "rec_bytes": REC_BYTES, "rec_mask": REC_MASK, "drain_cycles": 20000,
            "settle_ms": 5, "end_timeout_ms": 20000, "dma_timeout_ms": 20000,
            "poll_interval_ms": POLL_MS, "max_batches": int(args.max_batches or 0),
            "reg_writes": build_reg_writes(16200 * 4, REC_BYTES),
            "csv_file": os.path.join(PAIRED_DIR, "paired_batches.csv"),
            "jsonl_file": os.path.join(PAIRED_DIR, "paired_runs.jsonl"),
            "record_export_dir": PAIRED_DIR,
            "dma_clean_restart": 1,
            "paired_csv_file": os.path.join(PAIRED_DIR, "paired_fcs_flags.csv"),
            "batches": batch_list,
        }
        job_path = os.path.join(PAIRED_DIR, "paired_job.json")
        H.write_json(job_path, job)
        summary["job_file"] = job_path
        summary["batches"] = len(batch_list)
        log("job ready: %d batches (REC_MASK=0x%02x), job=%s" % (len(batch_list), REC_MASK, job_path))

        if args.prepare_only:
            summary["status"] = "PREPARED"
            H.write_json(summary_path, summary)
            print("PREPARED: job + IQ files ready (%d batches), no Vivado run requested" % len(batch_list))
            return 3
        if not args.dry:
            if not os.path.isfile(BIT) or H.sha256_file(BIT).lower() != expect_sha:
                raise FileNotFoundError("bitstream missing or sha256 mismatch: %s" % BIT)
        vivado = H.find_vivado(args.vivado)
        tcl = os.path.join(HERE, "board_per_batch.tcl")
        run_name = "paired_per" if not args.dry else "paired_per_dry"
        tcl_args = ["-job", job_path, "-outdir", PAIRED_DIR, "-name", run_name,
                    "-url", args.url]
        if args.cable:
            tcl_args += ["-cable", args.cable]
        if args.dry:
            tcl_args += ["-dry", "1"]
        vlog = os.path.join(PAIRED_DIR, run_name + "_vivado.log")
        launcher = H.write_launcher(vivado=vivado, tcl_script=tcl, tcl_args=tcl_args,
                                    outdir=PAIRED_DIR, name=run_name, log_path=vlog)
        summary["launcher"] = launcher
        summary["vivado_log"] = vlog
        if args.dry:
            log("running DRY validation (no hardware access)")
            run = H.run_launcher(launcher, 300.0, vlog)
            tclres = H.parse_result_json(H.read_text(vlog))
            summary["tcl_result"] = tclres
            summary["status"] = "DRY_RUN" if (tclres or {}).get("status") == "DRY_RUN" else "ERROR"
            summary["error"] = (tclres or {}).get("error", "")
            summary["wall_s"] = round(time.time() - t0, 2)
            H.write_json(summary_path, summary)
            print("RESULT: %s" % summary["status"])
            return 0 if summary["status"] == "DRY_RUN" else 1

        # one hw_axi session, hw_server managed here
        hw = RPC.ensure_hw_server(os.path.join(PAIRED_DIR, "hw_server.log"), vivado)
        summary["hw_server_started_by_driver"] = hw is not None
        try:
            log("hw_server ready; ONE hw_axi session for %d paired batches" % len(batch_list))
            run = H.run_launcher(launcher, args.timeout_s, vlog)
            tclres = H.parse_result_json(H.read_text(vlog))
        finally:
            RPC.stop_hw_server(hw)
        summary["vivado"] = {"launcher": launcher, "log": vlog, "exit_code": run["exit_code"],
                             "timed_out": run["timed_out"], "elapsed_s": run["elapsed_s"],
                             "timeout_s": args.timeout_s}
        summary["tcl_result"] = tclres

        status = "ERROR"
        error = ""
        if run["timed_out"]:
            status = "TIMEOUT"
            error = "hard timeout"
        elif tclres is None:
            error = "no RESULT_JSON"
        else:
            status = str(tclres.get("status", "ERROR"))
            error = str(tclres.get("error", ""))
            if status not in ("PASS", "FAIL", "ERROR"):
                status = "ERROR"

        # ---- verify outputs ----
        flags_csv = job["paired_csv_file"]
        flag_rows = []
        if os.path.isfile(flags_csv):
            with open(flags_csv, "r", encoding="utf-8", newline="") as fh:
                flag_rows = list(csv.DictReader(fh))
        expected_packets = sum(int(b["expected_pkts"]) for b in batch_list)
        rec_files = []
        for b in batch_list:
            p = os.path.join(PAIRED_DIR, b["case_id"] + "_fcs_records.txt")
            if not os.path.isfile(p):
                status = "FAIL"
                error = (error + "; " if error else "") + "missing %s" % p
                continue
            with open(p, "r", encoding="ascii") as fh:
                lines = [ln.strip() for ln in fh if ln.strip()]
            rec_files.append({"case_id": b["case_id"], "file": p, "records": len(lines),
                              "sha256": H.sha256_file(p),
                              "fcs_records": sum(1 for ln in lines if (int(ln, 16) >> 60) & 0xF == 2),
                              "last_is_end": bool(lines) and ((int(lines[-1], 16) >> 60) & 0xF == 15)})
            if not rec_files[-1]["last_is_end"] or rec_files[-1]["fcs_records"] != 10:
                status = "FAIL"
                error = (error + "; " if error else "") + "bad record export for %s" % b["case_id"]
        if len(flag_rows) != expected_packets:
            if status == "PASS":
                status = "FAIL"
            error = (error + "; " if error else "") + "paired CSV has %d rows, expected %d" % (len(flag_rows), expected_packets)
        per_point = {}
        for row in flag_rows:
            key = "%s_snr%s" % (row["point"].split("_snr")[0], row["snr_db"])
            agg = per_point.setdefault(key, {"point": key, "packets": 0, "fcs_ok": 0, "sample_indices": []})
            agg["packets"] += 1
            agg["fcs_ok"] += int(row["fcs_ok"])
        for p in per_point.values():
            p["fcs_ok_flags"] = None
            p["per"] = round(1.0 - float(p["fcs_ok"]) / p["packets"], 6) if p["packets"] else None
        summary.update({
            "status": status, "error": error,
            "wall_s": round(time.time() - t0, 2), "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "batches_passed": (tclres or {}).get("batches_passed"),
            "batches_failed": (tclres or {}).get("batches_failed"),
            "paired_csv_rows": len(flag_rows),
            "expected_packets": expected_packets,
            "paired_csv_sha256": H.sha256_file(flags_csv) if os.path.isfile(flags_csv) else "",
            "record_files": rec_files,
            "per_point": list(per_point.values()),
            "paired_batches_csv": job["csv_file"],
            "paired_runs_jsonl": job["jsonl_file"],
            "paired_batches_csv_sha256": H.sha256_file(job["csv_file"]) if os.path.isfile(job["csv_file"]) else "",
            "paired_runs_jsonl_sha256": H.sha256_file(job["jsonl_file"]) if os.path.isfile(job["jsonl_file"]) else "",
        })
        H.write_json(summary_path, summary)
        print("")
        print("RESULT: %s  batches=%s/%s wall=%.1fs  fcs_rows=%d/%d"
              % (status, (tclres or {}).get("batches_passed"), len(batch_list),
                 summary["wall_s"], len(flag_rows), expected_packets))
        for p in summary["per_point"]:
            print("  %-12s packets=%d FCS_OK=%d PER=%.4f" % (p["point"], p["packets"], p["fcs_ok"], p["per"]))
        print("  paired flags CSV: %s" % flags_csv)
        print("  records dir    : %s" % PAIRED_DIR)
        print("  summary        : %s" % summary_path)
        return 0 if status == "PASS" else 1
    except Exception as exc:
        import traceback
        summary["status"] = "ERROR"
        summary["error"] = str(exc)
        summary["traceback"] = traceback.format_exc()[-2500:]
        summary["wall_s"] = round(time.time() - t0, 2)
        H.write_json(summary_path, summary)
        print("ERROR:", exc)
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())

