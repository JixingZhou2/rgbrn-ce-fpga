#!/usr/bin/env python3
"""E13: one consistent resource scope for Table II / section IV-A.

The paper mixes four different metrics in the DSP column (1622/1731/1940) and mixes
"LUT primitives" with "CLB LUTs".  This script puts every build/stage on one table with
the metric name explicit, and documents the conversions.

Inputs (all tracked in the repository)
  6_experiments/tgn_af/eval/hw_synth/comparison.json   (two OOC builds: V3 and mixed A-F weights)
  6_experiments/resource_scope/inputs/p0_1_v3_synth_build_result.json   (OOC V3 build record)
  6_experiments/resource_scope/inputs/fpga_implementation.csv           (r1/g3/jtf3 routed numbers)
Output (default <repo>/work/resource_scope/, --out-dir to change; the tracked e13_scope.* are the
recorded result and are reproduced exactly by this script)
  e13_scope.json / .csv / .md
"""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next((p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()), HERE.parents[1])


def sha(path):
    p = Path(path)
    return hashlib.file_digest(p.open("rb"), "sha256").hexdigest() if p.is_file() else None


def rel(path):
    try:
        return Path(path).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, default=REPO / "work" / "resource_scope")
    args = ap.parse_args(argv)
    comp_path = REPO / "6_experiments/tgn_af/eval/hw_synth/comparison.json"
    comp = json.loads(comp_path.read_text(encoding="utf-8"))
    uf = comp["reports"]["utilization_flat"]
    p0_1_path = HERE / "inputs" / "p0_1_v3_synth_build_result.json"
    p0_1 = json.loads(p0_1_path.read_text(encoding="utf-8"))
    routed_path = HERE / "inputs" / "fpga_implementation.csv"
    routed = list(csv.DictReader(routed_path.open(encoding="utf-8-sig")))
    by_build = {row["build"]: row for row in routed}

    rows = [
        {
            "stage": "OOC core synthesis (V3 TGn-B weights)",
            "scope": "channel_first CE core IP alone, synth only",
            "lut_metric": "CLB LUTs", "lut": uf["a"]["CLB LUTs*"],
            "lut_primitives": comp["structural_comparison"]["build_result"]["LUT_primitives"],
            "ff_metric": "FF primitives", "ff": comp["structural_comparison"]["build_result"]["FF_primitives"],
            "dsp48e2": comp["structural_comparison"]["build_result"]["DSP48E2"],
            "ramb18": comp["structural_comparison"]["build_result"]["RAMB18E2"],
            "ramb36": comp["structural_comparison"]["build_result"]["RAMB36E2"],
            "wns_ns": None, "whs_ns": None,
            "setup_slack_ns": p0_1["setup_slack_ns"], "hold_slack_ns": p0_1["hold_slack_ns"],
            "source": "results/tgn_generalization_20261123/eval/hw_synth/comparison.json + verification/p0_1_v3_synth_20261120/build_result.json",  # provenance of the inputs in the research workspace
            "note": "synth-only; post-route numbers for this core do not exist (E5 covers that gap)",
        },
        {
            "stage": "OOC core synthesis (mixed A-F weights)",
            "scope": "same RTL, six MEMs replaced, synth only",
            "lut_metric": "CLB LUTs", "lut": uf["b"]["CLB LUTs*"],
            "lut_primitives": comp["structural_comparison"]["build_result_b"]["LUT_primitives"],
            "ff_metric": "FF primitives", "ff": comp["structural_comparison"]["build_result_b"]["FF_primitives"],
            "dsp48e2": comp["structural_comparison"]["build_result_b"]["DSP48E2"],
            "ramb18": comp["structural_comparison"]["build_result_b"]["RAMB18E2"],
            "ramb36": comp["structural_comparison"]["build_result_b"]["RAMB36E2"],
            "wns_ns": None, "whs_ns": None,
            "setup_slack_ns": None, "hold_slack_ns": None,
            "source": "results/tgn_generalization_20261123/eval/hw_synth/comparison.json",
            "note": "weight-dependent constant propagation changes LUT/FF/DSP slightly; same worst paths",
        },
    ]
    for build, label in (("r1", "r1: accepted paper build (legacy weights, PS)"),
                         ("g3", "g3: V3 weights, PS build"),
                         ("jtf3", "jtf3: V3 weights, PS-free board platform")):
        row = by_build[build]
        rows.append({
            "stage": "System routed: " + label,
            "scope": "whole block design, post-route/flat",
            "lut_metric": "CLB LUTs", "lut": int(float(row["lut_total"])),
            "lut_primitives": None,
            "ff_metric": "CLB Registers", "ff": int(float(row["ff"])),
            "dsp48e2": int(float(row["dsp"])),
            "ramb18": int(float(row["ramb18"])),
            "ramb36": int(float(row["ramb36"])),
            "wns_ns": float(row["wns_ns"]), "whs_ns": float(row["whs_ns"]),
            "setup_slack_ns": None, "hold_slack_ns": None,
            "source": "docs/paper/board_20261121/data/fpga_implementation.csv",
            "note": row.get("power_note") or "",
        })

    table_md = ["| stage | LUT metric | LUT | LUT primitives | FF metric | FF | DSP48E2 | RAMB18 | RAMB36 | WNS/WHS (ns) | source |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        wns = ("%+.3f / %+.3f" % (row["wns_ns"], row["whs_ns"])) if row["wns_ns"] is not None else \
              ("setup %+.3f / hold %+.3f" % (row["setup_slack_ns"], row["hold_slack_ns"]) if row["setup_slack_ns"] is not None else "n/a")
        table_md.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            row["stage"], row["lut_metric"], row["lut"], row["lut_primitives"] or "-",
            row["ff_metric"], row["ff"], row["dsp48e2"], row["ramb18"], row["ramb36"], wns,
            row["source"].split(" + ")[0]))

    doc = {
        "schema": "tcas1_supp.e13_scope/1",
        "task": "E13: unify the LUT/DSP scope used in Table II and sections IV-A/VI-D",
        "rows": rows,
        "metric_definitions": {
            "CLB LUTs": "CLB LUT + LUTRAM (one LUT6 can be split; this is the utilization-report row 'CLB LUTs')",
            "LUT primitives": "number of placed LUT1..LUT6 primitives (larger than CLB LUTs; NOT comparable)",
            "DSP48E2": "DSP48E2 primitive count (same metric at OOC and system level)",
            "CLB Registers": "utilization-report 'CLB Registers' row (post-route flat)",
        },
        "conclusion": [
            "Use CLB LUTs + CLB Registers + DSP48E2 for every row; never compare LUT_primitives (235,767/235,657) with CLB LUTs (185,093/184,912).",
            "The DSP span is explained by scope: 1,622 = CE core alone (OOC synth), 1,731 = whole system with V3 weights (g3/jtf3), 1,940 = r1 legacy build with different weights/build flow.",
            "The frozen r1 row is a legacy build: its LUT/FF/DSP/BRAM and timing stand, but its power row is from g2 (paper claim C36) and its weight set is not V3 - E12 addresses this with a V3 rebuild.",
        ],
        "sources": {
            "hw_synth_comparison": rel(comp_path),
            "hw_synth_comparison_sha256": sha(comp_path),
            "p0_1_v3_synth": rel(p0_1_path),
            "p0_1_v3_synth_sha256": sha(p0_1_path),
            "fpga_implementation": rel(routed_path),
            "fpga_implementation_sha256": sha(routed_path),
        },
        "table_markdown": "\n".join(table_md) + "\n",
    }
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "e13_scope.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    with (out / "e13_scope.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["stage", "scope", "lut_metric", "lut", "lut_primitives", "ff_metric", "ff",
                  "dsp48e2", "ramb18", "ramb36", "wns_ns", "whs_ns", "setup_slack_ns",
                  "hold_slack_ns", "source", "note"]
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})
    (out / "e13_scope.md").write_text(doc["table_markdown"], encoding="utf-8")
    print(doc["table_markdown"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
