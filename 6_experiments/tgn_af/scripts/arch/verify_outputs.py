"""Check that the architecture-independence evidence is complete and self-consistent.

Loads checkpoint_compare.json, export_compare.json and rtl_weight_path_audit.json
from one run directory and verifies:
  * every required artifact exists and parses
  * the claimed structural equalities are actually recorded as true
  * the three analyses agree with each other (parameter counts, per-layer sign
    flips, memory layout, configuration)
  * the frozen repository is unmodified (when the audit recorded the check)

Writes verification.json (into --out-dir, or --report FILE) and exits non-zero if any check fails.  A report inside
the tracked part of the repository (such as the recorded eval/arch_independence/verification.json) is refused unless
--overwrite-recorded is given; to check the recorded evidence, pass --report with a file below work/.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import common

REQUIRED_FILES = (
    "checkpoint_compare.json", "checkpoint_compare.csv",
    "export_compare.json", "export_compare.csv",
    "rtl_weight_path_audit.json", "rtl_weight_path_audit.csv",
)


def check(condition: bool, name: str, detail="") -> dict:
    return {"check": name, "passed": bool(condition), "detail": detail}


def csv_row_count(path: Path) -> int:
    with path.open("r", encoding="utf-8", newline="") as stream:
        return max(0, sum(1 for _ in csv.reader(stream)) - 1)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--report", default="", help="verification report to write (default: <out-dir>/verification.json)")
    common.campaign_paths.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir).resolve()
    report = Path(args.report).resolve() if args.report else out_dir / "verification.json"
    common.campaign_paths.refuse_recorded(parser, args.overwrite_recorded, report)
    checks = []
    for name in REQUIRED_FILES:
        path = out_dir / name
        checks.append(check(path.is_file() and path.stat().st_size > 0, f"artifact exists: {name}",
                            common.posix(path)))
    if not all(item["passed"] for item in checks):
        common.write_json(report, {"schema_version": common.SCHEMA_VERSION, "passed": False, "checks": checks})
        for item in checks:
            print(("PASS " if item["passed"] else "FAIL ") + item["check"])
        return 1

    compare = json.loads((out_dir / "checkpoint_compare.json").read_text(encoding="utf-8"))
    export = json.loads((out_dir / "export_compare.json").read_text(encoding="utf-8"))
    audit = json.loads((out_dir / "rtl_weight_path_audit.json").read_text(encoding="utf-8"))

    # ---------------- checkpoint comparison ----------------
    structural = compare["structural_equality"]
    checks.append(check(structural["all_structural_checks_pass"], "checkpoint: all structural checks pass"))
    checks.append(check(structural["validated_model_config_equal"], "checkpoint: model_config identical"))
    checks.append(check(structural["state_dict_ordered_keys_equal"], "checkpoint: ordered state-dict keys identical"))
    checks.append(check(structural["state_dict_shapes_equal"] and structural["state_dict_dtypes_equal"],
                        "checkpoint: shapes and dtypes identical"))
    summary = compare["weight_difference"]["summary"]
    checks.append(check(summary["state_tensor_keys_compared"] == structural["tensor_count"] == 249,
                        "checkpoint: 249 state tensors compared", str(structural["tensor_count"])))
    per_tensor_numel = sum(entry["numel"] for entry in compare["weight_difference"]["per_tensor"])
    checks.append(check(per_tensor_numel == structural["parameter_count"] == 181479,
                        "checkpoint: per-tensor numel sums to the 181479-parameter total",
                        f"{per_tensor_numel} vs {structural['parameter_count']}"))
    checks.append(check(summary["binary_weight_count"] == 14 * 8 * 1536,
                        "checkpoint: 172032 binary convolution weights", str(summary["binary_weight_count"])))
    per_layer = compare["weight_difference"]["sign_disagreement_per_layer"]
    checks.append(check(len(per_layer) == 14, "checkpoint: 14 binary layers summarised", str(len(per_layer))))
    checks.append(check(sum(row["binary_weights_flipped"] for row in per_layer) == summary["binary_weights_flipped"],
                        "checkpoint: per-layer flips sum to the reported total"))
    checks.append(check(0.0 < summary["binary_weight_flip_fraction"] < 1.0,
                        "checkpoint: sign flips are a partial change (not identical, not disjoint)",
                        f"{100.0 * summary['binary_weight_flip_fraction']:.4f} %"))
    forward = compare["forward_graph"]
    checks.append(check(all(item["all_finite"] for item in forward.values()),
                        "checkpoint: deterministic forward run finite for both models"))
    provenance = [compare["inputs"][label].get("adjacent_provenance", {}) for label in compare["inputs"]]
    if all(record.get("data_identity_sha256") for record in provenance):
        checks.append(check(len({record["data_identity_sha256"] for record in provenance}) == 2,
                            "checkpoint: distinct training data identities (independent training runs)"))
        # The two arms of the TGn A-F campaign deliberately share recipe and seed (only the training data differ),
        # so equal seeds are accepted; the check requires that both provenance files record a seed.
        checks.append(check(all((record.get("training_config") or {}).get("seed") is not None for record in provenance),
                            "checkpoint: training seed recorded in both provenance files (equal seeds allowed: same recipe, different data)",
                            json.dumps([(record.get("training_config") or {}).get("seed") for record in provenance])))
        checks.append(check(all((record.get("training_config") or {}).get("epochs") for record in provenance),
                            "checkpoint: both provenance files record a completed training configuration"))
    checks.append(check(len(set(item["output_sha256"] for item in forward.values())) == 2,
                        "checkpoint: forward outputs differ between the two models"))
    checks.append(check(csv_row_count(out_dir / "checkpoint_compare.csv") == 249,
                        "checkpoint: CSV has one row per state tensor",
                        str(csv_row_count(out_dir / "checkpoint_compare.csv"))))

    # ---------------- export comparison ----------------
    verdict = export["verdict"]
    checks.append(check(verdict["both_exports_pass"], "export: both exporter runs report PASS"))
    checks.append(check(verdict["same_export_schema_and_layout"], "export: identical schema and layout"))
    checks.append(check(verdict["same_tensor_ordering_and_declaration_order"],
                        "export: identical declaration order"))
    checks.append(check(verdict["same_quantization_configuration"], "export: identical quantization configuration"))
    checks.append(check(verdict["architecture_constants_identical"], "export: architecture constants identical"))
    checks.append(check(verdict["only_values_differ"], "export: only numeric values differ"))
    checks.append(check(not verdict["all_exported_values_identical"], "export: values are not identical"))
    counts = export["exported_parameter_counts"]
    checks.append(check(counts["parameter_word_count"][0] == counts["parameter_word_count"][1] ==
                        common.PARAMETER_WORD_COUNT,
                        "export: identical 7576-word parameter count", str(counts["parameter_word_count"])))
    checks.append(check(counts["rtl_mem_depths"] == [depth for _, depth, _ in common.PARAMETER_LAYOUT],
                        "export: six MEM depths match the RTL layout"))
    checks.append(check(counts["rtl_mem_widths"] == [width for _, _, width in common.PARAMETER_LAYOUT],
                        "export: six MEM widths match the RTL layout"))
    checks.append(check(counts["saturation_count"] == [0, 0], "export: no parameter saturation"))
    checks.append(check(counts["float_header_symbols"][0] == counts["float_header_symbols"][1],
                        "export: identical floating-header symbol count", str(counts["float_header_symbols"])))
    checks.append(check(counts["float_header_array_scalars"] > 0,
                        "export: floating-header scalar count recorded", str(counts["float_header_array_scalars"])))
    memories = export["structural_comparison"]["rtl_parameter_memories"]
    checks.append(check(memories["file_count"] == 6, "export: six parameter memories parsed"))
    checks.append(check(all(row["width_bits"] == width for row, (_, _, width) in
                            zip(memories["files"], common.PARAMETER_LAYOUT)),
                        "export: parsed MEM widths match the layout"))
    # Parsed word count/depth/width is the structural invariant. Raw text byte
    # length is NOT: the exported decimals take a different number of characters
    # when a value changes digits (e.g. bnn_snr.mem 5761 vs 5759 bytes between
    # two weight sets with identical 128 x 60-bit layout), so byte length cannot
    # be used as an equality check across weight sets.
    checks.append(check(
        all(row["words"] == depth and row["width_bits"] == width
            and row["total_bits"] == depth * width
            for row, (_, depth, width) in zip(memories["files"], common.PARAMETER_LAYOUT)),
        "export: all six MEM parsed depths/widths/word counts identical",
        "raw byte length depends on value text formatting and is excluded from the invariant"))
    weights = memories["files"][0]
    checks.append(check(weights["total_sign_bit_flips"] == summary["binary_weights_flipped"],
                        "cross-check: exported sign-bit flips equal checkpoint sign flips",
                        f"{weights['total_sign_bit_flips']} vs {summary['binary_weights_flipped']}"))
    exported_layers = {row["layer"]: row for row in weights["per_layer"]}
    compared_layers = {row["layer"]: row for row in per_layer}
    checks.append(check(all(exported_layers[key]["sign_bit_flips"] == compared_layers[key]["binary_weights_flipped"]
                            for key in exported_layers),
                        "cross-check: per-layer sign flips agree between the two analyses"))
    header = export["structural_comparison"]["float_header"]
    mask_bits = sum(row.get("hamming_bits", 0) for row in header["arrays"]
                    if row["name"] in {"CE_C1_W", "CE_C2_W"})
    checks.append(check(mask_bits == summary["binary_weights_flipped"],
                        "cross-check: floating-header mask bit flips equal checkpoint sign flips",
                        f"{mask_bits} vs {summary['binary_weights_flipped']}"))
    shipped = verdict.get("shipped_snapshot_matches", {})
    matching_labels = [label for label, snapshots in shipped.items() if snapshots]
    checks.append(check(len(matching_labels) == 1,
                        "export: exactly one model reproduces a shipped parameter snapshot",
                        json.dumps(shipped)))
    checks.append(check(csv_row_count(out_dir / "export_compare.csv") > 0,
                        "export: comparison CSV is non-empty",
                        str(csv_row_count(out_dir / "export_compare.csv"))))

    # ---------------- RTL audit ----------------
    layout = audit["parameter_rom_layout"]
    checks.append(check(layout["six_mem_files_referenced"], "audit: the RTL reads all six MEM files",
                        json.dumps(layout["mem_files_referenced"])))
    checks.append(check(layout["all_depths_match_layout"] and layout["all_widths_match_layout"],
                        "audit: declared ROM depths and widths match the parameter layout"))
    checks.append(check(layout["active_grouped_core_readmemh_site_count"] == 8,
                        "audit: 8 elaboration-time $readmemh loads in the grouped core",
                        str(layout["active_grouped_core_readmemh_site_count"])))
    runtime = audit["runtime_weight_path"]
    checks.append(check(not runtime["runtime_weight_load_path_exists"],
                        "audit: no runtime weight-load path"))
    checks.append(check(not runtime["rom_array_writes_outside_initial"],
                        "audit: parameter arrays are never written outside initial"))
    checks.append(check(all(not row["weight_or_config_ports"]
                            for row in runtime["top_level_ports"].values()),
                        "audit: top-level ports contain no weight/config interface"))
    checks.append(check(audit["weight_consumption"]["weight_magnitude_used_in_datapath"] is False,
                        "audit: binary weight magnitude is not used in the datapath"))
    control = audit["control_independence"]
    checks.append(check(control["data_dependent_control_condition_count"] == 0,
                        "audit: no data-dependent control conditions",
                        f"{control['condition_count_total']} conditions scanned"))
    bitstream = audit["bitstream_consequences"]
    checks.append(check(bitstream["rebuild_required"] and not bitstream["rtl_redesign_required"],
                        "audit: rebuild required, RTL redesign not required"))
    checks.append(check(not bitstream["runtime_reconfiguration_supported"],
                        "audit: no runtime reconfiguration supported"))
    cross = audit.get("cross_root_identity", {})
    if cross:
        checks.append(check(cross.get("rtl_files_byte_identical") and cross.get("ip_xci_byte_identical"),
                            "audit: simulation and hardware RTL/IP copies byte-identical"))
    manifest = audit.get("frozen_repository_manifest", {})
    if manifest.get("available"):
        checks.append(check(manifest.get("frozen_repository_unmodified", False),
                            "audit: frozen repository manifest verified unmodified",
                            manifest.get("output", "")))
    checks.append(check(audit["existing_measurements"]["development_workspace"].get("available") is not None,
                        "audit: existing-measurement section present"))
    checks.append(check(csv_row_count(out_dir / "rtl_weight_path_audit.csv") > 0,
                        "audit: audit CSV is non-empty",
                        str(csv_row_count(out_dir / "rtl_weight_path_audit.csv"))))

    # ---------------- cross-artifact configuration agreement ----------------
    config = structural["model_config"]
    export_configs = [item["manifest"]["model_config"] for item in export["inputs"].values()]
    checks.append(check(all(item == config for item in export_configs),
                        "cross-check: model_config identical across both evidence files",
                        json.dumps(config)))
    exported_state_counts = set(counts["state_tensor_count"])
    checks.append(check(exported_state_counts == {structural["tensor_count"]},
                        "cross-check: exported state-tensor count equals the compared tensor count",
                        json.dumps(sorted(exported_state_counts))))

    passed = all(item["passed"] for item in checks)
    document = {
        "schema_version": common.SCHEMA_VERSION,
        "analysis": "architecture_independence_evidence_verification",
        "generated_utc": common.utc_now(),
        "out_dir": common.posix(out_dir),
        "passed": passed,
        "check_count": len(checks),
        "failed_checks": [item["check"] for item in checks if not item["passed"]],
        "checks": checks,
        "headline_numbers": {
            "checkpoint_pair": list(compare["inputs"].keys()),
            "state_tensors": structural["tensor_count"],
            "parameters": structural["parameter_count"],
            "binary_weights": summary["binary_weight_count"],
            "binary_weights_flipped": summary["binary_weights_flipped"],
            "binary_weight_flip_fraction": summary["binary_weight_flip_fraction"],
            "float_tensor_relative_l2": summary["float_total_relative_l2"],
            "parameter_words_per_model": counts["parameter_word_count"],
            "differing_words_per_mem": {row["file"]: row["differing_words"] for row in memories["files"]},
            "mem_file_bytes": {row["file"]: [row["file_bytes_a"], row["file_bytes_b"]] for row in memories["files"]},
            "shipped_snapshot_matches": shipped,
            "readmemh_sites": layout["active_grouped_core_readmemh_site_count"],
            "runtime_weight_load_path": runtime["runtime_weight_load_path_exists"],
            "data_dependent_control_conditions": control["data_dependent_control_condition_count"],
            "rebuild_required": bitstream["rebuild_required"],
            "rtl_redesign_required": bitstream["rtl_redesign_required"],
        },
    }
    json_path = common.write_json(report, document)
    for item in checks:
        print(("PASS " if item["passed"] else "FAIL ") + item["check"]
              + (f" [{item['detail']}]" if (not item["passed"] and item["detail"]) else ""))
    print(f"verification: {sum(1 for item in checks if item['passed'])}/{len(checks)} checks passed")
    print(f"  wrote {common.posix(json_path)}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
