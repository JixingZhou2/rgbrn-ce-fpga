#!/usr/bin/env python
"""self_test.py -- self test of the JTAG-to-AXI harness that needs NO board.

Covers:
  * board_case.py stimulus parsing (tb_system.sv semantics), IQ word packing,
    default register sequence, job JSON construction, records file validation,
  * board_case.py --no-run end to end (real subprocess, files on disk),
  * hwaxi_run.py launcher/hard-timeout/RESULT_JSON parsing,
  * (optional, if tkinter's embedded Tcl 8.6 is available) a full -dry 1
    execution of board_case_hwaxi.tcl and smoke_check.tcl in a Tcl
    interpreter, which parses and validates the complete Tcl flow without
    Vivado or the board.  Without tkinter these checks are reported as SKIP.

Usage:
  python self_test.py [--keep]

Exit code 0 only if every check that ran passes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hwaxi_run as H  # noqa: E402
import board_case as B  # noqa: E402

RUNS = B.HARNESS_RUNS          # <repo>/work/board_runs (git-ignored)

FAILS = []
PASSES = []
SKIPS = []


def check(name, cond, detail=""):
    if cond:
        PASSES.append(name)
        print("PASS  %-38s %s" % (name, detail))
    else:
        FAILS.append(name)
        print("FAIL  %-38s %s" % (name, detail))


def skip(name, reason):
    SKIPS.append(name)
    print("SKIP  %-38s %s" % (name, reason))


def tcl_missing() -> str:
    """'' when this Python has a usable embedded Tcl, else why not."""
    try:
        import tkinter

        tkinter.Tcl()
    except Exception as exc:  # noqa: BLE001
        return "tkinter / Tcl not available: %s" % exc
    return ""


def make_stimulus(path):
    lines = [
        "# synthetic stimulus for the harness self test",
        "",
        "5 7",
        "-32768 32767",
        "32767 -32768",
        "10 20 xyz",
        "1 2 3",
        "42",
        "garbage here",
        "  8   -9",
        "100 200 junk 300",
        "-1 -2",
        "",
    ]
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return [
        (5, 7),
        (-32768, 32767),
        (32767, -32768),
        (10, 20),
        (8, -9),
        (100, 200),
        (-1, -2),
    ]


def test_stimulus(rundir):
    stim = os.path.join(rundir, "synthetic_stim.txt")
    expected = make_stimulus(stim)
    got = B.parse_stimulus(stim)
    check("parse_stimulus count", len(got) == len(expected), "got %d expected %d" % (len(got), len(expected)))
    check("parse_stimulus values", got == expected, "got %r" % (got,))
    capped = B.parse_stimulus(stim, 3)
    check("parse_stimulus max_samples", capped == expected[:3], "got %r" % (capped,))
    iq = os.path.join(rundir, "synthetic_iq.hex")
    words = B.write_iq_hex(iq, got)
    want = [0x00050007, 0x80007FFF, 0x7FFF8000, 0x000A0014, 0x0008FFF7, 0x006400C8, 0xFFFFFFFE]
    check("iq_word packing", words == want, "got %r" % ([hex(w) for w in words],))
    with open(iq, "r", encoding="ascii") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    check("iq hex file format", lines == ["%08x" % w for w in want], "%d lines" % len(lines))
    return stim, expected, iq, words


def test_sequence(words):
    addrs = {k: B._as_int(v) for k, v in B.ADDRESS_DEFAULTS.items()}
    seq = B.build_sequence(addrs, len(words), 262144, {})
    check("sequence length", len(seq) == 19, "%d register writes" % len(seq))
    by_name = {e["name"]: e for e in seq}
    check("sequence bridge reset", by_name["bridge_ctrl_reset"]["addr"] == "0x00080000"
          and by_name["bridge_ctrl_reset"]["value"] == "0x00000002",
          "%s <= %s" % (by_name["bridge_ctrl_reset"]["addr"], by_name["bridge_ctrl_reset"]["value"]))
    check("sequence rec mask", by_name["bridge_rec_mask"]["value"] == "0x000000be",
          by_name["bridge_rec_mask"]["value"])
    check("sequence drain", by_name["bridge_drain"]["value"] == "0x00004e20",
          by_name["bridge_drain"]["value"])
    check("sequence rx fc", by_name["rx_fc"]["value"] == "0x06a4e001", by_name["rx_fc"]["value"])
    check("sequence rx trigger", by_name["rx_trigger"]["value"] == "0x00000304", by_name["rx_trigger"]["value"])
    check("sequence rx sym", by_name["rx_sym"]["value"] == "0x00000016", by_name["rx_sym"]["value"])
    # tb_system.sv:363/364 authority: +0x04 = 0x00000001, +0x08 = 0x00400000
    check("sequence rx +0x04 slv_reg1", by_name["rx_slv_reg1_smoothing"]["addr"] == "0x000a0004"
          and by_name["rx_slv_reg1_smoothing"]["value"] == "0x00000001",
          "%s <= %s (tb_system.sv:363)" % (by_name["rx_slv_reg1_smoothing"]["addr"],
                                           by_name["rx_slv_reg1_smoothing"]["value"]))
    check("sequence rx +0x08 slv_reg2", by_name["rx_slv_reg2"]["addr"] == "0x000a0008"
          and by_name["rx_slv_reg2"]["value"] == "0x00400000",
          "%s <= %s (tb_system.sv:364)" % (by_name["rx_slv_reg2"]["addr"], by_name["rx_slv_reg2"]["value"]))
    check("sequence rx +0x0C sensitivity", by_name["rx_sensitivity"]["value"] == "0x00000064",
          by_name["rx_sensitivity"]["value"])
    check("sequence no legacy rx_cfgfreq", "rx_cfgfreq" not in by_name and "rx_fixedpoint" not in by_name,
          "old ambiguous names removed")
    # exact tb_system order: RX block, then bridge, then DMA S2MM, then MM2S
    names = [e["name"] for e in seq]
    order_ok = (names.index("rx_start_0") < names.index("bridge_ctrl_reset")
                < names.index("dma_s2mm_dmacr") < names.index("dma_mm2s_dmacr") < names.index("dma_mm2s_length"))
    check("sequence tb_system order", order_ok,
          "RX block < bridge < DMA S2MM < DMA MM2S")
    check("sequence rx +0x04 != +0x08 value", by_name["rx_slv_reg1_smoothing"]["value"] != by_name["rx_slv_reg2"]["value"],
          "reg1=1, reg2=0x00400000")
    # legacy override key must be rejected
    try:
        B.build_sequence(addrs, len(words), 262144, {"rx_config": {"cfgfreq": 0x00400000}})
        legacy_ok = False
    except ValueError as exc:
        legacy_ok = "slv_reg1" in str(exc)
    check("sequence rejects legacy cfgfreq override", legacy_ok, "ValueError with guidance")
    check("sequence dma s2mm first", seq.index(by_name["dma_s2mm_length"]) < seq.index(by_name["dma_mm2s_length"]),
          "S2MM armed before MM2S")
    check("sequence dma s2mm da", by_name["dma_s2mm_da"]["value"] == "0x00040000", by_name["dma_s2mm_da"]["value"])
    check("sequence dma s2mm len", by_name["dma_s2mm_length"]["value"] == "0x00040000",
          by_name["dma_s2mm_length"]["value"])
    check("sequence dma mm2s length", by_name["dma_mm2s_length"]["value"] == "0x%08x" % (4 * len(words)),
          by_name["dma_mm2s_length"]["value"])
    check("sequence mm2s sa", by_name["dma_mm2s_sa"]["value"] == "0x00000000", by_name["dma_mm2s_sa"]["value"])
    # every address is 32-bit hex
    ok = all(len(e["addr"]) == 10 and e["addr"].startswith("0x") for e in seq)
    check("sequence address format", ok, "all 0xXXXXXXXX")


def test_job(rundir, stim, words):
    import types

    case = {
        "schema": "board.case/1",
        "stimulus": stim,
        "max_samples": 64,
        "bit": "dummy.bit",
        "ltx": "dummy.ltx",
    }
    args = types.SimpleNamespace(name="selftest_job", bit="dummy.bit", ltx="dummy.ltx")
    iqf = os.path.join(rundir, "job_iq.hex")
    B.write_iq_hex(iqf, B.parse_stimulus(stim, 64))
    job = B.build_job(args, case, os.path.join(rundir, "case.json"), B.parse_stimulus(stim, 64), iqf, words)
    check("job schema", job["schema"] == "hwaxi.case/1", job["schema"])
    check("job sample count", job["sample_count"] == len(words), str(job["sample_count"]))
    check("job rec base", job["rec_base"] == "0x00040000", job["rec_base"])
    check("job run write", job["run_write"]["addr"] == "0x00080000" and job["run_write"]["value"] == "0x00000001",
          "%s <= %s" % (job["run_write"]["addr"], job["run_write"]["value"]))
    check("job end poll", job["end_poll"]["addr"] == "0x00080004" and job["end_poll"]["mask"] == "0x10",
          "%s mask %s" % (job["end_poll"]["addr"], job["end_poll"]["mask"]))
    check("job dma idle poll", job["dma_idle_poll"]["addr"] == "0x00090034"
          and job["dma_idle_poll"]["mask"] == "0x1002", "%s mask %s"
          % (job["dma_idle_poll"]["addr"], job["dma_idle_poll"]["mask"]))
    check("job s2mm length addr", job["s2mm_length_addr"] == "0x00090058", job["s2mm_length_addr"])
    check("job reg_writes", len(job["reg_writes"]) == 19, str(len(job["reg_writes"])))
    job_regs = {e["name"]: e for e in job["reg_writes"]}
    check("job rx slv_reg1 0x00000001", job_regs["rx_slv_reg1_smoothing"]["value"] == "0x00000001",
          job_regs["rx_slv_reg1_smoothing"]["value"])
    check("job rx slv_reg2 0x00400000", job_regs["rx_slv_reg2"]["value"] == "0x00400000",
          job_regs["rx_slv_reg2"]["value"])
    check("job first write is RX block", job["reg_writes"][0]["name"] == "rx_slv_reg1_smoothing",
          job["reg_writes"][0]["name"])
    check("job read_regs", len(job["read_regs"]) >= 20, str(len(job["read_regs"])))
    check("job settle >= 2ms", job["settle_ms"] >= 2, str(job["settle_ms"]))
    # JSON round trip
    txt = json.dumps(job)
    check("job json serialisable", json.loads(txt)["iq_base"] == "0x00000000", "%d bytes" % len(txt))
    return job


def test_records(rundir):
    path = os.path.join(rundir, "selftest_records.txt")
    samples = 7
    end = (0xF0 << 56) | ((samples & 0xFFFFFF) << 32) | samples
    recs = [0x700000E100000001, 0x7000017C00000002, 0x5000023700000000, end]
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        for r in recs:
            fh.write("%016x\n" % r)
    info = B.validate_records_file(path, 4, samples, True)
    check("records validate count", info["count"] == 4 and not info["error"], str(info.get("error")))
    check("records validate END record", info["end_record_ok"] is True, str(info.get("last")))
    check("records sha256", len(info["sha256"]) == 64, info["sha256"][:16] + "...")
    bad = os.path.join(rundir, "selftest_records_bad.txt")
    with open(bad, "w", encoding="ascii", newline="\n") as fh:
        fh.write("0000000000000001\n")
    info2 = B.validate_records_file(bad, 4, samples, True)
    check("records validate detects short file", info2["error"] != "", info2["error"])


def test_expectations():
    """Case 'expect' values are compared against the Tcl hardware facts."""
    tcl = {
        "reg_bridge_pkts": "0x0000000a",
        "reg_bridge_fcs_ok": "0x00000008",
        "reg_bridge_drops": "0x00000000",
        "reg_bridge_underflow": "0x00000000",
        "records": 2701,
        "s2mm_length": 21608,
        "sample_count": 16200,
    }
    expect = {"samples": 16200, "pkts": 10, "fcs_ok": 8, "drops": 0,
              "underflow": 0, "records": 2701, "s2mm_length": 21608}
    checks, fails = B.validate_expectations(expect, tcl)
    check("expectations all match", len(checks) == 7 and not fails, "%d checks, %d failures" % (len(checks), len(fails)))
    checks2, fails2 = B.validate_expectations({"fcs_ok": 8}, dict(tcl, reg_bridge_fcs_ok=7))
    check("expectations detect mismatch", len(fails2) == 1 and checks2[0]["status"] == "FAIL", fails2)
    # regression: the Tcl side emits register facts as 8-digit hex WITHOUT '0x'
    # (hardware run 2026-11-21 produced reg_bridge_pkts "0000000a",
    # reg_bridge_fcs_ok "00000008"; int(x, 0) cannot parse those).
    tcl_bare_hex = dict(tcl, reg_bridge_pkts="0000000a", reg_bridge_fcs_ok="00000008",
                        reg_bridge_drops="00000000", reg_bridge_underflow="00000000")
    checks3, fails3 = B.validate_expectations(expect, tcl_bare_hex)
    check("expectations bare-hex facts", len(checks3) == 7 and not fails3,
          "%d checks, %d failures" % (len(checks3), len(fails3)))
    check("parse_fact hex32/decimal", B.parse_fact("0000000a", "hex32") == 10
          and B.parse_fact("00003f48", "hex32") == 16200
          and B.parse_fact("16200", "dec") == 16200
          and B.parse_fact("2701", "dec") == 2701, "hex32 and decimal facts parse")


def test_comparator(rundir):
    """Run the golden comparator on golden-vs-golden (must PASS)."""
    golden = os.path.join(B.REPO, "5_board", "golden", "golden_m7_snr22_b000_records.txt")
    if not os.path.isfile(golden):
        check("comparator integration", False, "golden record file missing: %s" % golden)
        return
    outdir = os.path.join(rundir, "comparator")
    os.makedirs(outdir, exist_ok=True)
    info = B.run_comparator({"compare_case": "m7_snr22_b000"}, os.path.join(rundir, "case.json"),
                            golden, 16200, {"reg_bridge_drops": 0, "reg_bridge_underflow": 0}, outdir)
    ok = bool(info) and info.get("exit_code") == 0 and info.get("verdict") == "PASS"
    check("comparator integration (golden==golden)", ok,
          "verdict=%s exit=%s" % (info.get("verdict") if info else None, info.get("exit_code") if info else None))


def test_full_cases(rundir):
    """Both full-design case JSONs prepare correctly (no hardware, no Vivado)."""
    import glob

    cases = sorted(glob.glob(os.path.join(HERE, "cases", "*.json")))
    check("full case files exist", len(cases) >= 2, "%d case JSON" % len(cases))
    for path in cases:
        case = B.load_case(path)
        name = case.get("name") or os.path.basename(path)
        stim = B._resolve(case.get("stimulus", ""), [os.path.dirname(path), B.WORKSPACE, HERE], B.WORKSPACE)
        if not os.path.isfile(stim):
            check("full case %s stimulus" % name, False, "missing %s" % stim)
            continue
        outdir = os.path.join(rundir, "case_" + name)
        cmd = [sys.executable, os.path.join(HERE, "board_case.py"), "--case", path,
               "--outdir", outdir, "--name", name, "--no-run"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        check("full case %s prepare" % name, proc.returncode == 3, "exit %d" % proc.returncode)
        job_path = os.path.join(outdir, name + "_job.json")
        if os.path.isfile(job_path):
            with open(job_path, "r", encoding="utf-8") as fh:
                job = json.load(fh)
            check("full case %s samples" % name, job.get("sample_count") == 16200, str(job.get("sample_count")))
            check("full case %s reg writes" % name, len(job.get("reg_writes") or []) == 19,
                  str(len(job.get("reg_writes") or [])))
            check("full case %s full IQ verify" % name, job.get("verify_iq_full") == 1, str(job.get("verify_iq_full")))
            check("full case %s mm2s bytes" % name, job.get("dma_mm2s_length_bytes") == 64800,
                  str(job.get("dma_mm2s_length_bytes")))
            iq = job.get("iq_words_file", "")
            if os.path.isfile(iq):
                with open(iq, "r", encoding="ascii") as fh:
                    n = sum(1 for ln in fh if ln.strip())
                check("full case %s iq word file" % name, n == 16200, "%d lines" % n)
        res_path = os.path.join(outdir, "board_result.json")
        if os.path.isfile(res_path):
            with open(res_path, "r", encoding="utf-8") as fh:
                res = json.load(fh)
            exp = res.get("expected") or {}
            check("full case %s expectations recorded" % name,
                  exp.get("records") == 2701 and exp.get("s2mm_length") == 21608 and exp.get("samples") == 16200,
                  str(exp))


def test_board_case_prepare(rundir, stim, expected):
    case_path = os.path.join(rundir, "selftest_case.json")
    case = {
        "schema": "board.case/1",
        "name": "selftest_case",
        "stimulus": stim,
        "max_samples": 64,
        "bit": "dummy_full.bit",
        "ltx": "dummy_full.ltx",
    }
    H.write_json(case_path, case)
    outdir = os.path.join(rundir, "prepare_run")
    cmd = [sys.executable, os.path.join(HERE, "board_case.py"),
           "--case", case_path, "--outdir", outdir, "--name", "selftest_case", "--no-run"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    check("board_case --no-run exit", proc.returncode == 3, "exit %d" % proc.returncode)
    res_path = os.path.join(outdir, "board_result.json")
    check("board_result.json written", os.path.isfile(res_path), res_path)
    if os.path.isfile(res_path):
        with open(res_path, "r", encoding="utf-8") as fh:
            res = json.load(fh)
        check("board_result PREPARED", res.get("status") == "PREPARED", str(res.get("status")))
        check("board_result samples", res.get("samples") == len(expected), str(res.get("samples")))
        check("board_result iq sha256", len(res.get("iq_words_sha256", "")) == 64, res.get("iq_words_sha256", "")[:16])
    job_path = os.path.join(outdir, "selftest_case_job.json")
    check("job file written", os.path.isfile(job_path), job_path)
    job = None
    if os.path.isfile(job_path):
        with open(job_path, "r", encoding="utf-8") as fh:
            job = json.load(fh)
        check("job file sample_count", job["sample_count"] == len(expected), str(job["sample_count"]))
        check("job file reg_writes", len(job["reg_writes"]) == 19, str(len(job["reg_writes"])))
        check("job file iq words", os.path.isfile(job["iq_words_file"]), job["iq_words_file"])
        with open(job["iq_words_file"], "r", encoding="ascii") as fh:
            wl = [ln.strip() for ln in fh if ln.strip()]
        check("job file iq hex lines", wl == ["%08x" % B.iq_word(i, q) for i, q in expected], "%d lines" % len(wl))
    return outdir, job_path


def test_runner():
    out = H.self_test_runner()
    check("runner RESULT_JSON parse", isinstance(out.get("parse_result_json"), dict)
          and out["parse_result_json"].get("status") == "PASS", str(out.get("parse_result_json")))
    check("runner bad JSON -> ERROR", out.get("parse_result_json_bad") == "ERROR", str(out.get("parse_result_json_bad")))
    check("runner CHECK line parse", len(out.get("parse_checks") or []) == 3, str(out.get("parse_checks")))
    check("runner hard timeout kills", out.get("timeout_killed") is True, "Vivado-style hang killed by taskkill")
    check("runner quick launcher", out.get("quick_launcher") is True, str(out.get("quick_launcher_result")))


def _tcl_dry(job_path, outdir, script, tcl_args, want_exit):
    """Execute a harness Tcl script with -dry 1 in Python's embedded Tcl 8.6.

    Stubs only Vivado's 'version' and 'exit'; no Vivado and no hardware are
    involved.  Returns (ok, message) and leaves the RESULT_JSON in outdir.
    """
    try:
        import tkinter
    except Exception as exc:  # pragma: no cover
        return None, "tkinter unavailable: %s" % exc
    try:
        t = tkinter.Tcl()
        t.eval('proc version {args} { return "2025.2" }')
        t.eval('proc ::exit {args} { set ::__exit_arg [lindex $args 0] }')
        t.setvar("__lib", os.path.join(HERE, "hwaxi_lib.tcl"))
        t.eval("source $__lib")
        # a real Tcl list (one element per argument): paths may contain spaces
        t.setvar("__argv", list(tcl_args) if not isinstance(tcl_args, str) else tcl_args.split())
        t.eval("set ::argv $__argv")
        t.setvar("__script", os.path.join(HERE, script))
        t.setvar("__outdir", outdir)
        t.eval("file mkdir $__outdir")
        t.eval("source $__script")
        code = t.eval("set ::__exit_arg")
        return (str(code) == str(want_exit)), "exit_arg=%s" % code
    except Exception as exc:
        import traceback

        return False, traceback.format_exc()[-1500:]


def test_tcl_dry(rundir, job_path):
    reason = tcl_missing()
    if reason:      # optional checks (see the module docstring): skipped, not failed
        for name in ("tcl dry board_case (tkinter)", "tcl dry reg_write formatter runs", "tcl dry smoke_check (tkinter)"):
            skip(name, reason)
        return
    if not job_path or not os.path.isfile(job_path):
        check("tcl dry board_case (tkinter)", False, "job file missing")
        check("tcl dry smoke_check (tkinter)", False, "job file missing")
        return
    outdir = os.path.join(rundir, "tcl_dry_board")
    args = ["-dry", "1", "-case", job_path.replace("\\", "/"), "-outdir", outdir.replace("\\", "/"),
            "-name", "tcl_dry_board", "-bit", "dummy.bit", "-ltx", "dummy.ltx"]
    ok, msg = _tcl_dry(job_path, outdir, "board_case_hwaxi.tcl", args, 0)
    check("tcl dry board_case (tkinter)", ok is True, msg if not ok else "DRY_RUN flow executed")
    res = os.path.join(outdir, "tcl_dry_board_result.json")
    if os.path.isfile(res):
        with open(res, "r", encoding="utf-8") as fh:
            r = json.load(fh)
        check("tcl dry board_case status", r.get("status") == "DRY_RUN", str(r.get("status")))
        check("tcl dry board_case records path", bool(r.get("records_file")), str(r.get("records_file")))
    # the -dry 1 plan uses the SAME ::bc::reg_write_line formatter as the hardware
    # path, so this guards the nested-[format]-with-no-argument class of bug that
    # aborted the first full-bitstream run right after the IQ verification.
    dry_log = os.path.join(outdir, "tcl_dry_board_hwaxi.log")
    if os.path.isfile(dry_log):
        with open(dry_log, "r", encoding="utf-8", errors="replace") as fh:
            logtxt = fh.read()
        check("tcl dry reg_write formatter runs", "reg_write  1: 0x000a0004 <= 0x00000001" in logtxt,
              "first line formatted")
        check("tcl dry reg_write order rx-first", "reg_write  9: 0x00080000 <= 0x00000002" in logtxt,
              "bridge write is #9")
    else:
        check("tcl dry reg_write formatter runs", False, "log missing: %s" % dry_log)

    outdir2 = os.path.join(rundir, "tcl_dry_smoke")
    args2 = ["-dry", "1", "-bit", "dummy.bit", "-ltx", "dummy.ltx", "-outdir", outdir2.replace("\\", "/"),
             "-name", "tcl_dry_smoke"]
    ok2, msg2 = _tcl_dry(None, outdir2, "smoke_check.tcl", args2, 0)
    check("tcl dry smoke_check (tkinter)", ok2 is True, msg2 if not ok2 else "DRY_RUN flow executed")
    res2 = os.path.join(outdir2, "tcl_dry_smoke_result.json")
    if os.path.isfile(res2):
        with open(res2, "r", encoding="utf-8") as fh:
            r2 = json.load(fh)
        ids = [c.get("id") for c in r2.get("checks", [])]
        check("tcl dry smoke checks", "tcl_selfcheck" in ids and len(ids) == 12, "%d checks: %s" % (len(ids), ",".join(ids[:4])))
        check("tcl dry smoke selfcheck PASS", all(c.get("status") == "PASS" for c in r2.get("checks", []) if c.get("id") == "tcl_selfcheck"), "")


def main(argv=None) -> int:
    keep = "--keep" in (argv if argv is not None else sys.argv[1:])
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rundir = os.path.join(RUNS, "selftest_" + stamp)
    os.makedirs(rundir, exist_ok=True)
    print("self test run dir: %s" % rundir)
    print("python           : %s" % sys.executable)
    print("")
    stim, expected, iq, words = test_stimulus(rundir)
    test_sequence(words)
    test_job(rundir, stim, words)
    test_records(rundir)
    test_expectations()
    test_comparator(rundir)
    test_full_cases(rundir)
    _, job_path = test_board_case_prepare(rundir, stim, expected)
    test_runner()
    test_tcl_dry(rundir, job_path)
    print("")
    print("RESULT: %s   %d passed, %d failed%s" % ("PASS" if not FAILS else "FAIL", len(PASSES), len(FAILS),
                                                   ", %d skipped (no Tcl)" % len(SKIPS) if SKIPS else ""))
    if FAILS:
        for f in FAILS:
            print("  failed: %s" % f)
        return 1
    if not keep:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
