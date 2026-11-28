"""Export two checkpoints through the upstream checkpoint-to-RTL exporter and compare.

Both checkpoints are run through the exact one-call export path used by the RTL
co-simulation flow (3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py,
which itself calls paper_experiments/export_cpp.py and the rtl_export helpers).
The comparison parses the generated artifacts instead of trusting file hashes:

  * floating C++ header: symbol set, declaration order, C type, dimensions, values
  * six fixed-point parameter memories: word count, word width, address map,
    per-region integer values
  * bnn_params.json: geometry, formats, dilation lists, per-layer key structure
  * export manifests: schema, geometry, tensor/parameter counts, quantization text
  * the generated fixed-point C++ header (mem2hdr.py output)

Outputs: export_compare.json and export_compare.csv under --out-dir, plus the
exports themselves under --out-dir/exports/<label>/ (never overwritten).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import common

ARCHITECTURE_DEFINES = (
    "CE_NOISE_MODE", "CE_NBLOCK", "CE_CH", "CE_NFFT", "CE_GROUPS", "CE_CPG",
    "CE_K", "CE_KIO", "CE_BN_EPS",
)
DERIVED_DEFINES = ("CE_TAG", "CE_MU", "CE_S_RAW")
ARCHITECTURE_ARRAYS = ("CE_DILS_C1", "CE_DILS_C2", "CE_TONE_MASK", "CE_LTS_SIGN")
ARCH_SIGN_MASK_ARRAYS = ("CE_C1_W", "CE_C2_W")

# bnn_fp_layers.mem address map (ce_core_rtl_defs.vh CE_FP_* macros).
FP_REGIONS = (
    ("stem_w", 0, 1280), ("stem_b", 1280, 1344), ("head_w", 1344, 2004),
    ("head_b", 2004, 2006), ("mu", 2006, 2007), ("gate_s", 2007, 2008),
)
# bnn_snr.mem address map (export_snr_params.py).
SNR_REGIONS = (
    ("KDB_constant", 0, 1), ("TDB_constant", 1, 41), ("MU_model", 64, 65),
    ("TLN2_model", 65, 66), ("GS_model", 66, 67), ("FMT_constant", 67, 68),
    ("TE_model", 73, 115),
)

RTL_MANIFEST_STRUCTURAL_FIELDS = (
    "schema_version", "format", "status", "source_format", "batchnorm_epsilon",
    "state_tensor_count", "parameter_word_count", "saturation_count",
    "normalization", "float_header_binding", "model_config",
)
FLOAT_HEADER_MANIFEST_FIELDS = (
    "schema_version", "format", "model_config", "real_parameter_encoding",
    "binary_sign_encoding", "scope", "exporter_sha256", "source_hashes",
)
EXPECTED_DIFFERING_MANIFEST_FIELDS = (
    "checkpoint", "checkpoint_sha256", "parameters_dir", "float_header",
    "fixed_header", "normalized_checkpoint", "normalized_checkpoint_sha256",
    "manifest", "artifact_sha256", "parameter_comparison",
    "matches_canonical_parameters", "canonical_parameters_dir",
    "weights_file", "weights_sha256",
)


def file_size(path) -> int:
    return Path(path).stat().st_size


def compare_header(left: dict, right: dict) -> dict:
    """Structural + value comparison of two parsed floating C++ headers."""
    defines_left, defines_right = left["defines"], right["defines"]
    arrays_left, arrays_right = left["arrays"], right["arrays"]
    define_rows, differing_defines = [], []
    for name in defines_left:
        if name not in defines_right:
            continue
        equal = defines_left[name] == defines_right[name]
        kind = "architecture" if name in ARCHITECTURE_DEFINES else ("derived" if name in DERIVED_DEFINES else "other")
        row = {"name": name, "kind": kind, "equal": equal,
               "value_a": defines_left[name], "value_b": defines_right[name]}
        define_rows.append(row)
        if not equal:
            differing_defines.append(name)
    array_rows, differing_arrays = [], []
    total_scalars = 0
    for name in arrays_left:
        if name not in arrays_right:
            continue
        a, b = arrays_left[name], arrays_right[name]
        entry = {
            "name": name, "type_a": a["type"], "type_b": b["type"],
            "shape_a": a["shape"], "shape_b": b["shape"], "numel": a["numel"],
            "type_equal": a["type"] == b["type"], "shape_equal": a["shape"] == b["shape"],
        }
        total_scalars += a["numel"]
        if a["shape"] == b["shape"] and a["type"] == b["type"]:
            if a["type"] in {"uint64_t", "uint16_t"}:
                a_values = np.asarray(a["values"], dtype=np.uint64)
                b_values = np.asarray(b["values"], dtype=np.uint64)
                differing_words = int(np.count_nonzero(a_values ^ b_values))
                bits = a["numel"] * (64 if a["type"] == "uint64_t" else 16)
                entry.update({
                    "kind": "sign_mask" if name in ARCH_SIGN_MASK_ARRAYS else "integer_constant",
                    "equal": differing_words == 0,
                    "differing_words": differing_words,
                    "differing_word_fraction": differing_words / a["numel"] if a["numel"] else 0.0,
                    "hamming_bits": common.hamming_bits(a["values"], b["values"], 64 if a["type"] == "uint64_t" else 16),
                    "total_bits": bits,
                })
            else:
                entry.update({"kind": "float", **common.numeric_delta(a["values"], b["values"])})
        else:
            entry["equal"] = False
        array_rows.append(entry)
        if not entry.get("equal", False):
            differing_arrays.append(name)
    order_equal = ([kind_name for kind_name in left["declaration_order"]]
                   == [kind_name for kind_name in right["declaration_order"]])
    symbol_names_left = [name for _, name in left["declaration_order"]]
    symbol_names_right = [name for _, name in right["declaration_order"]]
    architecture_arrays_identical = all(
        row.get("equal", False) for row in array_rows
        if row["name"] in ARCHITECTURE_ARRAYS and row["type_equal"] and row["shape_equal"]
    )
    architecture_defines_identical = all(
        row["equal"] for row in define_rows if row["kind"] == "architecture"
    )
    return {
        "symbol_names_equal": symbol_names_left == symbol_names_right,
        "declaration_order_equal": order_equal,
        "symbol_count": [left["symbol_count"], right["symbol_count"]],
        "define_count": [len(defines_left), len(defines_right)],
        "array_count": [len(arrays_left), len(arrays_right)],
        "total_array_scalars": total_scalars,
        "all_types_and_shapes_equal": bool(
            len(arrays_left) == len(arrays_right)
            and all(row["type_equal"] and row["shape_equal"] for row in array_rows)
        ),
        "differing_defines": differing_defines,
        "differing_arrays": differing_arrays,
        "defines": define_rows,
        "arrays": array_rows,
        "architecture_defines_identical": architecture_defines_identical,
        "architecture_arrays_identical": architecture_arrays_identical,
        "all_values_identical": not differing_defines and not differing_arrays,
    }


def compare_fixed_header(left: dict, right: dict) -> dict:
    """Compare the mem2hdr.py fixed-point C header generated from the MEMs."""
    define_rows = []
    for name in left["defines"]:
        if name not in right["defines"]:
            continue
        define_rows.append({"name": name, "equal": left["defines"][name] == right["defines"][name],
                            "value_a": left["defines"][name], "value_b": right["defines"][name]})
    array_rows = []
    for name in left["arrays"]:
        if name not in right["arrays"]:
            continue
        a, b = left["arrays"][name], right["arrays"][name]
        row = {"name": name, "type_a": a["type"], "type_b": b["type"],
               "shape_a": a["shape"], "shape_b": b["shape"], "numel": a["numel"]}
        if a["type"] == b["type"] and a["shape"] == b["shape"]:
            row["differing_words"] = int(sum(1 for x, y in zip(a["values"], b["values"]) if x != y))
            row["equal"] = row["differing_words"] == 0
        else:
            row["equal"] = False
        array_rows.append(row)
    return {
        "symbol_names_equal": [name for _, name in left["declaration_order"]] == [name for _, name in right["declaration_order"]],
        "all_types_and_shapes_equal": all(row["type_a"] == row["type_b"] and row["shape_a"] == row["shape_b"]
                                          for row in array_rows),
        "defines": define_rows,
        "arrays": array_rows,
        "all_values_identical": all(row["equal"] for row in array_rows),
    }


def decode_fields(name: str, words: list):
    """Decode a parameter MEM into semantic signed integer fields."""
    fields = {}
    if name == "bnn_rsign.mem":
        fields["beta_Q6_10"] = [common.signed_word(word, 16) for word in words]
    elif name == "bnn_rprelu.mem":
        fields["gamma_Q6_10"] = [common.signed_word(word >> 32, 16) for word in words]
        fields["zeta_Q6_10"] = [common.signed_word(word >> 16, 16) for word in words]
        fields["slope_Q5_11"] = [common.signed_word(word, 16) for word in words]
    elif name == "bnn_affine.mem":
        fields["scale_Q4_16"] = [common.signed_word(word >> 16, 20) for word in words]
        fields["bias_Q6_10"] = [common.signed_word(word, 16) for word in words]
    elif name == "bnn_fp_layers.mem":
        for region, start, stop in FP_REGIONS:
            fields[region + "_Q"] = [common.signed_word(word, 16) for word in words[start:stop]]
    elif name == "bnn_snr.mem":
        for region, start, stop in SNR_REGIONS:
            fields[region + "_Q11_48"] = [common.signed_word(word, 60) for word in words[start:stop]]
    return fields


def compare_memories(params_a: Path, params_b: Path) -> dict:
    files, field_rows = [], []
    for name, depth, width in common.PARAMETER_LAYOUT:
        words_a = common.parse_mem(params_a / name, depth, width)
        words_b = common.parse_mem(params_b / name, depth, width)
        differing = int(sum(1 for x, y in zip(words_a, words_b) if x != y))
        entry = {
            "file": name, "words": depth, "width_bits": width, "total_bits": depth * width,
            "canonical_words_sha256_a": common.memory_words_sha256(words_a, width),
            "canonical_words_sha256_b": common.memory_words_sha256(words_b, width),
            "differing_words": differing,
            "differing_word_fraction": differing / depth if depth else 0.0,
            "differing_bits": common.hamming_bits(words_a, words_b, width),
            "file_bytes_a": file_size(params_a / name),
            "file_bytes_b": file_size(params_b / name),
            "identical": differing == 0,
        }
        entry["file_bytes_equal"] = entry["file_bytes_a"] == entry["file_bytes_b"]
        if name == "bnn_weights.mem":
            layers = []
            for layer in range(14):
                flips = 0
                differing_layer = 0
                for offset in range(64 * 3):
                    address = layer * 64 * 3 + offset
                    word_a, word_b = words_a[address], words_b[address]
                    flips += int(bin(word_a ^ word_b).count("1"))
                    differing_layer += int(word_a != word_b)
                layers.append({"layer": f"L={layer}", "words": 64 * 3,
                               "differing_words": differing_layer,
                               "sign_bit_flips": flips, "weight_count": 64 * 3 * 64,
                               "sign_flip_fraction": flips / (64 * 3 * 64)})
            entry["per_layer"] = layers
            entry["total_sign_bit_flips"] = sum(row["sign_bit_flips"] for row in layers)
        elif name != "bnn_weights.mem":
            fields_a = decode_fields(name, words_a)
            fields_b = decode_fields(name, words_b)
            comparisons = {}
            for field in fields_a:
                values_a, values_b = fields_a[field], fields_b[field]
                differences = [x - y for x, y in zip(values_a, values_b)]
                differing = int(sum(1 for value in differences if value != 0))
                comparisons[field] = {
                    "count": len(values_a),
                    "differing_count": differing,
                    "differing_fraction": differing / len(values_a) if values_a else 0.0,
                    "max_abs_int_delta": int(max((abs(value) for value in differences), default=0)),
                    "sum_abs_int_delta": int(sum(abs(value) for value in differences)),
                    "equal": differing == 0,
                }
                field_rows.append({"file": name, "field": field, "count": len(values_a),
                                   "differing_count": differing, "max_abs_int_delta":
                                   comparisons[field]["max_abs_int_delta"]})
            entry["fields"] = comparisons
        files.append(entry)
        field_rows.append({"file": name, "field": "<words>", "count": depth,
                           "differing_count": differing, "max_abs_int_delta": ""})
    layout_equal = (len(files) == len(common.PARAMETER_LAYOUT)
                    and all(row["words"] == depth and row["width_bits"] == width
                            for row, (_, depth, width) in zip(files, common.PARAMETER_LAYOUT)))
    return {
        "files": files,
        "field_comparisons": field_rows,
        "file_count": len(files),
        "total_words": sum(row["words"] for row in files),
        "layout_equal": layout_equal,
        "all_file_bytes_equal": all(row["file_bytes_equal"] for row in files),
        "all_values_identical": all(row["identical"] for row in files),
        "files_with_differences": [row["file"] for row in files if not row["identical"]],
    }


def compare_parameter_json(path_a: Path, path_b: Path) -> dict:
    left = json.loads(Path(path_a).read_text(encoding="utf-8"))
    right = json.loads(Path(path_b).read_text(encoding="utf-8"))

    def equal(key):
        return left.get(key) == right.get(key)

    layers_left = left.get("layers", [])
    layers_right = right.get("layers", [])
    layer_keys_equal = bool(layers_left) and all(
        list(a.keys()) == list(b.keys()) for a, b in zip(layers_left, layers_right)
    )
    layer_dilations_equal = bool(layers_left) and all(
        a.get("dilations") == b.get("dilations") for a, b in zip(layers_left, layers_right)
    )
    different_layers = 0
    for a, b in zip(layers_left, layers_right):
        if any(a.get(key) != b.get(key) for key in a):
            different_layers += 1

    def shape_of(value):
        if isinstance(value, list):
            return [shape_of(item) for item in value] if value and isinstance(value[0], list) else [len(value)]
        return None

    structure = {
        "top_level_keys_equal": sorted(left.keys()) == sorted(right.keys()),
        "geometry_equal": all(equal(key) for key in ("NB", "NL", "CH", "NFFT", "K", "KIO")),
        "formats_equal": equal("formats"),
        "dilations_equal": equal("dilations"),
        "layer_count_equal": len(layers_left) == len(layers_right) and len(layers_left) == 14,
        "layer_keys_equal": layer_keys_equal,
        "layer_dilations_equal": layer_dilations_equal,
        "tone_mask_equal": equal("tone_mask"),
        "lts_sign_equal": equal("lts_sign"),
        "saturated_equal": left.get("saturated") == right.get("saturated"),
        "weights_hex_structure_equal": shape_of(left.get("weights_hex", {}).get("data"))
                                      == shape_of(right.get("weights_hex", {}).get("data")),
        "stem_head_keys_equal": (sorted(left.get("stem", {})) == sorted(right.get("stem", {}))
                                 and sorted(left.get("head", {})) == sorted(right.get("head", {}))
                                 and sorted(left.get("gate", {})) == sorted(right.get("gate", {}))
                                 and sorted(left.get("bn_out", {})) == sorted(right.get("bn_out", {}))),
    }
    return {
        "structure": structure,
        "all_structure_equal": all(structure.values()),
        "layers_with_numeric_differences": different_layers,
        "gate_values": {"a": left.get("gate"), "b": right.get("gate")},
        "formats_a": left.get("formats"),
        "file_bytes": [file_size(path_a), file_size(path_b)],
    }


def compare_shipped_snapshots(label: str, params_dir: Path, snapshots: dict) -> dict:
    """Check whether an export reproduces a shipped parameter snapshot word-for-word."""
    results = {}
    for snapshot_name, snapshot_dir in snapshots.items():
        if not snapshot_dir.is_dir():
            results[snapshot_name] = {"available": False, "path": common.posix(snapshot_dir)}
            continue
        per_file, mismatches = {}, 0
        for name, depth, width in common.PARAMETER_LAYOUT:
            candidate = snapshot_dir / name
            if not candidate.is_file():
                per_file[name] = {"available": False}
                continue
            exported = common.parse_mem(params_dir / name, depth, width)
            shipped = common.parse_mem(candidate, depth, width)
            differing = int(sum(1 for x, y in zip(exported, shipped) if x != y))
            mismatches += differing
            per_file[name] = {"available": True, "mismatched_words": differing,
                              "equal": differing == 0,
                              "canonical_words_sha256": common.memory_words_sha256(shipped, width)}
        results[snapshot_name] = {
            "available": True, "path": common.posix(snapshot_dir),
            "per_file": per_file, "total_mismatched_words": mismatches,
            "matches_exactly": mismatches == 0,
        }
    return {"label": label, "snapshots": results}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint-a", required=True)
    parser.add_argument("--checkpoint-b", required=True)
    parser.add_argument("--label-a", default="")
    parser.add_argument("--label-b", default="")
    parser.add_argument("--out-dir", default=str(common.campaign_paths.ARCH_OUT),
                        help="default: <repo>/work/arch_independence")
    parser.add_argument("--repo-root", default="")
    parser.add_argument("--skip-shipped-snapshots", action="store_true")
    common.campaign_paths.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    common.campaign_paths.refuse_recorded(parser, args.overwrite_recorded, args.out_dir)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    exports_dir = out_dir / "exports"
    if exports_dir.exists():
        print(f"export_compare: refusing to overwrite existing exports: {common.posix(exports_dir)}",
              file=sys.stderr)
        print("             choose a new --out-dir (run_all.ps1 always creates a fresh run directory).",
              file=sys.stderr)
        return 2
    repo = Path(args.repo_root).resolve() if args.repo_root else common.default_repo_root()
    checkpoint_a, checkpoint_b = Path(args.checkpoint_a).resolve(), Path(args.checkpoint_b).resolve()
    label_a = args.label_a or common.label_from_path(checkpoint_a)
    label_b = args.label_b or common.label_from_path(checkpoint_b)
    if label_a == label_b:
        print("export_compare: labels must differ", file=sys.stderr)
        return 2

    upstream = common.Upstream(repo)
    exporter = upstream.rtl_checkpoint_export()
    exports_dir.mkdir(parents=True, exist_ok=False)

    export_records = {}
    for label, checkpoint in ((label_a, checkpoint_a), (label_b, checkpoint_b)):
        destination = exports_dir / label
        try:
            manifest = exporter.export_checkpoint(checkpoint, destination)
        except Exception as error:  # noqa: BLE001 - the exporter validates aggressively
            print(f"export_compare: export failed for {label}: {type(error).__name__}: {error}",
                  file=sys.stderr)
            return 2
        export_records[label] = {"checkpoint": common.posix(checkpoint),
                                 "checkpoint_sha256": common.sha256_file(checkpoint),
                                 "checkpoint_bytes": checkpoint.stat().st_size,
                                 "export_dir": common.posix(destination),
                                 "manifest": manifest}
        print(f"export_compare: exported {label} -> {common.posix(destination)}")

    headers = {}
    fixed_headers = {}
    for label, record in export_records.items():
        export_dir = Path(record["export_dir"])
        headers[label] = common.parse_header(export_dir / "ce_core_weights_s16mr_pc.h")
        fixed_path = Path(record["manifest"]["fixed_header"])
        fixed_headers[label] = common.parse_header(fixed_path) if fixed_path.is_file() else None
        record["float_header"] = {
            "path": common.posix(export_dir / "ce_core_weights_s16mr_pc.h"),
            "sha256": headers[label]["sha256"],
            "bytes": file_size(export_dir / "ce_core_weights_s16mr_pc.h"),
        }
        record["fixed_header"] = {
            "path": common.posix(fixed_path),
            "sha256": common.sha256_file(fixed_path) if fixed_path.is_file() else None,
            "bytes": file_size(fixed_path) if fixed_path.is_file() else 0,
        }
        params_dir = Path(record["manifest"]["parameters_dir"])
        record["parameters_dir"] = common.posix(params_dir)
        record["parameter_files"] = {
            name: {"bytes": file_size(params_dir / name),
                   "sha256": common.sha256_file(params_dir / name)}
            for name, _, _ in common.PARAMETER_LAYOUT
        }

    header_comparison = compare_header(headers[label_a], headers[label_b])
    fixed_header_comparison = (compare_fixed_header(fixed_headers[label_a], fixed_headers[label_b])
                               if fixed_headers[label_a] and fixed_headers[label_b] else None)
    memory_comparison = compare_memories(Path(export_records[label_a]["parameters_dir"]),
                                         Path(export_records[label_b]["parameters_dir"]))
    parameter_json = compare_parameter_json(Path(export_records[label_a]["parameters_dir"]) / "bnn_params.json",
                                            Path(export_records[label_b]["parameters_dir"]) / "bnn_params.json")

    rtl_manifests_a = export_records[label_a]["manifest"]
    rtl_manifests_b = export_records[label_b]["manifest"]
    rtl_manifest_fields = {
        field: {"a": rtl_manifests_a.get(field), "b": rtl_manifests_b.get(field),
                "equal": rtl_manifests_a.get(field) == rtl_manifests_b.get(field)}
        for field in RTL_MANIFEST_STRUCTURAL_FIELDS
    }
    float_manifests = {}
    for label, record in export_records.items():
        path = Path(record["export_dir"]) / "ce_core_weights_s16mr_pc.manifest.json"
        float_manifests[label] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    float_manifest_fields = {}
    if float_manifests[label_a] and float_manifests[label_b]:
        float_manifest_fields = {
            field: {"a": float_manifests[label_a].get(field), "b": float_manifests[label_b].get(field),
                    "equal": float_manifests[label_a].get(field) == float_manifests[label_b].get(field)}
            for field in FLOAT_HEADER_MANIFEST_FIELDS
        }
    differing_manifest_fields = sorted(
        {name for name in rtl_manifests_a if name not in RTL_MANIFEST_STRUCTURAL_FIELDS
         and rtl_manifests_a.get(name) != rtl_manifests_b.get(name)}
    )
    expected_differing = [name for name in differing_manifest_fields if name in EXPECTED_DIFFERING_MANIFEST_FIELDS]
    unexpected_differing = [name for name in differing_manifest_fields if name not in EXPECTED_DIFFERING_MANIFEST_FIELDS]

    snapshots = {}
    if not args.skip_shipped_snapshots:
        snapshots = {
            "hardware/params_v3": repo / "hardware/openwifi-hw-cf2r2/channel_first/model/params_v3",
            "hardware/params_v6": repo / "hardware/openwifi-hw-cf2r2/channel_first/model/params_v6",
            "simulation/channel_first/model/params": repo / "3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first/model/params",
        }
    shipped = {}
    if snapshots:
        for label in (label_a, label_b):
            shipped[label] = compare_shipped_snapshots(label, Path(export_records[label]["parameters_dir"]), snapshots)

    structural_schema_equal = bool(
        header_comparison["symbol_names_equal"] and header_comparison["declaration_order_equal"]
        and header_comparison["all_types_and_shapes_equal"]
        and memory_comparison["layout_equal"]
        and parameter_json["all_structure_equal"]
        and all(row["equal"] for row in rtl_manifest_fields.values())
        and all(row["equal"] for row in float_manifest_fields.values())
        and (fixed_header_comparison is None or (fixed_header_comparison["symbol_names_equal"]
                                                 and fixed_header_comparison["all_types_and_shapes_equal"]))
    )
    quantization_equal = bool(
        parameter_json["structure"]["formats_equal"]
        and rtl_manifest_fields["model_config"]["equal"]
        and all(row["equal"] for row in float_manifest_fields.values() if row["equal"] is not None)
    )
    shipped_matches = {
        label: [name for name, result in shipped[label]["snapshots"].items() if result.get("matches_exactly")]
        for label in shipped
    }
    verdict = {
        "both_exports_pass": all(record["manifest"].get("status") == "PASS" for record in export_records.values()),
        "same_export_schema_and_layout": structural_schema_equal,
        "same_tensor_ordering_and_declaration_order": bool(header_comparison["declaration_order_equal"]),
        "same_quantization_configuration": quantization_equal,
        "architecture_constants_identical": bool(header_comparison["architecture_defines_identical"]
                                                  and header_comparison["architecture_arrays_identical"]),
        "all_exported_values_identical": bool(header_comparison["all_values_identical"]
                                              and memory_comparison["all_values_identical"]),
        "only_values_differ": bool(structural_schema_equal
                                   and not (header_comparison["all_values_identical"]
                                            and memory_comparison["all_values_identical"])),
        "expected_manifest_fields_differ": expected_differing,
        "unexpected_manifest_fields_differ": unexpected_differing,
        "shipped_snapshot_matches": shipped_matches,
    }

    document = {
        "schema_version": common.SCHEMA_VERSION,
        "analysis": "architecture_independence_export_compare",
        "generated_utc": common.utc_now(),
        "out_dir": common.posix(out_dir),
        "environment": common.environment(),
        "upstream": upstream.code_bindings(),
        "export_chain": {
            "entry_point": "3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py::export_checkpoint",
            "steps": [
                "checkpoint -> normalized_checkpoint.pt (float32/int64 tensors copied exactly)",
                "normalized_checkpoint.pt -> ce_core_weights_s16mr_pc.h via paper_experiments/export_cpp.py",
                "float header -> six fixed-point MEM files via tools/rtl_export/export_rtl_params.py and export_snr_params.py",
                "six MEM files -> ce_core_params_fx.h via tools/rtl_export/mem2hdr.py",
            ],
            "quantization": "existing RTL formats; round-half-even; parameter export only",
        },
        "inputs": {
            label: {
                "checkpoint": record["checkpoint"],
                "checkpoint_sha256": record["checkpoint_sha256"],
                "checkpoint_bytes": record["checkpoint_bytes"],
                "export_dir": record["export_dir"],
                "manifest": record["manifest"],
                "float_header": record["float_header"],
                "fixed_header": record["fixed_header"],
                "parameter_files": record["parameter_files"],
            }
            for label, record in export_records.items()
        },
        "exported_parameter_counts": {
            "state_tensor_count": [rtl_manifests_a.get("state_tensor_count"), rtl_manifests_b.get("state_tensor_count")],
            "parameter_word_count": [rtl_manifests_a.get("parameter_word_count"), rtl_manifests_b.get("parameter_word_count")],
            "rtl_mem_files": memory_comparison["file_count"],
            "rtl_mem_words": memory_comparison["total_words"],
            "rtl_mem_depths": [depth for _, depth, _ in common.PARAMETER_LAYOUT],
            "rtl_mem_widths": [width for _, _, width in common.PARAMETER_LAYOUT],
            "float_header_symbols": header_comparison["symbol_count"],
            "float_header_array_scalars": header_comparison["total_array_scalars"],
            "float_header_bytes": [export_records[label]["float_header"]["bytes"] for label in (label_a, label_b)],
            "fixed_header_bytes": [export_records[label]["fixed_header"]["bytes"] for label in (label_a, label_b)],
            "saturation_count": [rtl_manifests_a.get("saturation_count"), rtl_manifests_b.get("saturation_count")],
        },
        "structural_comparison": {
            "manifest_fields": rtl_manifest_fields,
            "manifest_differing_fields_expected": expected_differing,
            "manifest_differing_fields_unexpected": unexpected_differing,
            "float_header_manifest_fields": float_manifest_fields,
            "float_header": header_comparison,
            "fixed_cpp_header": fixed_header_comparison,
            "rtl_parameter_memories": memory_comparison,
            "bnn_params_json": parameter_json,
        },
        "shipped_snapshot_crosscheck": shipped,
        "verdict": verdict,
        "scope": (
            "The upstream exporter chain is executed end to end for both checkpoints. Structural equality "
            "of the generated C++ header symbols/types/shapes/order, the six MEM word counts and widths, the "
            "parameter JSON geometry/formats and the export manifests proves the layout and quantization are "
            "identical; parsed per-word/per-symbol value comparison quantifies what changes. No synthesis, "
            "timing or resource-equality claim is made by this export analysis."
        ),
    }
    json_path = common.write_json(out_dir / "export_compare.json", document)

    rows = []
    for row in header_comparison["defines"]:
        rows.append({"section": "header_define", "artifact": "ce_core_weights_s16mr_pc.h", "item": row["name"],
                     "kind": row["kind"], "count": 1, "equal": row["equal"],
                     "differing_count": 0 if row["equal"] else 1, "differing_fraction": "",
                     "hamming_bits": "", "max_abs_diff": "", "l1": "", "l2": "",
                     "value_a": row["value_a"], "value_b": row["value_b"]})
    for row in header_comparison["arrays"]:
        rows.append({"section": "header_array", "artifact": "ce_core_weights_s16mr_pc.h", "item": row["name"],
                     "kind": row.get("kind", row["type_a"]), "count": row["numel"],
                     "equal": row.get("equal", False),
                     "differing_count": row.get("differing_words", ""),
                     "differing_fraction": row.get("differing_word_fraction", ""),
                     "hamming_bits": row.get("hamming_bits", ""),
                     "max_abs_diff": row.get("max_abs_diff", ""),
                     "l1": row.get("l1", ""), "l2": row.get("l2", ""),
                     "value_a": "", "value_b": ""})
    for row in memory_comparison["files"]:
        rows.append({"section": "rtl_mem_file", "artifact": "params", "item": row["file"],
                     "kind": f"uint{row['width_bits']}", "count": row["words"], "equal": row["identical"],
                     "differing_count": row["differing_words"],
                     "differing_fraction": row["differing_word_fraction"],
                     "hamming_bits": row["differing_bits"], "max_abs_diff": "", "l1": "", "l2": "",
                     "value_a": "", "value_b": ""})
        if "per_layer" in row:
            for layer in row["per_layer"]:
                rows.append({"section": "rtl_mem_region", "artifact": row["file"], "item": layer["layer"],
                             "kind": "binary_sign_layer", "count": layer["weight_count"],
                             "equal": layer["differing_words"] == 0,
                             "differing_count": layer["sign_bit_flips"],
                             "differing_fraction": layer["sign_flip_fraction"],
                             "hamming_bits": layer["sign_bit_flips"], "max_abs_diff": "", "l1": "", "l2": "",
                             "value_a": "", "value_b": ""})
        elif "fields" in row:
            for field, comparison in row["fields"].items():
                rows.append({"section": "rtl_mem_region", "artifact": row["file"], "item": field,
                             "kind": "signed_field", "count": comparison["count"],
                             "equal": comparison["equal"],
                             "differing_count": comparison["differing_count"],
                             "differing_fraction": comparison["differing_fraction"],
                             "hamming_bits": "", "max_abs_diff": comparison["max_abs_int_delta"],
                             "l1": "", "l2": "", "value_a": "", "value_b": ""})
    for label, result in shipped.items():
        for snapshot_name, snapshot in result["snapshots"].items():
            if not snapshot.get("available"):
                continue
            for name, file_result in snapshot["per_file"].items():
                if not file_result.get("available"):
                    continue
                rows.append({"section": "shipped_snapshot", "artifact": snapshot_name, "item": name,
                             "kind": "canonical_words", "count": "",
                             "equal": file_result["equal"],
                             "differing_count": file_result["mismatched_words"],
                             "differing_fraction": "", "hamming_bits": "", "max_abs_diff": "",
                             "l1": "", "l2": "", "value_a": label, "value_b": ""})
    fieldnames = ["section", "artifact", "item", "kind", "count", "equal", "differing_count",
                  "differing_fraction", "hamming_bits", "max_abs_diff", "l1", "l2", "value_a", "value_b"]
    csv_path = common.write_csv(out_dir / "export_compare.csv", fieldnames, rows)

    print(f"export_compare: {label_a} vs {label_b}")
    print(f"  exports pass: {verdict['both_exports_pass']}  schema/layout identical: {verdict['same_export_schema_and_layout']}")
    print(f"  quantization identical: {verdict['same_quantization_configuration']}  "
          f"architecture constants identical: {verdict['architecture_constants_identical']}")
    print(f"  all values identical: {verdict['all_exported_values_identical']}  "
          f"only values differ: {verdict['only_values_differ']}")
    print(f"  RTL parameter words: {memory_comparison['total_words']}  "
          f"differing words per file: "
          + ", ".join(f"{row['file']}={row['differing_words']}/{row['words']}" for row in memory_comparison["files"]))
    if shipped:
        for label in shipped:
            matches = shipped_matches[label]
            print(f"  {label} reproduces shipped snapshot(s): {matches if matches else 'none'}")
    print(f"  wrote {common.posix(json_path)}")
    print(f"  wrote {common.posix(csv_path)}")
    if not (verdict["both_exports_pass"] and verdict["same_export_schema_and_layout"]
            and verdict["same_quantization_configuration"] and verdict["only_values_differ"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
