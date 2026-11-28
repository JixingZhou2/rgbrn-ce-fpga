#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the PS-based ZCU102 receiver and verify the locally generated artifacts."""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from extract_impl_numbers import bordered_rows, read_text, timing_rows


FPGA = Path(__file__).resolve().parent
HW = FPGA.parent / "hardware/openwifi-hw-cf2r2"
CF = HW / "channel_first"
PROJECT = "zcu102_channel_first"
PARAMS = {"v3": CF / "model/params_v3", "mixed": CF / "model/params_mixed_af"}
READMEM = re.compile(r"\$readmem data file '([^']*/bnn_[^']+\.mem)' is read successfully", re.I)
EXPECTED_CLOCKS = {
    "clock clk_out1_system_clk_wiz_0_0 9.999",
    "clock clk_out2_system_clk_wiz_0_0 4.999",
    "clock clk_pl_0 10.000",
    "clock user_si570_sysclk_clk_p 3.333",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, record):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def vivado_batch(vivado, work, name, script, args, marker):
    log = work / f"{name}.console.log"
    command = [str(vivado), "-mode", "batch", "-notrace", "-log", f"{name}.vivado.log",
               "-journal", f"{name}.vivado.jou", "-source", script.as_posix(), "-tclargs", *args]
    if os.name == "nt" and vivado.suffix.lower() in {".bat", ".cmd"}:
        # Windows runs Vivado's batch launcher through cmd.exe even with shell=False.
        require(not any(c in arg for arg in command for c in '\"%&|<>^\r\n'),
                "A path contains a Windows batch metacharacter")
    print(f"{name}: {log}", flush=True)
    with log.open("wb") as stream:
        process = subprocess.run(command, cwd=work, stdout=stream, stderr=subprocess.STDOUT,
                                 env={**os.environ, "CF_PYTHON": sys.executable}, check=False)
    result = read_text(log)
    require(any(line.startswith(marker) for line in result.splitlines()),
            f"{name} did not finish (exit {process.returncode}); inspect {log}")


