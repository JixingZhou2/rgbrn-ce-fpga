#!/usr/bin/env python3
"""Measured-power campaign (the script that produced sc_run2/ and sc_power_measurement.json).

Precondition: the System Controller app is already running on the Zynq PS (booted through the OCM
with sc_ocm_boot2.xsdb, see README.md) and logs the INA226 rails into DDR at 0x01000000.

Sequence (every step reads the app's header count so that samples can be assigned to phases):
  1. read the header                      -> phase "pl_unprogrammed_idle" ends
  2. program the PL with the V3 bitstream (program_pl.tcl, Vivado hw_server, JTAG)
  3. read the header                      -> start of "programmed_idle"
  4. wait 20 s                            -> end of "programmed_idle"
  5. run the 160-batch board PER campaign (5_board/harness/board_per_batch.tcl, -no-program)
  6. read the header                      -> end of "load_campaign"
  7. dump the DDR log over the JTAG DAP (physical address space), parse it, compute the phase statistics

Needs the ZCU102 on JTAG, Vivado 2025.2 (vivado + xsdb), the V3 bitstream (SHA-256 checked by the
campaign driver) and the IQ cohort asset.  The A53 core 0 is halted briefly for every JTAG memory read
(the app runs on it) and resumed afterwards.  Run products go to --out (default
<repo>/work/power/sc_run_<timestamp>, git-ignored); the recorded run is tracked in sc_run2/.

Environment: $XSDB (xsdb.bat) or $VITIS (install dir) or Vivado (xsdb is looked up in the sibling
Vitis directory, then on PATH), $VIVADO / $CF_VIVADO / $HWAXI_VIVADO (Vivado install dir or vivado.bat;
else vivado on PATH), $RGBRN_JTAG_SERIAL (cable serial, optional),
$RGBRN_BITSTREAM_DIR (location of zcu102_jtag_full.bit).
Output: <out>/sc_power_measurement.json (same schema as the tracked file).
Exit status: 0 = the measurement has load-campaign samples (status PASS); 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import power_lib as pl  # noqa: E402


def _find_repo() -> Path:
    env = os.environ.get("RGBRN_ROOT")
    if env:
        return Path(env).resolve()
    for parent in HERE.parents:
        if (parent / "tools" / "repo_root.py").is_file():
            return parent
    raise SystemExit("repository root not found; set RGBRN_ROOT")


REPO = _find_repo()
APPLOG = 0x01000000


def _repo_root_module():
    """tools/repo_root.py: the Vivado lookup shared by the repository."""
    if str(REPO / "tools") not in sys.path:
        sys.path.append(str(REPO / "tools"))
    import repo_root
    return repo_root


def find_tool(kind: str) -> str:
    """kind: 'xsdb' or 'vivado'.  Returns a command path or raises SystemExit with the variables to set."""
    rr = _repo_root_module()
    if kind == "xsdb":
        env = os.environ.get("XSDB")
        if env and Path(env).is_file():
            return env
        roots = [os.environ.get(v) for v in ("VITIS", "XILINX_VITIS")]
        try:
            roots.append(str(rr.vivado_root().parent / "Vitis"))      # next to the Vivado that is used
        except rr.ToolNotFound:
            pass
        for root in roots:
            for name in ("xsdb.bat", "xsdb") if root else ():
                if (Path(root) / "bin" / name).is_file():
                    return str(Path(root) / "bin" / name)
        found = shutil.which("xsdb.bat") or shutil.which("xsdb")
        if found:
            return found
        raise SystemExit("xsdb not found: set XSDB (xsdb.bat) or VITIS (Vitis install directory)")
    try:
        return str(rr.vivado_bat())
    except rr.ToolNotFound as exc:
        raise SystemExit("vivado not found: %s" % exc)


def bitstream() -> Path:
    for d in (os.environ.get("RGBRN_BITSTREAM_DIR"), str(REPO / "5_board" / "bitstreams"), str(REPO / "release")):
        if d and (Path(d) / "zcu102_jtag_full.bit").is_file():
            return Path(d) / "zcu102_jtag_full.bit"
    raise SystemExit("zcu102_jtag_full.bit not found (not distributed: build it and set RGBRN_BITSTREAM_DIR; see "
                     "5_board/bitstreams/ASSETS.md)")


class Session:
    def __init__(self, base: Path):
        self.base = base
        (base / "logs").mkdir(parents=True, exist_ok=True)

    def run(self, cmd, timeout, logname):
        t0 = time.time()
        with open(self.base / "logs" / logname, "w", encoding="utf-8", errors="replace") as fh:
            p = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout)
        out = (self.base / "logs" / logname).read_text(encoding="utf-8", errors="replace")
        return p.returncode, time.time() - t0, out

    def xsdb(self, xsdb_exe, body, name):
        f = self.base / f"xsdb_{name}.tcl"
        f.write_text(body, encoding="utf-8")
        rc, _dt, out = self.run([xsdb_exe, str(f)], 180, f"{name}.log")
        if rc != 0:
            raise RuntimeError(f"xsdb {name} rc={rc}\n{out[-1500:]}")
        return out

    def read_header(self, xsdb_exe, tag):
        out = self.xsdb(xsdb_exe, f"""connect -url tcp:localhost:3121
