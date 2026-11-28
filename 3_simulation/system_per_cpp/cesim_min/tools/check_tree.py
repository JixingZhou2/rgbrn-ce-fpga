#!/usr/bin/env python3
"""Static completeness check of the trimmed simulator tree (no Vivado, no simulation).

The C++-in-RTL PER backend (scripts/system_error_rate_backend.py) compiles a fixed file list and
copies a fixed set of sources.  This tool reads those lists (sim_template/*.prj, the include
directives of the compiled Verilog, the DPI sources named by the backend) and classifies every
file the backend will open:

  present     shipped in this tree
  generated   a Vivado simulation wrapper of a shipped .xci (created by tools/prepare_cesim_min.py)
  vivado      a stock file of the Vivado installation (glbl.v, xsim.ini, rsb/busdef)
  external    the AMD Viterbi functional-simulation netlist (licence; never shipped)
  MISSING     anything else  -> the tree is incomplete

Exit code 0: nothing MISSING.  With --require-generated the generated wrappers and the Viterbi
netlist must exist as well (use after prepare_cesim_min.py).

    python -B 3_simulation/system_per_cpp/cesim_min/tools/check_tree.py [--json OUT] [--require-generated]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]
QUOTED = re.compile(r'"([^"\r\n]+)"')
INCLUDE = re.compile(r'`include\s+"([^"]+)"')
# files named in system_error_rate_backend.py (RTL dir snapshot + DPI sources + template files)
BACKEND_NAMED_RTL = ("ce_core_dpi.sv", "dot11_tb.v", "openofdm_rx_pre_def.v", "cosim_defs.v")
BACKEND_NAMED_DPI = ("ce_core.h", "ce_core_model.cpp", "ce_core_dpi.cpp", "ce_core_weights_s16mr_pc.h")
BACKEND_NAMED_TEMPLATE = ("dot11_tb_vlog.prj", "dot11_tb_vhdl.prj", "compile.bat", "elaborate.bat")


def _classify_token(token: str, template: Path, tree: Path):
    if token.startswith("@VIVADO@"):
        return "vivado", token
    if token.startswith("@VITERBI_FUNCSIM@"):
        return "external", token
    path = (template / token).resolve()
    parts = path.parts
    if "sim" in parts[:-1] and path.suffix.lower() in (".v", ".vhd", ".sv"):
        xci = path.parent.parent / (path.stem + ".xci")
        if xci.is_file():                       # a generated wrapper, present or not (generated_state tells which)
            return "generated", path
    if path.exists():
        return "present", path
    return "MISSING", path


def analyse(tree: Path = TREE) -> dict:
    tree = Path(tree).resolve()
    template = tree / "sim_template"
    rtl = tree / "ip" / "openofdm_rx" / "verilog"
    report = {"tree": ".", "files": [], "missing": [], "generated": [], "external": [], "vivado": []}

    def add(kind, rel, source):
        report["files"].append({"class": kind, "file": rel, "needed_by": source})
        if kind == "MISSING":
            report["missing"].append(rel)
        elif kind in ("generated", "external", "vivado"):
            report[kind].append(rel)

    def rel(path):
        path = Path(path)
        try:
            return path.resolve().relative_to(tree).as_posix()
        except ValueError:
            return str(path)

    for name in BACKEND_NAMED_TEMPLATE:
        add("present" if (template / name).is_file() else "MISSING", "sim_template/" + name, "backend template")
    if not report["missing"]:
        for prj in ("dot11_tb_vlog.prj", "dot11_tb_vhdl.prj"):
            for line in (template / prj).read_text(encoding="utf-8-sig").splitlines():
                if line.lstrip().startswith("#"):
                    continue
                for token in QUOTED.findall(line):
                    kind, path = _classify_token(token, template, tree)
                    add(kind, token if kind in ("vivado", "external") else rel(path), prj)
    for name in BACKEND_NAMED_RTL:
        add("present" if (rtl / name).is_file() else "MISSING", rel(rtl / name), "backend (named file)")
    for name in BACKEND_NAMED_DPI:
        add("present" if (tree / "ce_dpi" / name).is_file() else "MISSING", "ce_dpi/" + name, "backend (DPI)")
    for mif in sorted(template.glob("*.mif")):
        add("present", rel(mif), "backend (copied to the work directory)")
    # include closure of everything the compile lists take from the verilog directory
    seen, todo = set(), [p for p in rtl.glob("*") if p.is_file() and p.suffix in (".v", ".sv")]
    compiled = {Path(f["file"]).name for f in report["files"] if f["file"].startswith("ip/openofdm_rx/verilog/")}
    for path in sorted(p for p in todo if p.name in compiled):
        for inc in INCLUDE.findall(path.read_text(encoding="utf-8-sig", errors="replace")):
            if (path.name, inc) in seen:
                continue
            seen.add((path.name, inc))
            add("present" if (rtl / inc).is_file() else "MISSING", rel(rtl / inc), "`include in " + path.name)
    # every shipped verilog file is either compiled or an include
    needed = compiled | {inc for _n, inc in seen} | set(BACKEND_NAMED_RTL)
    report["unreferenced_rtl"] = sorted(p.name for p in rtl.glob("*") if p.is_file() and p.name not in needed)
    report["counts"] = {k: sum(1 for f in report["files"] if f["class"] == k)
                        for k in ("present", "generated", "vivado", "external", "MISSING")}
    return report


def generated_state(tree: Path = TREE) -> dict:
    """Which generated/external files exist right now."""
    report = analyse(tree)
    state = {"generated_present": [], "generated_absent": []}
    for rel_path in sorted(set(report["generated"])):
        (state["generated_present"] if (Path(tree) / rel_path).is_file() else state["generated_absent"]).append(rel_path)
    funcsim = Path(__import__("os").environ.get("RGBRN_VITERBI_FUNCSIM") or (Path(tree) / "viterbi_v7_0_funcsim.v"))
    state["viterbi_funcsim"] = {"path": funcsim.name, "present": funcsim.is_file()}
    return state


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tree", type=Path, default=TREE)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--require-generated", action="store_true",
                    help="also require the generated IP wrappers and the Viterbi netlist")
    args = ap.parse_args(argv)
    report = analyse(args.tree)
    state = generated_state(args.tree)
    report["state"] = state
    for f in report["files"]:
        if f["class"] != "present":
            print("%-10s %-82s <- %s" % (f["class"], f["file"], f["needed_by"]))
    print("counts:", report["counts"])
    print("shipped but not compiled/included (kept because the backend copies the whole directory or for context):",
          report["unreferenced_rtl"] or "none")
    print("generated wrappers present: %d, absent: %d; Viterbi netlist present: %s" % (
        len(state["generated_present"]), len(state["generated_absent"]), state["viterbi_funcsim"]["present"]))
    code = 1 if report["missing"] else 0
    if args.require_generated and (state["generated_absent"] or not state["viterbi_funcsim"]["present"]):
        print("generated files are still missing: run tools/prepare_cesim_min.py")
        code = 1
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
