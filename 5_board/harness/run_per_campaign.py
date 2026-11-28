#!/usr/bin/env python
"""run_per_campaign.py -- P0-2 board PER campaign driver (8 SNR points x 200 pkts).

Builds the harness/board_per_batch.tcl job from
5_board/per_campaign/cases_p0_2_per_200.json, validates every stimulus
(sha256 + sample count), generates the IQ word files, runs ONE batch-Vivado
hw_axi session (bitstream programmed once, all batches inside it) with a hard
wall-clock timeout, then verifies board_per_batches.csv / board_per_runs.jsonl
and writes summary.json.

Inputs that git does not track:
  * the IQ cohort (release asset iq_cohort_8x200), extracted to 5_board/per_campaign/iq_cohort/
    (or give --cohort-dir DIR, or set $RGBRN_COHORT); needed by every mode that reads stimuli;
  * the bitstream zcu102_jtag_full.bit (not distributed: your own build, with --expect-bit-sha256; its SHA-256 is
    checked), in 5_board/bitstreams/ (or $RGBRN_BITSTREAM_DIR); not needed for --prepare-only.
Run products go to <repo>/work/board_per (git-ignored) unless --outdir is given, so the
recorded results shipped in 5_board/per_campaign/ are never overwritten.

The Tcl side asserts per batch: PKTS==expected (10), UNDERFLOW==0, DROPS==0,
SAMPLES==16200, bridge ID==0x0FD12409; a failing batch is recorded and the
campaign continues.

Usage:
  python run_per_campaign.py [--cases JSON] [--outdir DIR] [--cohort-dir DIR]
         [--timeout-s 1800] [--max-batches N] [--dry] [--prepare-only]
         [--cable SERIAL]   (default: $RGBRN_JTAG_SERIAL; empty = first cable)
         [--vivado PATH]

--prepare-only validates the case list, the stimuli (sha256, sample counts) and builds
the job + IQ word files; it starts neither Vivado nor hw_server and needs no bitstream.
--dry additionally runs the batch Tcl with "-dry 1" in Vivado (no hardware access).

Exit codes: 0 PASS, 1 FAIL, 2 TIMEOUT/ERROR, 3 DRY_RUN/PREPARED.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hwaxi_run as H  # noqa: E402
import board_case as BC  # noqa: E402

ROOT = BC.REPO                                       # repository root
PER_DIR = os.path.join(ROOT, "5_board", "per_campaign")   # recorded results + case lists (tracked)
DEFAULT_OUT = os.path.join(ROOT, "work", "board_per")     # run products (git-ignored)
DEFAULT_COHORT = os.environ.get("RGBRN_COHORT") or os.path.join(PER_DIR, "iq_cohort")

DEFAULT_CASES = os.path.join(PER_DIR, "cases_p0_2_per_200.json")
DEFAULT_BIT = BC.DEFAULT_BIT
DEFAULT_LTX = BC.DEFAULT_LTX
BIT_SHA256 = "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1"   # recorded paper bitstream
EXPECT_FILE_SHA256 = ""        # --expect-bit-sha256: hash of your own build, required of the bitstream file instead
PORT = 3121


def find_hw_server(vivado: str | None = None) -> str:
    """hw_server.bat: $HW_SERVER_BAT, then PATH, then the bin folder of the selected Vivado.

    The selected Vivado is the one of hwaxi_run.find_vivado(vivado): the --vivado value of the driver, else $VIVADO /
    $CF_VIVADO / $HWAXI_VIVADO, else vivado on PATH.  A --vivado value that names no launcher is an error.  The bare
    name is returned when none of these places holds hw_server."""
    env = os.environ.get("HW_SERVER_BAT", "").strip().strip('"')
    if env:
        return env
    found = shutil.which("hw_server.bat") or shutil.which("hw_server")
    if found:
        return found
    try:
        launcher = H.find_vivado(vivado)
    except FileNotFoundError:
        if vivado:
            raise
        return "hw_server.bat"
    candidate = os.path.join(os.path.dirname(launcher), "hw_server.bat")
    return candidate if os.path.isfile(candidate) else "hw_server.bat"


# register sequence for one PER batch: tb_system.sv order, REC_MASK=0 (END only),
# S2MM rec_bytes=4096, MM2S = 4*16200 bytes.  DMASR write-1-to-clear entries make
# the idle poll meaningful for every batch.
def build_reg_writes(rec_bytes: int, mm2s_bytes: int) -> list:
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
        ("bridge_rec_mask", 0x00080018, 0x00000000),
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


def sha256_file(path: str) -> str:
    return H.sha256_file(path)


def port_open(port: int = PORT) -> bool:
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.5)
        s.close()
        return True
    except OSError:
        return False


def ensure_hw_server(log_path: str, vivado: str | None = None):
    """Start hw_server if localhost:3121 is closed; return the Popen of the instance started here, else None.
    `vivado` is the --vivado value (or the resolved launcher) of the driver; see find_hw_server."""
    if port_open():
        return None
    hw_server = find_hw_server(vivado)
    if not os.path.isfile(hw_server) and not shutil.which(hw_server):
        raise RuntimeError("hw_server.bat not found: %s (set HW_SERVER_BAT, put hw_server on PATH, or select a Vivado "
                           "whose bin folder holds it: --vivado or VIVADO)" % hw_server)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log = open(log_path, "ab")
    creationflags = 0x08000000 if os.name == "nt" else 0
    # one command string: with /s cmd removes only the outer quotes, so both paths may contain spaces
    proc = subprocess.Popen(
        'cmd.exe /d /s /c ""%s" -L "%s""' % (hw_server, log_path),
        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    for _ in range(120):
        if port_open():
            return proc
        time.sleep(0.5)
    stop_hw_server(proc)
    raise RuntimeError("hw_server did not open localhost:%d within 60 s" % PORT)


def stop_hw_server(proc) -> None:
    """Stop the hw_server this driver started (the process tree below `proc`); an hw_server
    that was already running (another session, the user's own) is never touched."""
    if proc is None:
        return
    try:
        H.kill_tree(proc.pid)
    except Exception:
        pass


def resolve_stimulus(stim: str, cases_dir: str, cohort_dir: str) -> str:
    """Stimulus paths in the case list are relative to the case-list directory and start
    with "iq_cohort/"; --cohort-dir / $RGBRN_COHORT replaces that prefix."""
    if os.path.isabs(stim):
        return stim
    norm = stim.replace("\\", "/")
    if norm.startswith("iq_cohort/"):
        return os.path.normpath(os.path.join(cohort_dir, norm[len("iq_cohort/"):]))
    return os.path.normpath(os.path.join(cases_dir, norm))


def load_and_validate(cases_path: str, need_bitstream: bool = True) -> dict:
    with open(cases_path, "r", encoding="utf-8") as fh:
        cases = json.load(fh)
    if cases.get("schema") != "p0_2.board_per_cases/1":
        raise ValueError("unexpected case schema: %r" % cases.get("schema"))
    batches = cases.get("cases") or []
    if len(batches) != int(cases.get("total_batches", -1)):
        raise ValueError("case count %d != total_batches %r" % (len(batches), cases.get("total_batches")))
    if str(cases.get("bitstream_sha256", "")).lower() != BIT_SHA256:
        raise ValueError("case list bitstream_sha256 does not match the fixed bitstream")
    if need_bitstream:
        if not os.path.isfile(DEFAULT_BIT):
            raise FileNotFoundError("bitstream missing: %s (not distributed, build it; see 5_board/bitstreams/ASSETS.md)"
                                    % DEFAULT_BIT)
        if sha256_file(DEFAULT_BIT).lower() != (EXPECT_FILE_SHA256 or BIT_SHA256):
            raise ValueError("bitstream sha256 mismatch (bitstream changed? for your own build pass --expect-bit-sha256)")
    points = {}
    for b in batches:
        key = (int(b["mcs"]), float(b["snr_db"]))
        points.setdefault(key, []).append(b)
    for key, blist in points.items():
        if len(blist) != int(cases.get("batches_per_point", 20)):
            raise ValueError("point %r has %d batches, expected %d"
                             % (key, len(blist), cases.get("batches_per_point", 20)))
    return cases


def prepare_iq_and_batches(cases: dict, workdir: str, log, cases_dir: str = PER_DIR,
                           cohort_dir: str = DEFAULT_COHORT) -> tuple:
    """Validate stimuli (sha256 + sample count), generate IQ word files."""
    iqdir = os.path.join(workdir, "iq_words")
    os.makedirs(iqdir, exist_ok=True)
    batches = []
    cases_json_sample_mismatch = []
    seen_point = set()
    for b in cases["cases"]:
        cid = b["case_id"]
        stim = resolve_stimulus(b["stimulus"], cases_dir, cohort_dir)
        if not os.path.isfile(stim):
            raise FileNotFoundError("stimulus missing for %s: %s (IQ cohort release asset, see "
                                    "5_board/per_campaign/README.md)" % (cid, stim))
        got = sha256_file(stim)
        want = str(b["stimulus_sha256"]).lower()
        if got.lower() != want:
            raise ValueError("stimulus sha256 mismatch for %s: %s != %s" % (cid, got, want))
        samples = BC.parse_stimulus(stim)
        n = len(samples)
        # Cross-check against the asset packet manifest: samples should equal
        # n_packets * stride_samples for these retained assets.
        manifest = os.path.join(os.path.dirname(stim), "packet_manifest.json")
        if os.path.isfile(manifest):
            with open(manifest, "r", encoding="utf-8") as mfh:
                pm = json.load(mfh)
            npk = len(pm.get("packets") or [])
            stride = int(pm.get("stride_samples") or 0)
            if npk and stride and npk * stride != n:
                raise ValueError("%s: %d samples does not match manifest %d packets x %d stride"
                                 % (cid, n, npk, stride))
        if n < 16200 or n > BC.IQ_MAX_WORDS:
            raise ValueError("%s: %d samples out of range" % (cid, n))
        iq_file = os.path.join(iqdir, cid + ".hex")
        words = BC.write_iq_hex(iq_file, samples)
        if len(words) != n or os.path.getsize(iq_file) != n * 9:
            raise ValueError("%s IQ word file malformed" % cid)
        point = "%s_snr%s" % (b.get("asset_tag", "m%d" % int(b["mcs"])), b["snr_db"])
        point = "m%d_snr%s" % (int(b["mcs"]), ("%g" % float(b["snr_db"])))
        full = point not in seen_point
        seen_point.add(point)
        cases_json_samples = int(b["samples"])
        if cases_json_samples != n:
            cases_json_sample_mismatch.append({
                "case_id": cid, "cases_json_samples": cases_json_samples,
                "actual_samples": n, "cases_json_iq_bytes": int(b.get("iq_bytes", 0)),
                "actual_iq_bytes": 4 * n,
            })
        batches.append({
            "case_id": cid,
            "point": point,
            "mcs": int(b["mcs"]),
            "snr_db": float(b["snr_db"]),
            "batch": int(b["batch"]),
            "stimulus": stim,
            "stimulus_sha256": want,
            "iq_words_file": os.path.abspath(iq_file),
            "samples": n,
            "iq_bytes": 4 * n,
            "mm2s_bytes": 4 * n,
            "cases_json_samples": cases_json_samples,
            "expected_pkts": int(b["expected_pkts"]),
            "full_verify": 1 if full else 0,
        })
    log("stimuli validated + IQ word files generated: %d batches, %d points, %d full-readback checks"
        % (len(batches), len(seen_point), len(seen_point)))
    if cases_json_sample_mismatch:
        uniq = sorted(set((m["cases_json_samples"], m["actual_samples"]) for m in cases_json_sample_mismatch))
        log("WARNING: cases JSON samples field disagrees with the retained asset for %d batches: %s "
            "(using the actual asset length; per-batch MM2S length follows it)"
            % (len(cases_json_sample_mismatch), uniq))
    return batches, len(seen_point), cases_json_sample_mismatch


def build_job(batches, outdir, max_batches) -> dict:
    mm2s_bytes = 16200 * 4
    rec_bytes = 4096
    job = {
        "schema": "p0_2.batch_job/1",
        "name": "p0_2_per_200",
        "bit": DEFAULT_BIT,
        "ltx": DEFAULT_LTX,
        "bitstream_sha256": EXPECT_FILE_SHA256 or BIT_SHA256,
        "iq_base": "0x00000000",
        "rec_base": "0x00040000",
        "bridge_base": "0x00080000",
        "dma_base": "0x00090000",
        "rx_base": "0x000A0000",
        "status_base": "0x000B0000",
        "rec_bytes": rec_bytes,
        "rec_mask": 0,
        "drain_cycles": 20000,
        "settle_ms": 5,
        "end_timeout_ms": 20000,
        "dma_timeout_ms": 20000,
        "poll_interval_ms": 2,
        "max_batches": int(max_batches or 0),
        "samples_policy": "per batch from the retained stimulus (16200 MCS7, 21000 MCS3); cases JSON samples field is advisory",
        "reg_writes": build_reg_writes(rec_bytes, mm2s_bytes),
        "csv_file": os.path.join(outdir, "board_per_batches.csv"),
        "jsonl_file": os.path.join(outdir, "board_per_runs.jsonl"),
        "batches": batches,
    }
    return job


def read_csv_rows(path: str) -> list:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def read_jsonl(path: str) -> list:
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def point_summary(batches_meta, rows_jsonl) -> list:
    by_point = {}
    for b, r in zip(batches_meta, rows_jsonl):
        p = b["point"]
        agg = by_point.setdefault(p, {
            "point": p, "mcs": b["mcs"], "snr_db": b["snr_db"],
            "batches": 0, "batches_pass": 0, "packets": 0, "packets_expected": 0,
            "fcs_ok": 0, "underflow": 0, "drops": 0, "samples": 0,
            "records": 0, "status": "PASS", "failing_batches": [],
        })
        agg["batches"] += 1
        agg["packets_expected"] += int(b["expected_pkts"])
        agg["packets"] += int(r.get("packets", -1))
        agg["fcs_ok"] += int(r.get("fcs_ok", -1))
        agg["underflow"] += int(r.get("underflow", -1))
        agg["drops"] += int(r.get("drops", -1))
        agg["samples"] += int(r.get("samples", -1))
        agg["records"] += int(r.get("records", -1))
        if str(r.get("status")) == "PASS":
            agg["batches_pass"] += 1
        else:
            agg["status"] = "FAIL"
            agg["failing_batches"].append(r.get("case_id"))
    out = []
    for p in sorted(by_point, key=lambda k: (by_point[k]["mcs"], by_point[k]["snr_db"])):
        agg = by_point[p]
        if agg["batches_pass"] != agg["batches"]:
            agg["status"] = "FAIL"
        agg["per"] = round(1.0 - (float(agg["fcs_ok"]) / agg["packets"]), 6) if agg["packets"] > 0 else None
        out.append(agg)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P0-2 board PER campaign (single hw_axi session)")
    ap.add_argument("--cases", default=DEFAULT_CASES)
    ap.add_argument("--outdir", default=DEFAULT_OUT,
                    help="run products (default: <repo>/work/board_per)")
    ap.add_argument("--cohort-dir", default=DEFAULT_COHORT,
                    help="directory that replaces the 'iq_cohort/' prefix of the case-list stimulus paths")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--timeout-s", type=float, default=1800.0)
    ap.add_argument("--max-batches", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--prepare-only", action="store_true")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""),
                    help="JTAG cable serial substring (default: $RGBRN_JTAG_SERIAL, "
                         "empty = first/only cable)")
    ap.add_argument("--url", default="localhost:3121")
    ap.add_argument("--device", default="xczu9*")
    ap.add_argument("--vivado", default=None)
    ap.add_argument("--expect-bit-sha256", default="",
                    help="SHA-256 that the bitstream file must have (default: the recorded paper bitstream); use it for your own build")
    args = ap.parse_args(argv)
    global EXPECT_FILE_SHA256
    EXPECT_FILE_SHA256 = args.expect_bit_sha256.strip().lower()
    if EXPECT_FILE_SHA256 and not re.fullmatch(r"[0-9a-f]{64}", EXPECT_FILE_SHA256):
        ap.error("--expect-bit-sha256 needs 64 hexadecimal digits")

    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    t0 = time.time()
    outdir = os.path.abspath(args.outdir)
    workdir = os.path.abspath(args.workdir or os.path.join(outdir, "harness"))
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(workdir, exist_ok=True)
    log_path = os.path.join(workdir, "per_campaign_console.log")
    summary_path = os.path.join(outdir, "summary.json")

    def log(msg):
        line = "%s %s" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg)
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    log("P0-2 PER campaign start: outdir=%s" % outdir)
    summary = {
        "schema": "p0_2.board_per_summary/1",
        "status": "ERROR",
        "generated": started,
        "case_list": os.path.abspath(args.cases),
        "case_list_sha256": sha256_file(args.cases),
        "bitstream": DEFAULT_BIT,
        "bitstream_sha256": EXPECT_FILE_SHA256 or BIT_SHA256,
        "ltx": DEFAULT_LTX,
        "outdir": outdir,
        "command": " ".join([sys.executable, os.path.abspath(__file__)] + sys.argv[1:]),
        "error": "",
    }
    try:
        cases = load_and_validate(args.cases, need_bitstream=not args.prepare_only)
        batches, npoints, sample_mismatches = prepare_iq_and_batches(
            cases, workdir, log, os.path.dirname(os.path.abspath(args.cases)), args.cohort_dir)
        job = build_job(batches, outdir, args.max_batches)
        job_path = os.path.join(workdir, "per_campaign_job.json")
        H.write_json(job_path, job)
        summary.update({
            "points": npoints,
            "batches_total": len(batches),
            "batches_planned": (args.max_batches if 0 < args.max_batches < len(batches) else len(batches)),
            "job_file": job_path,
            "csv_file": job["csv_file"],
            "jsonl_file": job["jsonl_file"],
            "reg_writes": len(job["reg_writes"]),
            "cases_json_sample_mismatches": sample_mismatches,
        })
        log("job ready: %s (%d batches, %d points, %d reg writes/batch)"
            % (job_path, len(batches), npoints, len(job["reg_writes"])))
        if args.max_batches:
            batches = batches[:args.max_batches]
            log("limited run: %d batches (--max-batches)" % len(batches))

        if args.prepare_only:
            summary["status"] = "PREPARED"
            H.write_json(summary_path, summary)
            print("PREPARED: job + IQ files ready, no Vivado run requested")
            return 3

        vivado = H.find_vivado(args.vivado)
        tcl_script = os.path.join(HERE, "board_per_batch.tcl")
        run_name = "per_campaign" if not args.dry else "per_campaign_dry"
        tcl_args = ["-job", job_path, "-outdir", outdir, "-name", run_name,
                    "-url", args.url, "-device", args.device]
        if args.cable:
            tcl_args += ["-cable", args.cable]
        if args.dry:
            tcl_args += ["-dry", "1"]
        vlog = os.path.join(workdir, run_name + "_vivado.log")
        launcher = H.write_launcher(vivado=vivado, tcl_script=tcl_script, tcl_args=tcl_args,
                                    outdir=workdir, name=run_name, log_path=vlog)
        summary["launcher"] = launcher
        summary["vivado_log"] = vlog
        if args.dry:
            log("running batch Vivado DRY validation (no hardware access)")
            run = H.run_launcher(launcher, 300.0, vlog)
            text = H.read_text(vlog)
            tclres = H.parse_result_json(text)
            summary["tcl_result"] = tclres
            summary["vivado"] = {"exit_code": run["exit_code"], "timed_out": run["timed_out"],
                                 "elapsed_s": run["elapsed_s"]}
            summary["status"] = "DRY_RUN" if (tclres or {}).get("status") == "DRY_RUN" else "ERROR"
            summary["error"] = (tclres or {}).get("error", "")
            H.write_json(summary_path, summary)
            print("RESULT: %s" % summary["status"])
            return 0 if summary["status"] == "DRY_RUN" else 1

        hw = ensure_hw_server(os.path.join(workdir, "hw_server.log"), vivado)
        summary["hw_server_started_by_driver"] = hw is not None
        try:
            log("hw_server ready; starting ONE hw_axi session for %d batches (hard timeout %.0f s)"
                % (len(batches), args.timeout_s))
            run = H.run_launcher(launcher, args.timeout_s, vlog)
            text = H.read_text(vlog)
            tclres = H.parse_result_json(text)
        finally:
            stop_hw_server(hw)
        summary["vivado"] = {
            "launcher": launcher, "log": vlog, "exit_code": run["exit_code"],
            "timed_out": run["timed_out"], "elapsed_s": run["elapsed_s"],
            "timeout_s": args.timeout_s,
        }
        summary["tcl_result"] = tclres

        # ---- post-process ----
        status = "ERROR"
        error = ""
        if run["timed_out"]:
            status = "TIMEOUT"
            error = "batch Vivado exceeded the hard timeout of %.0f s" % args.timeout_s
        elif tclres is None:
            error = "no RESULT_JSON in the Vivado log (exit %r)" % (run["exit_code"],)
        else:
            status = str(tclres.get("status", "ERROR"))
            error = str(tclres.get("error", ""))
            if status not in ("PASS", "FAIL", "ERROR"):
                status = "ERROR"
        csv_rows = []
        jsonl_rows = []
        if os.path.isfile(job["csv_file"]) and os.path.isfile(job["jsonl_file"]):
            try:
                csv_rows = read_csv_rows(job["csv_file"])
                jsonl_rows = read_jsonl(job["jsonl_file"])
            except (OSError, ValueError) as exc:
                status = "ERROR"
                error = (error + "; " if error else "") + "cannot read campaign outputs: %s" % exc
        expected_rows = len(batches)
        if len(csv_rows) != expected_rows or len(jsonl_rows) != expected_rows:
            if status == "PASS":
                status = "FAIL"
            error = (error + "; " if error else "") + (
                "row count mismatch: csv=%d jsonl=%d expected=%d"
                % (len(csv_rows), len(jsonl_rows), expected_rows))
        failing = [r.get("case_id") for r in jsonl_rows if str(r.get("status")) != "PASS"]
        if failing:
            status = "FAIL"
            error = (error + "; " if error else "") + "%d failing batches: %s" % (
                len(failing), ", ".join(failing[:10]) + ("..." if len(failing) > 10 else ""))
        points = point_summary(batches, jsonl_rows[:len(batches)]) if jsonl_rows else []
        packets_total = sum(int(r.get("packets", 0)) for r in jsonl_rows)
        packets_expected = sum(int(b["expected_pkts"]) for b in batches)
        summary.update({
            "status": status,
            "error": error,
            "wall_s": round(time.time() - t0, 2),
            "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "totals": {
                "points": npoints,
                "batches": len(csv_rows),
                "batches_passed": len(csv_rows) - len(failing),
                "batches_failed": len(failing),
                "packets": packets_total,
                "packets_expected": packets_expected,
                "underflow_total": sum(int(r.get("underflow", 0)) for r in jsonl_rows),
                "drops_total": sum(int(r.get("drops", 0)) for r in jsonl_rows),
                "records_total": sum(int(r.get("records", 0)) for r in jsonl_rows),
            },
            "points": points,
            "failing_batches": jsonl_rows and [r for r in jsonl_rows if str(r.get("status")) != "PASS"] or [],
            "csv_rows": len(csv_rows),
            "jsonl_rows": len(jsonl_rows),
            "csv_sha256": sha256_file(job["csv_file"]) if os.path.isfile(job["csv_file"]) else "",
            "jsonl_sha256": sha256_file(job["jsonl_file"]) if os.path.isfile(job["jsonl_file"]) else "",
            "hwaxi_log": os.path.join(outdir, run_name + "_hwaxi.log"),
            "tcl_result_file": os.path.join(outdir, run_name + "_result.json"),
        })
        H.write_json(summary_path, summary)
        print("")
        print("RESULT: %s   batches=%d passed=%d failed=%d  packets=%d/%d  wall=%.1fs"
              % (status, len(csv_rows), len(csv_rows) - len(failing), len(failing),
                 packets_total, packets_expected, summary["wall_s"]))
        for p in points:
            print("  point %-12s mcs=%d snr=%-4g batches=%d packets=%d FCS_OK=%d PER=%.4f status=%s"
                  % (p["point"], p["mcs"], p["snr_db"], p["batches"], p["packets"],
                     p["fcs_ok"], p["per"] if p["per"] is not None else -1, p["status"]))
        if failing:
            print("  failing batches: %s" % ", ".join(failing[:20]))
        print("  csv:  %s" % job["csv_file"])
        print("  jsonl:%s" % job["jsonl_file"])
        print("  summary: %s" % summary_path)
        if status == "PASS":
            return 0
        if status == "TIMEOUT":
            return 2
        return 1
    except Exception as exc:  # noqa: BLE001 - the driver must always write a summary
        import traceback
        summary["status"] = "ERROR"
        summary["error"] = str(exc)
        summary["traceback"] = traceback.format_exc()[-3000:]
        summary["wall_s"] = round(time.time() - t0, 2)
        H.write_json(summary_path, summary)
        print("ERROR: %s" % exc)
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())