targets -set -filter {{name =~ "Cortex-A53 #0"}}
catch {{stop}}
set hdr [mrd -address-space PA -value 0x{APPLOG:08x} 8]
catch {{con}}
puts "HDR: $hdr"
exit 0
""", f"hdr_{tag}")
        m = re.search(r"HDR: ((?:-?\d+\s+){7}-?\d+)", out)
        if not m:
            raise RuntimeError(f"no header at {tag}: {out[-1000:]}")
        v = [int(x) for x in m.group(1).split()]
        if v[0] != pl.MAGIC:
            raise RuntimeError(f"bad magic {v[0]:#x} at {tag}")
        return {"magic": v[0], "version": v[1], "count": v[2], "errors": v[3], "nrails": v[4], "status": v[5]}

    def dump_log(self, xsdb_exe, name):
        binp = self.base / name
        out = self.xsdb(xsdb_exe, f"""connect -url tcp:localhost:3121
targets -set -filter {{name =~ "Cortex-A53 #0"}}
catch {{stop}}
set hdr [mrd -address-space PA -value 0x{APPLOG:08x} 8]
set cnt [lindex $hdr 2]
puts "DUMPCOUNT=$cnt"
set nwords [expr {{({pl.HEADER_BYTES} + $cnt * {pl.SAMPLE_BYTES} + 3) / 4}}]
mrd -address-space PA -bin -file {{{binp.as_posix()}}} -size w 0x{APPLOG:08x} $nwords
puts "DUMP-OK"
catch {{con}}
exit 0
""", "dump")
        if "DUMP-OK" not in out:
            raise RuntimeError(out[-1500:])
        return binp, int(re.search(r"DUMPCOUNT=(\d+)", out).group(1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=REPO / "work" / "power" / time.strftime("sc_run_%Y%m%d_%H%M%S"))
    ap.add_argument("--job", type=Path, default=REPO / "work" / "board_per" / "harness" / "per_campaign_job.json",
                    help="batch job of the 160-batch campaign; created with run_per_campaign.py --prepare-only "
                         "when missing")
    ap.add_argument("--cable", default=os.environ.get("RGBRN_JTAG_SERIAL", ""))
    ap.add_argument("--idle-wait-s", type=float, default=20.0)
    ap.add_argument("--dry", action="store_true", help="print the plan and the tools found; touch nothing")
    args = ap.parse_args(argv)

    harness = REPO / "5_board" / "harness" / "board_per_batch.tcl"
    program_tcl = HERE / "program_pl.tcl"
    plan = {"out": str(args.out), "job": str(args.job), "harness": str(harness), "program_tcl": str(program_tcl),
            "idle_wait_s": args.idle_wait_s}
    if args.dry:
        for kind in ("xsdb", "vivado"):
            try:
                plan[kind] = find_tool(kind)
            except SystemExit as exc:
                plan[kind] = "NOT FOUND: %s" % exc
        try:
            plan["bitstream"] = str(bitstream())
        except SystemExit as exc:
            plan["bitstream"] = "NOT FOUND: %s" % exc
        print(json.dumps(plan, indent=1))
        return 0

    xsdb_exe, vivado_exe, bit = find_tool("xsdb"), find_tool("vivado"), bitstream()
    if args.out.exists():
        raise SystemExit("refusing to reuse an existing output directory: %s" % args.out)
    if not args.job.is_file():
        prep = [sys.executable, "-B", str(REPO / "5_board" / "harness" / "run_per_campaign.py"),
                "--prepare-only", "--outdir", str(REPO / "work" / "board_per")]
        print("preparing the campaign job:", " ".join(prep))
        if subprocess.run(prep).returncode not in (0, 3) or not args.job.is_file():
            raise SystemExit("could not build %s (IQ cohort asset present?)" % args.job)
    ses = Session(args.out)
    base = args.out

    report = {"schema": "tcas1_supp.sc_power_campaign/2",
              "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
              "method": "PS System Controller app in OCM (MMU off), PS I2C0+U60 TCA9544 -> INA226; DDR log read over JTAG PA",
              "steps": {}}
    c0 = ses.read_header(xsdb_exe, "boot")
    print("boot header:", c0)
    report["steps"]["boot"] = c0
    rc, dt, out = ses.run([vivado_exe, "-mode", "batch", "-nojournal", "-nolog", "-notrace",
                           "-source", str(program_tcl), "-tclargs", str(bit)], 600, "program_pl.log")
    print("program rc", rc, "wall", round(dt, 1))
    if rc != 0 or "PROGRAM-OK" not in out:
        raise SystemExit("PL programming failed")
    report["steps"]["program"] = {"rc": rc, "wall_s": dt}
    c1 = ses.read_header(xsdb_exe, "after_program")
    print("after program:", c1)
    report["steps"]["programmed_idle_start"] = c1
    time.sleep(args.idle_wait_s)
    c2 = ses.read_header(xsdb_exe, "idle_end")
    print("idle end:", c2)
    report["steps"]["programmed_idle_end"] = c2

    job = json.loads(args.job.read_text(encoding="utf-8"))
    job["csv_file"] = str(base / "campaign_batches.csv")
    job["jsonl_file"] = str(base / "campaign_runs.jsonl")
    if "record_export_dir" in job:
        job["record_export_dir"] = str(base / "records")
    jp = base / "sc_campaign_job.json"
    jp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    cmd = [vivado_exe, "-mode", "batch", "-nojournal", "-nolog", "-notrace", "-source", str(harness),
           "-tclargs", "-job", str(jp), "-outdir", str(base / "campaign"), "-name", "sc_campaign",
           "-no-program", "1"]
    if args.cable:
        cmd += ["-cable", args.cable]
    rc, dt, out = ses.run(cmd, 1500, "campaign.log")
    print("campaign rc", rc, "wall", round(dt, 1))
    if rc != 0 or '"status":"PASS"' not in out:
        raise SystemExit("campaign failed:\n" + out[-2500:])
    report["steps"]["campaign"] = {"rc": rc, "wall_s": dt}
    c3 = ses.read_header(xsdb_exe, "load_end")
    print("campaign end:", c3)
    report["steps"]["campaign_end"] = c3
    time.sleep(3)
    binp, final_count = ses.dump_log(xsdb_exe, "power_log.bin")
    log = pl.parse_log(binp, final_count)
    print("log count", log["count"], "errors", log["errors"], "status", log["status"], "bytes", binp.stat().st_size)
    report["app_log"] = {"file": binp.name, "count": log["count"], "header_count": final_count,
                         "errors": log["errors"], "status": log["status"], "bytes": binp.stat().st_size}
    report["phases"] = pl.phase_stats(log, report["steps"])
    for name, st in report["phases"].items():
        if st:
            print("%-24s n=%6d PL=%s PS=%s" % (
                name, st["samples"],
                "%.3f" % st["pl_power_w"] if st["pl_power_w"] is not None else "-",
                "%.3f" % st["ps_power_w"] if st["ps_power_w"] is not None else "-"))
    report["status"] = "PASS" if report["phases"].get("load_campaign") else "REVIEW"
    report["summary"] = pl.summary_from_phases(report["phases"])
    (base / "sc_power_measurement.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("wrote", base / "sc_power_measurement.json", "status", report["status"])
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
