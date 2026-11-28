r"""Compare the two RTL co-simulation arms (secondary task-3 evidence).

Extracts the per-frame cycle counters and protocol/overlap counters from the two
XSim runs of the fixed CF2 CE core (one per weight set) and checks that the
cycle structure is identical, i.e. that changing only the six parameter MEM
contents does not change latency, frame interval or protocol timing.

Inputs are the two run records written by scripts/hw/run_cosim.ps1:
  <OutRoot>/build_records/cosim_<label>.json
(the recorded ones: eval/hw_synth/build_records/).
Each record embeds the outer and inner summary.json documents of the frozen
co-simulation flow; the per-frame counters come from the testbench latency.csv
that the inner flow reads into summary["timing_cycles"].

Exit code 0 when the cycle/protocol structure is identical and both arms passed,
1 otherwise.

Usage (repository root; --out defaults to <repo>/work/tgn_af/cosim_comparison.json,
an output inside the tracked part of the repository is refused unless
--overwrite-recorded is given):
  python -B 6_experiments\tgn_af\scripts\hw\compare_cosim.py \
      --record-a work\tgn_af\hw_synth\build_records\cosim_cosim_v3_tgnb.json \
      --record-b work\tgn_af\hw_synth\build_records\cosim_cosim_mixed_af.json \
      --label-a v3_tgnb --label-b mixed_af
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.append(str(HERE.parents[1]))    # scripts/ (campaign_paths)
import campaign_paths as cp  # noqa: E402
import memutil  # noqa: E402

INNER_CYCLE_FIELDS = (
    "timing_cycles", "frontend_to_output_cycles", "isolated_latency_cycles",
    "latency_definition", "latency_target", "overlap",
)
INNER_STRUCTURAL_FIELDS = (
    "architecture", "spatial_lanes", "engine_pe", "engine_owners", "banks",
    "banks_per_lane", "frames", "traffic", "cpp_bit_exact",
    "python_integer_values", "spatial_coverage",
)
EXPECTED_DIFFERING = (
    "checkpoint_sha256", "parameter_sha256", "python", "source_manifest_sha256",
    "output", "started_at", "finished_at", "simulation_command",
    "exported_parameters", "samples",
)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_inner(record):
    path = Path(record["output_directory"]) / "simulation" / "summary.json"
    if path.is_file():
        return load(path)
    # Fall back to the summary copy embedded in the record.
    return record.get("inner_summary")


def load_outer(record):
    path = Path(record["output_directory"]) / "summary.json"
    if path.is_file():
        return load(path)
    return record.get("outer_summary")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--record-a", required=True, type=Path)
    parser.add_argument("--record-b", required=True, type=Path)
    parser.add_argument("--label-a", default="")
    parser.add_argument("--label-b", default="")
    parser.add_argument("--out", type=Path, default=cp.WORK / "cosim_comparison.json",
                        help="default: <repo>/work/tgn_af/cosim_comparison.json")
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    cp.refuse_recorded(parser, args.overwrite_recorded, args.out)

    records = {"a": load(args.record_a), "b": load(args.record_b)}
    label_a = args.label_a or records["a"].get("label", "a")
    label_b = args.label_b or records["b"].get("label", "b")
    inner = {"a": load_inner(records["a"]), "b": load_inner(records["b"])}
    outer = {"a": load_outer(records["a"]), "b": load_outer(records["b"])}
    failures, rows = [], []

    def add(section, item, value_a, value_b, equal, note=""):
        rows.append({"section": section, "item": item, "value_a": value_a,
                     "value_b": value_b, "equal": bool(equal), "note": note})
        if not equal and section != "expected_value_difference":
            failures.append(f"{section}.{item}")

    # 1. Both arms must have passed.
    for arm in ("a", "b"):
        record = records[arm]
        add("run_status", f"{arm}.outer_status", record.get("status"), "PASS",
            record.get("status") == "PASS", "co-simulation wrapper status")
        add("run_status", f"{arm}.outer_summary_status",
            (outer[arm] or {}).get("status"), "PASS_SIMULATION",
            (outer[arm] or {}).get("status") == "PASS_SIMULATION")
        add("run_status", f"{arm}.simulation_status",
            (outer[arm] or {}).get("simulation_status"), "PASS",
            (outer[arm] or {}).get("simulation_status") == "PASS")
        if record.get("exit_code") != 0:
            failures.append(f"run_status.{arm}.exit_code")

    # 2. Structural simulation configuration must be identical.
    for field in INNER_STRUCTURAL_FIELDS:
        value_a, value_b = (inner["a"] or {}).get(field), (inner["b"] or {}).get(field)
        add("simulation_config", field, value_a, value_b, value_a == value_b,
            "frozen co-simulation binding; must be identical")

    # 3. The cycle/protocol counters must be identical element by element.
    cycle_identical = {}
    for field in INNER_CYCLE_FIELDS:
        value_a, value_b = (inner["a"] or {}).get(field), (inner["b"] or {}).get(field)
        equal = value_a == value_b
        cycle_identical[field] = equal
        add("cycle_counters", field, value_a, value_b, equal,
            "per-frame / per-protocol cycle data; must be identical")
    per_frame = (inner["a"] or {}).get("timing_cycles") or []
    frontend = (inner["a"] or {}).get("frontend_to_output_cycles") or []
    frame_rows = []
    for index in range(max(len(per_frame), len((inner["b"] or {}).get("timing_cycles") or []))):
        a_row = per_frame[index] if index < len(per_frame) else None
        b_rows = (inner["b"] or {}).get("timing_cycles") or []
        b_row = b_rows[index] if index < len(b_rows) else None
        frame_rows.append({"frame": index, "a": a_row, "b": b_row, "equal": a_row == b_row})
        if a_row != b_row:
            failures.append(f"cycle_counters.frame_{index}")

    # 4. Deliberately different inputs: checkpoint and the six MEM hashes.
    parameter_hashes = {"a": records["a"].get("parameter_sha256"),
                        "b": records["b"].get("parameter_sha256")}
    differing_parameters = [name for name in (parameter_hashes["a"] or {})
                            if (parameter_hashes["a"] or {}).get(name)
                            != (parameter_hashes["b"] or {}).get(name)]
    add("expected_value_difference", "checkpoint_sha256",
        records["a"].get("checkpoint_sha256"), records["b"].get("checkpoint_sha256"),
        records["a"].get("checkpoint_sha256") != records["b"].get("checkpoint_sha256"),
        "different checkpoints by design")
    add("expected_value_difference", "parameter_sha256",
        len(parameter_hashes["a"] or {}), len(differing_parameters) > 0,
        len(differing_parameters) > 0,
        "the frozen flow re-hashes the simulated MEM words; all six hashes differ")

    outer_checks = {arm: {key: (outer[arm] or {}).get(key) for key in
                          ("status", "simulation_status", "frames", "traffic",
                           "period_ns", "synthesis_threads")}
                    for arm in ("a", "b")}

    document = {
        "schema_version": 1,
        "analysis": "rtl_cosimulation_cycle_count_comparison",
        "generated_utc": memutil.utc_now(),
        "labels": [label_a, label_b],
        "records": {"a": memutil.posix(Path(args.record_a).resolve()),
                    "b": memutil.posix(Path(args.record_b).resolve())},
        "runs": {arm: {
            "label": records[arm].get("label"),
            "checkpoint": records[arm].get("checkpoint"),
            "checkpoint_sha256": records[arm].get("checkpoint_sha256"),
            "elapsed_seconds": records[arm].get("elapsed_seconds"),
            "frames": records[arm].get("frames"),
            "traffic": records[arm].get("traffic"),
            "output_directory": records[arm].get("output_directory"),
            "outer_summary": outer_checks[arm],
            "parameter_sha256": records[arm].get("parameter_sha256"),
        } for arm in ("a", "b")},
        "structural_match": not any(row["section"] == "simulation_config" and not row["equal"]
                                    for row in rows),
        "cycle_counters_identical": all(cycle_identical.values()),
        "cycle_counters": {field: {"identical": cycle_identical[field],
                                   "a": (inner["a"] or {}).get(field),
                                   "b": (inner["b"] or {}).get(field)}
                           for field in INNER_CYCLE_FIELDS},
        "per_frame": frame_rows,
        "frontend_to_output_cycles": {
            "a": frontend,
            "b": (inner["b"] or {}).get("frontend_to_output_cycles"),
            "identical": frontend == (inner["b"] or {}).get("frontend_to_output_cycles"),
        },
        "expected_value_differences": {
            "checkpoint_sha256": [records["a"].get("checkpoint_sha256"),
                                  records["b"].get("checkpoint_sha256")],
            "parameter_sha256_differing_mems": differing_parameters,
            "python_accuracy_metrics": "weight-dependent by design; not part of the invariance claim",
        },
        "rows": rows,
        "verdict": {
            "both_arms_pass": all(records[arm].get("status") == "PASS" for arm in ("a", "b")),
            "same_simulation_configuration": not any(
                row["section"] == "simulation_config" and not row["equal"] for row in rows),
            "identical_per_frame_cycle_counts": frame_rows and all(row["equal"] for row in frame_rows),
            "identical_protocol_overlap_counters": cycle_identical.get("overlap", False),
            "claim": "Changing only the six parameter MEM contents leaves the RTL "
                     "co-simulation per-frame cycle counts and protocol counters identical.",
        },
        "scope": ("RTL co-simulation of the fixed CF2 CE core (XSim 2025.2, 12 frames, "
                  "saturated traffic). The cycle counters are the testbench latency.csv "
                  "counters surfaced by the frozen flow as timing_cycles; no hardware "
                  "measurement, synthesis or routed timing is claimed here."),
    }
    memutil.write_json(args.out.resolve(), document)

    print(f"compare_cosim: {label_a} vs {label_b}")
    print(f"  both_arms_pass                 : {document['verdict']['both_arms_pass']}")
    print(f"  same_simulation_configuration  : {document['verdict']['same_simulation_configuration']}")
    print(f"  identical_per_frame_cycles     : {document['verdict']['identical_per_frame_cycle_counts']}")
    print(f"  identical_protocol_overlap     : {document['verdict']['identical_protocol_overlap_counters']}")
    print(f"  frontend_to_output_cycles      : {frontend}")
    print(f"  json: {args.out.resolve()}")
    if failures:
        print("  FAILURES: " + ", ".join(failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
