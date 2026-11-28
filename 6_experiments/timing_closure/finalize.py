#!/usr/bin/env python3
"""finalize.py -- collect the result record of a mixed-weight timing-closure attempt.

usage (repository root):
  python -B 6_experiments/timing_closure/finalize.py <attempt_dir> [<results_dir>] --project-params DIR
         [--synth-log FILE] [--synth-dcp FILE] [--opt-dcp FILE]
Reads <attempt_dir>/result.json + incr_reuse_*.rpt and the report files in the results dir (or the attempt dir when the
build is not closed), proves the MEM binding (SHA-256 of the six MEM images in the build project against the mixed set
hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af, and against params_v3), and writes
<results_dir>/mixed_rebuild_r2.json.  --synth-log / --synth-dcp / --opt-dcp add the readmem lines of the synthesis log and
the check that the MEM copies are older than the synthesis and opt checkpoints.

Differences to the script of the campaign: the build project, log and checkpoints are options instead of fixed
workstation paths; the file-time check is reported as null when the checkpoints are not given.  Not executed for this
repository (it needs the reports of a finished attempt).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MODEL = REPO / "hardware" / "openwifi-hw-cf2r2" / "channel_first" / "model"
MIXED = MODEL / "params_mixed_af"
V3 = MODEL / "params_v3"
MEMS = ("bnn_affine.mem", "bnn_fp_layers.mem", "bnn_rprelu.mem", "bnn_rsign.mem", "bnn_snr.mem", "bnn_weights.mem")


def sha(p):
    h = hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def util(path):
    t = Path(path).read_text(errors="replace")

    def g(pat):
        m = re.search(pat, t)
        return int(m.group(1).replace(",", "")) if m else None
    return {
        "CLB_LUTs": g(r"\|\s*CLB LUTs\s*\|\s*([\d,]+)"),
        "CLB_FFs": g(r"\|\s*CLB Registers\s*\|\s*([\d,]+)"),
        "DSP48E2": g(r"\|\s*DSPs\s*\|\s*([\d,]+)"),
        "RAMB36": g(r"\|\s*RAMB36/FIFO\*?\s*\|\s*([\d,]+)"),
        "RAMB18": g(r"\|\s*RAMB18\s*\|\s*([\d,]+)"),
    }


def power(path):
    try:
        t = Path(path).read_text(errors="replace")
        return {"total_w": float(re.search(r"Total On-Chip Power \(W\)\s*\|\s*([\d.]+)", t).group(1)),
                "dynamic_w": float(re.search(r"Dynamic \(W\)\s*\|\s*([\d.]+)", t).group(1)),
                "static_w": float(re.search(r"Device Static \(W\)\s*\|\s*([\d.]+)", t).group(1))}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("attempt", type=Path)
    ap.add_argument("results", type=Path, nargs="?")
    ap.add_argument("--project-params", type=Path, required=True, help="directory with the six MEM images the build project used")
    ap.add_argument("--synth-log", type=Path)
    ap.add_argument("--synth-dcp", type=Path)
    ap.add_argument("--opt-dcp", type=Path)
    a = ap.parse_args(argv)
    att, res = a.attempt, a.results or a.attempt
    r = json.loads((att / "result.json").read_text())
    mems, ok = {}, True
    for m in MEMS:
        b, x, v = a.project_params / m, MIXED / m, V3 / m
        row = {"build_sha256": sha(b), "build_bytes": b.stat().st_size, "mixed_sha256": sha(x), "v3_sha256": sha(v)}
        row["byte_equal_mixed"] = row["build_sha256"] == row["mixed_sha256"]
        row["byte_equal_v3"] = row["build_sha256"] == row["v3_sha256"]
        ok &= row["byte_equal_mixed"] and not row["byte_equal_v3"]
        mems[m] = row
    readmem = None
    if a.synth_log:
        readmem = [ln.strip() for ln in a.synth_log.read_text(errors="replace").splitlines()
                   if "readmem in" in ln or "readmem messages total" in ln]
    order_ok = None
    if a.synth_dcp and a.opt_dcp:
        mt = lambda p: p.stat().st_mtime  # noqa: E731
        order_ok = max(mt(a.project_params / m) for m in MEMS) < mt(a.synth_dcp) < mt(a.opt_dcp)
    reuse = {}
    for f in sorted(att.glob("incr_reuse_*.rpt")):
        reuse[f.stem] = [ln.strip() for ln in f.read_text(errors="replace").splitlines() if re.search(r"reuse|fixed|%", ln, re.I)][:25]
    d = res if (res / "utilization_impl.rpt").exists() else att
    bit, ltx = res / "zcu102_jtag_full.bit", res / "zcu102_jtag_full.ltx"
    out = {
        "schema": "tcas1_new.mixed_rebuild_r2/1",
        "status": "closed" if r["closed"] else "not_closed",
        "attempt": r["attempt"],
        "bitstream": bit.name if bit.exists() else None,
        "bitstream_sha256": sha(bit) if bit.exists() else None,
        "bitstream_bytes": bit.stat().st_size if bit.exists() else None,
        "ltx": ltx.name if ltx.exists() else None,
        "ltx_sha256": sha(ltx) if ltx.exists() else None,
        "timing": {k: r[k] for k in ("wns_ns", "tns_ns", "tns_failing_endpoints", "whs_ns", "ths_ns", "ths_failing_endpoints", "wpws_ns", "tpws_ns")},
        "all_user_specified_timing_constraints_met": bool(r["all_constraints_met_text"]),
        "utilization": util(d / "utilization_impl.rpt"),
        "power": power(d / "power_impl.rpt"),
        "runtime_s_final_attempt": r["runtime_s"],
        "directives": r["directives"],
        "incremental": r["incremental"],
        "incremental_reuse_report_lines": reuse,
        "mem_binding": {
            "all_six_byte_equal_mixed_export": all(v["byte_equal_mixed"] for v in mems.values()),
            "none_equal_v3": not any(v["byte_equal_v3"] for v in mems.values()),
            "mtime_order_mem_lt_synth_lt_opt": order_ok,
            "synth_readmem_log_lines": readmem,
            "files": mems,
        },
        "mem_binding_pass": bool(ok and order_ok is not False),
    }
    (res / "mixed_rebuild_r2.json").write_text(json.dumps(out, indent=2))
    if out["bitstream_sha256"]:
        (res / "zcu102_jtag_full.bit.sha256").write_text("%s  zcu102_jtag_full.bit\n" % out["bitstream_sha256"])
    print(json.dumps({k: out[k] for k in ("status", "timing", "utilization", "bitstream_sha256", "mem_binding_pass")}, indent=1))


if __name__ == "__main__":
    main()
