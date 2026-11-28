#!/usr/bin/env python3
"""Provenance tools of cesim_min: hash manifest, upstream comparison.

    python -B trim_tools.py verify                      # every shipped file matches trim_manifest.json
    python -B trim_tools.py diff   --upstream FULL_TREE  # compare with the full simulator tree (if you have it)
    python -B trim_tools.py make   --upstream FULL_TREE  # (packager) rebuild trim_manifest.json

`FULL_TREE` is the directory of the research simulator tree ("openwifi-hw-cesim": a copy of the openwifi-hw
repository whose ip/openofdm_rx was completed from the OpenOFDM repository and patched for the C++ channel
estimator; see README.md).  Nothing here needs Vivado.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]
MANIFEST = TREE / "trim_manifest.json"
XSIM_DIR = "ip/openofdm_rx/openofdm_rx/openofdm_rx.sim/sim_2/behav/xsim"
AUTHORED = {
    "sim_template/dot11_tb_vlog.prj": "dot11_tb_vlog.prj",
    "sim_template/dot11_tb_vhdl.prj": "dot11_tb_vhdl.prj",
    "sim_template/compile.bat": "compile.bat",
    "sim_template/elaborate.bat": "elaborate.bat",
}
NOTES = {
    "ip/openofdm_rx/verilog/openofdm_rx.v": "modification notice appended to line 1 for publication (comment only); "
        "upstream_sha256 is the research copy without it",
    "ip/openofdm_rx/verilog/dot11.v": "modification notice appended to line 1 for publication (comment only); "
        "upstream_sha256 is the research copy without it",
    "ip/openofdm_rx/verilog/dot11_tb.v": "modification notice appended to line 1 for publication (comment only); "
        "upstream_sha256 is the research copy without it",
    "ip/openofdm_rx/verilog/equalizer.v": "modification notice appended to line 1 for publication (comment only); "
        "upstream_sha256 is the research copy without it",
    "ip/openofdm_rx/verilog/cosim_defs.v": "edited: the CE_DATA_DIR workstation path was replaced by ./ "
                                           "(macro unused by every compiled file; the backend rewrites this file per run)",
    "ip/openofdm_rx/ip_repo/div_gen_new/src/div_gen.v": "Vivado block-design wrapper of the divider; AMD notice in the header is kept",
    "ip/openofdm_rx/ip_repo/div_gen_new/src/div_gen_xlslice_0_0_standin.v":
        "authored: RTL equivalent (Dout = Din[55:24]) of the xlslice IP instance div_gen_xlslice_0_0; "
        "copy of hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/div_gen_xlslice_0_0.v",
    "ce_dpi/ce_core_weights_s16mr_pc.h": "default weights of the backend (early v6 export, identical to ce_core_weights_s16mr_pc_v6.h "
                                         "of the full tree); the paper campaigns pass their own header with --weights-header",
    "ip/openofdm_rx/ip_repo/viterbi/viterbi_v7_0.xci": "as-run Viterbi IP definition (2018.3 XML format; Vivado upgrades it on read); "
                                                       "differs from the 2025.2 JSON xci of hardware/openwifi-hw-cf2r2",
}


def sha(path_or_bytes) -> str:
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    return hashlib.sha256(data).hexdigest()


def role_of(rel: str) -> str:
    if rel.startswith("sim_template/"):
        return "ip-data" if rel.endswith(".mif") else "template"
    if rel.startswith("ce_dpi/"):
        return "default-weights" if rel.endswith("_pc.h") and "weights" in rel else "dpi-cpp"
    if rel.endswith("LICENSE.txt"):
        return "licence"
    if rel.endswith(".xci"):
        return "ip-definition"
    if rel.endswith(".coe"):
        return "ip-data"
    if rel.endswith("dot11_tb.v"):
        return "testbench"
    if rel.endswith("standin.v"):
        return "authored-rtl"
    return "rtl"


def shipped_files() -> list:
    skip = {"trim_manifest.json", "ip_sim_generated.json"}
    out = []
    for p in sorted(TREE.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(TREE).as_posix()
        if rel in skip or rel.startswith("tools/") or rel.startswith("README") or rel == "NOTICE.md":
            continue
        if "__pycache__" in p.parts or rel == "viterbi_v7_0_funcsim.v" or "/sim/" in rel and rel.endswith((".v", ".vhd")) \
                or rel.endswith((".dcp", ".log", ".jou")):
            continue
        out.append(rel)
    return out


def upstream_path(rel: str):
    if rel in AUTHORED:
        return XSIM_DIR + "/" + AUTHORED[rel]
    if rel.startswith("sim_template/") and rel.endswith(".mif"):
        return XSIM_DIR + "/" + Path(rel).name
    if rel.endswith("standin.v"):
        return None
    if rel.startswith(("ip/", "ce_dpi/")):
        return rel
    return None


def summarize_upstream(upstream: Path) -> dict:
    groups = {}
    total_files = total_bytes = 0
    for p in upstream.rglob("*"):
        if p.is_file():
            parts = p.relative_to(upstream).parts
            key = parts[0] if len(parts) == 1 or parts[0] not in ("ip",) else "/".join(parts[:2])
            if len(parts) == 1:
                key = "(top-level files)"
            g = groups.setdefault(key, {"files": 0, "bytes": 0})
            g["files"] += 1
            size = p.stat().st_size
            g["bytes"] += size
            total_files += 1
            total_bytes += size
    return {"total_files": total_files, "total_bytes": total_bytes,
            "groups": {k: groups[k] for k in sorted(groups)}}


def make(upstream: Path | None) -> dict:
    old = {}
    if MANIFEST.is_file():
        old = {r["path"]: r for r in json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]}
    rows = []
    for rel in shipped_files():
        data = (TREE / rel).read_bytes()
        row = {"path": rel, "role": role_of(rel), "sha256": sha(data), "bytes": len(data),
               "origin": upstream_path(rel) if upstream_path(rel) else "authored in this repository",
               "upstream_sha256": None, "identical_to_upstream": None}
        if rel in old:
            row["upstream_sha256"] = old[rel].get("upstream_sha256")
            row["identical_to_upstream"] = old[rel].get("identical_to_upstream")
        if upstream is not None and upstream_path(rel) and (upstream / upstream_path(rel)).is_file():
            up = sha(upstream / upstream_path(rel))
            row["upstream_sha256"] = up
            row["identical_to_upstream"] = (up == row["sha256"])
        if rel in AUTHORED:
            row["identical_to_upstream"] = False
            row["origin"] = "authored from " + upstream_path(rel) + " (same file list/commands, relative paths of this tree)"
        if rel in NOTES:
            row["note"] = NOTES[rel]
        rows.append(row)
    manifest = {
        "schema_version": 1,
        "purpose": "files of the C++-in-RTL receiver simulator tree that scripts/system_error_rate_backend.py opens",
        "upstream_tree": "openwifi-hw-cesim (research copy; no Git metadata, upstream commit pin not recorded)",
        "files": rows,
        "not_shipped_generated": {
            "ip_simulation_wrappers": 8, "viterbi_functional_simulation_netlist": 1,
            "how": "python -B cesim_min/tools/prepare_cesim_min.py"},
    }
    if upstream is not None:
        manifest["upstream_summary"] = summarize_upstream(upstream)
    elif MANIFEST.is_file():
        previous = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if "upstream_summary" in previous:
            manifest["upstream_summary"] = previous["upstream_summary"]
    manifest["shipped_summary"] = {"files": len(rows), "bytes": sum(r["bytes"] for r in rows)}
    return manifest


def verify() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    bad = []
    for row in manifest["files"]:
        path = TREE / row["path"]
        if not path.is_file() or sha(path) != row["sha256"]:
            bad.append(row["path"])
    listed = {r["path"] for r in manifest["files"]}
    extra = sorted(set(shipped_files()) - listed)
    print("checked %d files: %d mismatched/missing, %d unlisted" % (len(manifest["files"]), len(bad), len(extra)))
    for p in bad + extra:
        print("  ", p)
    return 1 if bad or extra else 0


def diff(upstream: Path) -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    differing = []
    for row in manifest["files"]:
        up = row["origin"]
        if row["origin"].startswith("authored"):
            continue
        candidate = upstream / up
        if not candidate.is_file():
            differing.append((row["path"], "absent upstream"))
        elif sha(candidate) != row["sha256"]:
            differing.append((row["path"], "differs from upstream"))
    print("files compared with the full tree: %d; edited/derived: %d" % (len(manifest["files"]), len(differing)))
    for p, why in differing:
        print("  %-80s %s" % (p, why))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("action", choices=("verify", "diff", "make"))
    ap.add_argument("--upstream", type=Path)
    args = ap.parse_args(argv)
    if args.action == "verify":
        return verify()
    if args.action in ("diff", "make") and args.upstream is None and args.action == "diff":
        ap.error("--upstream FULL_TREE is required for diff")
    if args.action == "diff":
        return diff(args.upstream)
    manifest = make(args.upstream)
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print("wrote", MANIFEST.name, "with", len(manifest["files"]), "files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
