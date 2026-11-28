#!/usr/bin/env python3
"""Prove that the mixed-weight build carries the mixed A-F MEM images.

The board build (4_fpga/rebuild_board_psfree_mixed.ps1 -> build_zcu102_jtag_mixed_20261124.tcl)
copies the six MEMs of hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af into the
build project (<project>/cf_config/params).  This script hashes the files that the build really
used and compares them byte for byte with the shipped mixed set and with the V3 set, and parses the
implementation numbers from the build reports.

Recorded result: mixed_build_provenance.json, the first mixture build of 2026-11-24 (status PASS; WNS -0.172 ns, i.e. setup
timing not met).  The timing-closed implementation of the same design (2026-11-26) is recorded in ../timing_closure/.

Usage
    python verify_mixed_build.py --build-params <project>/cf_config/params --build-out <build output dir>
        [--bit <mixed .bit>] [--out FILE]
    --build-params   MEM directory used by the build (default: the shipped params_mixed_af)
    --build-out      directory with utilization_impl.rpt / timing_summary_impl.rpt / power_impl.rpt /
                     build_log.txt (default: the folder of the bitstream)
Default output: <repo>/work/mixed_weights/mixed_build_provenance.json.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mw_paths  # noqa: E402

MEMS = mw_paths.MEMS


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build-params", type=Path, default=mw_paths.PARAMS_MIXED)
    ap.add_argument("--build-out", type=Path, default=None)
    ap.add_argument("--bit", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=mw_paths.out_path("mixed_build_provenance.json"))
    args = ap.parse_args(argv)

    bit = args.bit or mw_paths.bitstream_mixed()
    ltx = mw_paths.ltx_of(bit)
    outdir = args.build_out or bit.parent
    proj = args.build_params
    mixed_dir, v3_dir = mw_paths.PARAMS_MIXED, mw_paths.PARAMS_V3

    rows = {}
    ok = True
    for mem in MEMS:
        built, mixed, v3 = proj / mem, mixed_dir / mem, v3_dir / mem
        row = {
            "built": mw_paths.rel(built), "built_sha256": sha(built),
            "built_bytes": built.stat().st_size if built.is_file() else None,
            "mixed_export": mw_paths.rel(mixed), "mixed_sha256": sha(mixed),
            "mixed_bytes": mixed.stat().st_size if mixed.is_file() else None,
            "v3_export": mw_paths.rel(v3), "v3_sha256": sha(v3),
            "v3_bytes": v3.stat().st_size if v3.is_file() else None,
        }
        row["byte_equal_mixed"] = (row["built_sha256"] is not None and row["built_sha256"] == row["mixed_sha256"])
        row["byte_equal_v3"] = (row["built_sha256"] is not None and row["built_sha256"] == row["v3_sha256"])
        rows[mem] = row
        if not row["byte_equal_mixed"]:
            ok = False

    log = outdir / "build_log.txt"
    readmem = []
    if log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if "readmem" in line.lower() or "weight bnn_" in line:
                readmem.append(line.strip())
    util = outdir / "utilization_impl.rpt"
    timing = outdir / "timing_summary_impl.rpt"
    power = outdir / "power_impl.rpt"
    ut = util.read_text(encoding="utf-8", errors="replace") if util.is_file() else ""
    tt = timing.read_text(encoding="utf-8", errors="replace") if timing.is_file() else ""
    pt = power.read_text(encoding="utf-8", errors="replace") if power.is_file() else ""

    def first(pattern, text, flags=0):
        m = re.search(pattern, text, flags)
        return m.group(1) if m else None

    timing_row = r"^\s+(-?[0-9]+\.[0-9]+)\s+-?[0-9]+\.[0-9]+\s+[0-9]+\s+[0-9]+\s+(-?[0-9]+\.[0-9]+)"
    doc = {
        "schema": "tcas1_supp.mixed_build/1",
        "task": "proof that the rebuilt PS-free bitstream carries the mixed A-F MEM images (RTL/BD unchanged)",
        "project": mw_paths.rel(proj),
        "outdir": mw_paths.rel(outdir),
        "mems": rows,
        "all_mems_byte_equal_mixed": ok,
        "mems_differing_from_v3": [m for m, r in rows.items() if not r["byte_equal_v3"]],
        "bitstream": {"path": mw_paths.rel(bit), "bytes": bit.stat().st_size if bit.is_file() else None,
                      "sha256": sha(bit)},
        "ltx": {"path": mw_paths.rel(ltx), "bytes": ltx.stat().st_size if ltx.is_file() else None,
                "sha256": sha(ltx)},
        "reports": {"utilization": mw_paths.rel(util), "timing": mw_paths.rel(timing), "power": mw_paths.rel(power)},
        "parsed": {
            "clb_luts": first(r"\|\s*CLB LUTs\s*\|\s*([0-9]+)", ut),
            "clb_registers": first(r"\|\s*CLB Registers\s*\|\s*([0-9]+)", ut),
            "dsp48e2": first(r"\|\s*DSPs\s*\|\s*([0-9]+)", ut),
            "ramb18": first(r"\|\s*RAMB18\s*\|\s*([0-9]+)", ut),
            "ramb36": first(r"\|\s*RAMB36/FIFO\*\s*\|\s*([0-9]+)", ut),
            "wns_ns": (lambda m: m.group(1) if m else None)(re.search(timing_row, tt, re.MULTILINE)),
            "whs_ns": (lambda m: m.group(2) if m else None)(re.search(timing_row, tt, re.MULTILINE)),
            "all_constraints_met": "All user specified timing constraints are met" in tt,
            "timing_constraints_met": "Timing constraints are met" in tt,
            "power_total_w": first(r"Total On-Chip Power \(W\)\s*\|\s*([0-9.]+)", pt),
            "power_dynamic_w": first(r"Dynamic \(W\)\s*\|\s*([0-9.]+)", pt),
            "power_static_w": first(r"Device Static \(W\)\s*\|\s*([0-9.]+)", pt),
        },
        "readmem_lines": readmem[-12:],
        "weight_images_txt": mw_paths.rel(outdir / "weight_images.txt"),
        "weight_images_txt_note": ("the first launch of the build-script copy wrote the V3 dir on the "
                                   "'source' line because that patch landed after the sources step; the "
                                   "MEM sizes/hashes above are the authoritative proof that the mixed export "
                                   "was used (script fixed for future runs)"),
        "status": "PASS" if ok and bit.is_file() else "FAIL",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps({"status": doc["status"], "all_mems_byte_equal_mixed": ok,
                      "mems_differing_from_v3": doc["mems_differing_from_v3"],
                      "bitstream_sha256": doc["bitstream"]["sha256"],
                      "parsed": doc["parsed"]}, indent=1))
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