def check_binding(project, params):
    completed = subprocess.run(
        [sys.executable, "-E", "-B", str(CF / "scripts/cf2_board_sources.py"), "--root", str(CF),
         "--project", str(project), "--parameters", str(params), "--check-binding"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    binding = json.loads(completed.stdout)
    private = project.parent / "cf_config/params"
    parameter_files = {}
    for row in binding["parameters"]:
        name = row["name"]
        require(digest(private / name) == row["sha256"], f"Copied MEM bytes differ for {name}")
        parameter_files[name] = {key: row[key] for key in ("sha256", "words_sha256", "words", "width")}
    require(len(parameter_files) == 6, "Expected six parameter images")
    return parameter_files


def verify_synthesis(project, parameters):
    private = project.parent / "cf_config/params"
    expected = {(private / name).resolve() for name in parameters}
    observed = set()
    for log in project.with_suffix(".runs").glob("*_synth_1/runme.log"):
        observed.update(Path(path).resolve() for path in READMEM.findall(read_text(log)))
    synth = project.with_suffix(".runs") / "synth_1/runme.log"
    observed.update(Path(path).resolve() for path in READMEM.findall(read_text(synth)))
    require(observed == expected, "Vivado synthesis did not report reading exactly the six private MEM images")
    require("synth_design completed successfully" in read_text(synth), "Top synthesis did not complete")


def verify_signoff(reports):
    timing_text = read_text(reports / "timing_summary.rpt")
    rows, _ = timing_rows(timing_text.splitlines())
    metrics = {metric: float(value) for section, _, metric, value in rows if section == "Design Timing Summary"}
    timing = {key: metrics[key] for key in ("wns_ns", "whs_ns", "wpws_ns")}
    for key, metric in (("setup_failures", "tns"), ("hold_failures", "ths"), ("pulse_width_failures", "tpws")):
        timing[key] = int(metrics[f"{metric}_failing_endpoints"])
    require("All user specified timing constraints are met." in timing_text and min(timing.values()) >= 0
            and all(timing[key] == 0 for key in ("setup_failures", "hold_failures", "pulse_width_failures")),
            "The routed design did not close timing")
    skew = re.findall(r"^Slack \((MET|VIOLATED)\)\s*:\s*([-+]?\d+(?:\.\d+)?)ns",
                      read_text(reports / "bus_skew.rpt"), re.M)
    require(skew and all(state == "MET" and float(slack) >= 0 for state, slack in skew),
            "The bus-skew report does not meet all constraints")
    routed = {name.strip().replace(" ", "_"): int(count) for name, count in re.findall(
        r"^\s*# of (.+?)\.*\s*:\s*(\d+)\s*:", read_text(reports / "route_status.rpt"), re.M)}
    require(routed["routable_nets"] > 0 and routed["routable_nets"] == routed["fully_routed_nets"]
            and routed["nets_with_routing_errors"] == 0, "Vivado did not fully route the design")
    drc = read_text(reports / "drc.rpt")
    require(re.search(r"Checks found: \d+", drc) and not re.search(r"^\|[^\n|]+\|\s*Error\s*\|", drc, re.M),
            "The routed DRC report is missing or contains errors")
    facts = set(read_text(reports / "netlist_facts.txt").splitlines())
    require(EXPECTED_CLOCKS | {"part xczu9eg-ffvb1156-2-e", "PS8 1", "black_boxes 0"} <= facts,
            "Part, clocks, PS8 or black boxes differ from the paper's configuration")
    items = {name: float(value) for _, name, metric, value in bordered_rows(
        "utilization", read_text(reports / "utilization.rpt").splitlines(), 0) if metric == "used"}
    resources = {"lut": int(items.get("CLB LUTs", items.get("CLB LUTs*", 0))),
                 "ff": int(items["CLB Registers"]), "bram_tiles": items["Block RAM Tile"], "dsp": int(items["DSPs"])}
    require(all(resources.values()), "Resource report is incomplete")
    return {"timing": timing, "resources": resources, "route": routed,
            "bus_skew_min_slack_ns": min(float(slack) for _, slack in skew), "drc_errors": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", choices=PARAMS, default="v3")
    parser.add_argument("--stage", choices=("prepare", "synth", "route"), default="route")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--vivado", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--reuse-prepared", action="store_true")
    args = parser.parse_args()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = (args.out or (FPGA.parent / "work" / f"ps_board_{args.weights}_{stamp}")).resolve()
    artifacts = out / "artifacts"
    project = out / "project" / f"{PROJECT}.xpr"
    params = PARAMS[args.weights]
    reports = out / "reports"
    init = project.with_suffix(".gen") / "sources_1/bd/system/ip/system_zynq_ultra_ps_e_0_0/psu_init.tcl"
    require(out.is_dir() if args.reuse_prepared else not out.exists(),
            "Pass a fresh output directory or use --reuse-prepared for a completed preparation")
    if args.dry_run:
        print(f"PS board {args.stage} | {args.weights} | {args.vivado or 'Vivado 2025.2 launcher'} | {out}")
        print(f"Local outputs: {artifacts / 'system_wrapper.bit'}, {artifacts / 'psu_init.tcl'}, {out / 'build_result.json'}")
        return 0
    require(sys.version_info >= (3, 11), "Python 3.11 or newer is required")
    require(args.vivado and args.vivado.is_file(), "Pass the Vivado 2025.2 launcher")

    if not args.reuse_prepared:
        out.mkdir(parents=True)
        script = HW / "ip/openofdm_rx/board_zcu102/build/build_zcu102.tcl"
        vivado_batch(args.vivado, out, "prepare", script,
                     ["-stage", "prepare", "-ce-mode", "rtl", "-ce-mhz", "200", "-params", params.as_posix(),
                      "-project", project.parent.as_posix(), "-out", artifacts.as_posix()], "== CF-BOARD-PREPARED:")
    else:
        require(project.is_file() and (out / "prepare_result.json").is_file(), "Missing prepared PS board project")
        require(not reports.exists(), "Implementation reports already exist in this output directory")

    images = check_binding(project, params)
    require(init.is_file(), "Vivado did not generate psu_init.tcl")
    shutil.copyfile(init, artifacts / "psu_init.tcl")
    record = {"status": "PREPARED", "tool": "Vivado 2025.2", "device": "xczu9eg-ffvb1156-2-e",
              "weights": args.weights, "parameters": images,
              "psu_init": {"path": "artifacts/psu_init.tcl", "sha256": digest(init)}}
    write_json(out / "prepare_result.json", record)
    if args.stage != "prepare":
        marker = "PS-BOARD-IMPLEMENTED" if args.stage == "route" else "PS-BOARD-SYNTHESIZED"
        vivado_batch(args.vivado, out, args.stage, FPGA / "ps_board_impl.tcl",
                     [project.as_posix(), args.weights, args.stage, reports.as_posix()], marker)
        verify_synthesis(project, images)
        record.update(status="SYNTHESIZED", weights_verified=True)
    if args.stage == "route":
        record.update(verify_signoff(reports), status="PASS")
        candidate = reports / "candidate.bit"
        bit = artifacts / "system_wrapper.bit"
        require(candidate.is_file() and candidate.stat().st_size > 0, "Vivado did not write a bitstream")
        shutil.copyfile(candidate, bit)
        record["bitstream"] = {"path": "artifacts/system_wrapper.bit", "sha256": digest(bit), "bytes": bit.stat().st_size}
    write_json(out / "build_result.json", record)
    print(f"{record['status']} {out / 'build_result.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(f"PS board build failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
