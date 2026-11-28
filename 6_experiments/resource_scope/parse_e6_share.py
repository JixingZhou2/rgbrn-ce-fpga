#!/usr/bin/env python3
"""E6: parse the hierarchical utilization report of the routed PS-free design and
report the dot11_i receiver subtree and the channel-first CE engine share.

The report is an indented table; indentation defines the hierarchy, so a path stack
rebuilt from the leading spaces gives the full instance path of every row.

Inputs : --report FILE   the report written by e6_hier_util.tcl (Vivado `report_utilization -hierarchical`;
                          it is not tracked because Vivado reports embed host and path strings), or
         --from-csv      the tracked e6_ce_share.csv (the parsed rows of the recorded report) - recomputes the
                          shares without Vivado
Output : <out-dir>/e6_ce_share.json and e6_ce_share.csv (default <repo>/work/resource_scope/; the tracked
         files of this folder are the recorded result of the report of 2026-11-24)

    python parse_e6_share.py --from-csv                 # recompute the shares from the tracked rows
    python parse_e6_share.py --report <e6_hier_util.rpt>
"""
import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next((p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()), HERE.parents[1])
RPT = None
OUT = None
NUMERIC = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|")
CELL = re.compile(r"^\|\s*(.*?)\s*\|\s*(.*?)\s*\|")


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def parse():
    rows = []
    stack = []  # (indent, display name)
    for line in RPT.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("|"):
            continue
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
        if len(parts) < 11:
            continue
        last = parts[-9:]
        if not all(re.fullmatch(r"[0-9]+", p or "") for p in last):
            continue
        inst_cell, module = parts[0], parts[1]
        numbers = [int(p) for p in last]
        if not inst_cell:
            continue
        stripped = inst_cell.strip()
        indent = len(inst_cell) - len(inst_cell.lstrip())
        name = stripped
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = "/".join([s[1] for s in stack] + [name])
        stack.append((indent, name))
        rows.append({
            "path": path, "instance": name, "module": module,
            "total_luts": numbers[0], "logic_luts": numbers[1],
            "lutram": numbers[2], "srls": numbers[3],
            "ffs": numbers[4], "ramb36": numbers[5],
            "ramb18": numbers[6], "uram": numbers[7], "dsp": numbers[8],
        })
    return rows


def rows_from_csv(path):
    ints = ("total_luts", "logic_luts", "lutram", "srls", "ffs", "ramb36", "ramb18", "uram", "dsp")
    rows = []
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            for k in ints:
                row[k] = int(row[k])
            rows.append(row)
    return rows


def main(argv=None):
    global RPT, OUT
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--from-csv", nargs="?", const=str(HERE / "e6_ce_share.csv"), default=None)
    ap.add_argument("--out-dir", type=Path, default=REPO / "work" / "resource_scope")
    args = ap.parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    OUT = args.out_dir / "e6_ce_share.json"
    if args.from_csv:
        RPT = Path(args.from_csv)
        rows = rows_from_csv(RPT)
    else:
        RPT = args.report
        if RPT is None or not RPT.is_file():
            raise SystemExit("give --report <e6_hier_util.rpt> or --from-csv")
        rows = parse()
    top = rows[0] if rows else None
    dot11 = next((r for r in rows if r["path"].endswith("dot11_i")), None)
    core = next((r for r in rows if "ce_core_cf_adapter" in r["module"] and r["instance"] == "u_core"), None)
    stream = next((r for r in rows if "ce_cf_stream" in r["module"] and r["instance"] == "u_stream"), None)

    def share(value, total):
        return round(100.0 * value / total, 2) if total and value is not None else None

    doc = {
        "schema": "tcas1_supp.e6_ce_share/1",
        "task": "E6: system-level CE-subtree resource breakdown (routed PS-free jtf3 design)",
        "report": RPT.name, "report_sha256": sha(RPT),
        "system": top,
        "dot11_subtree": dot11,
        "ce_core_subtree": core,
        "ce_stream_subtree": stream,
        "shares_pct_of_system": {
            "dot11_lut": share(dot11["total_luts"], top["total_luts"]) if dot11 else None,
            "dot11_ff": share(dot11["ffs"], top["ffs"]) if dot11 else None,
            "dot11_dsp": share(dot11["dsp"], top["dsp"]) if dot11 else None,
            "ce_core_lut": share(core["total_luts"], top["total_luts"]) if core else None,
            "ce_core_ff": share(core["ffs"], top["ffs"]) if core else None,
            "ce_core_dsp": share(core["dsp"], top["dsp"]) if core else None,
            "ce_stream_lut": share(stream["total_luts"], top["total_luts"]) if stream else None,
            "ce_stream_ff": share(stream["ffs"], top["ffs"]) if stream else None,
            "ce_stream_dsp": share(stream["dsp"], top["dsp"]) if stream else None,
        },
        "rows": rows,
        "status": "PASS" if top and dot11 and core else "REVIEW",
    }
    OUT.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    with (args.out_dir / "e6_ce_share.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["path", "instance", "module", "total_luts",
                                                "logic_luts", "lutram", "srls", "ffs",
                                                "ramb36", "ramb18", "uram", "dsp"])
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    print(json.dumps({"status": doc["status"],
                      "system_lut": top["total_luts"] if top else None,
                      "dot11_path": dot11["path"] if dot11 else None,
                      "ce_core": core, "ce_stream": stream,
                      "shares_pct": doc["shares_pct_of_system"]}, indent=1)[:3000])
    return 0 if doc["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())