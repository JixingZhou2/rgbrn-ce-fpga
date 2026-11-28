"""Compare two trained RG-BRN checkpoints for architecture independence.

Evidence produced (written to --out-dir):
  checkpoint_compare.json  complete structural/weight comparison
  checkpoint_compare.csv   one row per state-dict tensor

The comparison answers: are the model configuration, the complete state-dict
key list, dtypes, shapes and the instantiated forward graph identical, while
only numeric weight values differ? Weight differences are quantified as
per-tensor L1/L2, and for the binary convolution weights as the fraction of
{-1,+1} signs that flipped (the only quantity the RTL datapath consumes).

Deterministic: CPU only, fixed dummy-input seed, no network access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import common

BINARY_WEIGHT_RE = re.compile(r"^blocks\.(\d+)\.conv([12])\.branches\.(\d+)\.weight$")
BLOCK_TENSOR_RE = re.compile(r"^blocks\.(\d+)\.(.+)$")

KIND_OVERRIDES = (
    (re.compile(r"^(mu|s_raw)$"), "gate_scalar"),
    (re.compile(r"\.beta$"), "rsign_beta"),
    (re.compile(r"\.(gamma|zeta|slope)$"), "rprelu"),
    (re.compile(r"^(stem|head)\.(weight|bias)$"), "fp_conv"),
    (re.compile(r"^bn_out\.running_(mean|var)$"), "bn_running_stat"),
    (re.compile(r"^bn_out\.(weight|bias)$"), "bn_affine"),
)


def tensor_kind(name: str, dtype) -> str:
    if BINARY_WEIGHT_RE.match(name):
        return "binary_weight"
    if name.endswith("num_batches_tracked"):
        return "counter"
    if re.search(r"\.bn[12]\.running_(mean|var)$", name):
        return "bn_running_stat"
    if re.search(r"\.bn[12]\.(weight|bias)$", name):
        return "bn_affine"
    for pattern, kind in KIND_OVERRIDES:
        if pattern.search(name):
            return kind
    return "other_float"


def tensor_rtl_layer(name: str) -> str:
    """Map a state-dict tensor to the RTL layer index L used by the parameter ROMs."""
    match = BINARY_WEIGHT_RE.match(name)
    if match:
        block, conv = int(match.group(1)), int(match.group(2))
        return f"L={2 * block + (0 if conv == 1 else 1)}"
    match = BLOCK_TENSOR_RE.match(name)
    if match:
        block, rest = int(match.group(1)), match.group(2)
        if rest.startswith("rs1."):
            return f"L={2 * block} (rsign)"
        if rest.startswith("rs2."):
            return f"L={2 * block + 1} (rsign)"
        if rest.startswith("act1."):
            return f"L={2 * block} (rprelu)"
        if rest.startswith("act_out."):
            return f"L={2 * block + 1} (rprelu)"
        if rest.startswith("conv1."):
            return f"L={2 * block} (conv)"
        if rest.startswith("conv2."):
            return f"L={2 * block + 1} (conv)"
    if name.startswith("bn_out"):
        return "L=14 (bn_out)"
    return ""


def sha256_tensor(tensor) -> str:
    array = np.ascontiguousarray(tensor.detach().cpu().numpy())
    return common.sha256_bytes(array.tobytes())


def describe_checkpoint(path: Path, upstream, seed: int) -> dict:
    model, config, checkpoint = upstream.load_checkpoint(path)
    state = {key: value.detach().cpu() for key, value in model.state_dict().items()}
    raw_keys = sorted(checkpoint.keys())
    info = {
        "path": common.posix(path),
        "sha256": common.sha256_file(path),
        "bytes": path.stat().st_size,
        "checkpoint_top_level_keys": raw_keys,
        "checkpoint_model_config": checkpoint.get("model_config"),
        "validated_model_config": config.to_dict(),
        "model_class": type(model).__name__,
        "module_tree_sha256": common.sha256_bytes(str(model).encode("utf-8")),
        "module_tree_text": str(model),
        "module_counts": dict(sorted(Counter(type(module).__name__ for module in model.modules()).items())),
        "state_tensor_count": len(state),
        "state_keys": list(state.keys()),
        "state_dtypes": {key: str(value.dtype) for key, value in state.items()},
        "state_shapes": {key: list(value.shape) for key, value in state.items()},
        "parameter_count": int(sum(value.numel() for value in state.values())),
        "trainable_parameter_count": int(sum(parameter.numel() for parameter in model.parameters())),
        "buffer_tensor_count": int(len(list(model.buffers()))),
        "run_config_sha256": common.sha256_bytes(json.dumps(checkpoint.get("run_config"), sort_keys=True, default=str).encode("utf-8")),
        "release_provenance_sha256": common.sha256_bytes(json.dumps(checkpoint.get("release_provenance"), sort_keys=True, default=str).encode("utf-8")),
    }
    provenance = checkpoint.get("release_provenance") or {}
    run_config = checkpoint.get("run_config") or {}
    info["provenance_subset"] = {
        "source_checkpoint_sha256": provenance.get("source_checkpoint_sha256"),
        "data_identity_sha256": provenance.get("data_identity_sha256"),
        "format": provenance.get("format"),
        "training_config": provenance.get("training_config"),
        "run_config_seed": run_config.get("seed"),
        "run_config_keys": sorted(run_config.keys()),
    }
    training_config = run_config.get("training_config")
    info["run_config_subset"] = {
        "training_config": training_config if isinstance(training_config, dict) else None,
        "training_config_sha256": common.sha256_bytes(
            json.dumps(training_config, sort_keys=True, default=str).encode("utf-8")),
        "training_domain_reference_plane": (run_config.get("training_domain") or {}).get("reference_plane")
        if isinstance(run_config.get("training_domain"), dict) else None,
        "data_identity": run_config.get("data_identity") if isinstance(run_config.get("data_identity"), dict) else None,
    }
    # The adjacent provenance file lives next to the checkpoint in the frozen
    # release; it records the training data identity and the original source hash.
    adjacent_provenance = path.parent / "provenance.json"
    if adjacent_provenance.is_file():
        document = json.loads(adjacent_provenance.read_text(encoding="utf-8"))
        info["adjacent_provenance"] = {
            "path": common.posix(adjacent_provenance),
            "sha256": common.sha256_file(adjacent_provenance),
            "source_checkpoint_sha256": document.get("source_checkpoint_sha256"),
            "portable_checkpoint_sha256": document.get("portable_checkpoint_sha256"),
            "data_identity_sha256": document.get("data_identity_sha256"),
            "training_config": document.get("training_config"),
            "tensor_count": document.get("tensor_count"),
            "tensors_unchanged": document.get("tensors_unchanged"),
        }
    adjacent_identity = path.parent / "data_identity.npz"
    if adjacent_identity.is_file():
        info["adjacent_data_identity_npz"] = {
            "path": common.posix(adjacent_identity),
            "sha256": common.sha256_file(adjacent_identity),
            "bytes": adjacent_identity.stat().st_size,
        }
    # Deterministic forward execution proves the graph builds and runs for this
    # checkpoint; the same input is used for both models.
    generator = np.random.default_rng(seed)
    inputs = (generator.standard_normal((3, 4, 64)).astype(np.float32) * 0.1)
    tensor = torch.from_numpy(inputs)
    with torch.inference_mode():
        output = model(tensor)
    output_array = output.detach().cpu().numpy().astype("<f4", copy=False)
    info["forward"] = {
        "input_seed": seed,
        "input_shape": list(inputs.shape),
        "input_sha256": common.sha256_bytes(inputs.astype("<f4", copy=False).tobytes()),
        "output_shape": list(output_array.shape),
        "output_dtype": str(output.dtype),
        "output_sha256": common.sha256_bytes(output_array.tobytes()),
        "all_finite": bool(np.isfinite(output_array).all()),
        "output_abs_mean": float(np.abs(output_array).mean()),
        "output_abs_max": float(np.abs(output_array).max()),
    }
    return {"info": info, "model": model, "config": config, "state": state}


def compare_tensors(description_a, description_b, seed: int):
    state_a, state_b = description_a["state"], description_b["state"]
    keys_a, keys_b = list(state_a.keys()), list(state_b.keys())
    key_mismatches = {
        "only_in_a": [key for key in keys_a if key not in state_b],
        "only_in_b": [key for key in keys_b if key not in state_a],
        "ordered_key_lists_equal": keys_a == keys_b,
    }
    shape_mismatches, dtype_mismatches = [], []
    rows, per_tensor = [], []
    totals = {
        "float_tensors": 0, "float_numel": 0, "float_l1": 0.0, "float_l2_squared": 0.0,
        "float_left_l2_squared": 0.0, "float_right_l2_squared": 0.0,
        "binary_weight_tensors": 0, "binary_weight_count": 0, "binary_weights_flipped": 0,
        "identical_tensors": 0, "differing_tensors": 0, "exact_equal_tensors": 0,
        "int_tensors": 0, "int_mismatch_tensors": 0,
    }
    per_layer = {}
    for key in keys_a:
        if key not in state_b:
            continue
        tensor_a, tensor_b = state_a[key], state_b[key]
        kind = tensor_kind(key, tensor_a.dtype)
        layer = tensor_rtl_layer(key)
        numel = int(tensor_a.numel())
        row = {
            "tensor": key, "rtl_layer": layer, "kind": kind,
            "shape": "x".join(str(size) for size in tensor_a.shape),
            "numel": numel, "dtype_a": str(tensor_a.dtype), "dtype_b": str(tensor_b.dtype),
        }
        if tensor_a.shape != tensor_b.shape:
            shape_mismatches.append({"tensor": key, "a": list(tensor_a.shape), "b": list(tensor_b.shape)})
            row["exact_equal"] = False
            row["l1"] = ""
            rows.append(row)
            continue
        if tensor_a.dtype != tensor_b.dtype:
            dtype_mismatches.append({"tensor": key, "a": str(tensor_a.dtype), "b": str(tensor_b.dtype)})
        array_a = tensor_a.numpy().astype(np.float64)
        array_b = tensor_b.numpy().astype(np.float64)
        exact_equal = bool(np.array_equal(array_a, array_b))
        row["exact_equal"] = exact_equal
        if exact_equal:
            totals["exact_equal_tensors"] += 1
            totals["identical_tensors"] += 1
        else:
            totals["differing_tensors"] += 1
        delta = common.numeric_delta(array_a.reshape(-1), array_b.reshape(-1))
        row.update({
            "l1": f"{delta['l1']:.12g}", "l2": f"{delta['l2']:.12g}",
            "max_abs_diff": f"{delta['max_abs_diff']:.12g}",
            "relative_l2": f"{delta['relative_l2']:.12g}",
            "differing_count": delta["differing_count"],
        })
        entry = {"tensor": key, "rtl_layer": layer, "kind": kind, "numel": numel, **delta}
        if kind == "binary_weight":
            sign_a = array_a.reshape(-1) >= 0
            sign_b = array_b.reshape(-1) >= 0
            flips = int(np.count_nonzero(sign_a != sign_b))
            fraction = flips / numel if numel else 0.0
            alpha_a = np.abs(array_a.reshape(numel // 192, -1)).mean(axis=1)
            alpha_b = np.abs(array_b.reshape(numel // 192, -1)).mean(axis=1)
            alpha_delta = common.numeric_delta(alpha_a, alpha_b)
            row.update({
                "sign_flips": flips, "sign_flip_fraction": f"{fraction:.12g}",
                "alpha_l1": f"{alpha_delta['l1']:.12g}",
                "alpha_max_abs_diff": f"{alpha_delta['max_abs_diff']:.12g}",
                "latent_abs_max_a": f"{np.abs(array_a).max():.12g}",
            })
            entry.update({
                "sign_flips": flips, "sign_flip_fraction": fraction,
                "latent_abs_max_a": float(np.abs(array_a).max()),
                "latent_abs_max_b": float(np.abs(array_b).max()),
                "alpha_delta": alpha_delta,
            })
            totals["binary_weight_tensors"] += 1
            totals["binary_weight_count"] += numel
            totals["binary_weights_flipped"] += flips
            match = BINARY_WEIGHT_RE.match(key)
            block, conv = int(match.group(1)), int(match.group(2))
            layer_key = f"L={2 * block + (0 if conv == 1 else 1)}"
            aggregate = per_layer.setdefault(layer_key, {
                "layer": layer_key, "block": block, "conv": f"conv{conv}",
                "binary_weight_count": 0, "binary_weights_flipped": 0,
                "latent_l1": 0.0, "latent_l2_squared": 0.0, "alpha_l1": 0.0,
                "alpha_max_abs_diff": 0.0, "branches": 0,
            })
            aggregate["binary_weight_count"] += numel
            aggregate["binary_weights_flipped"] += flips
            aggregate["latent_l1"] += delta["l1"]
            aggregate["latent_l2_squared"] += delta["l2"] ** 2
            aggregate["alpha_l1"] += alpha_delta["l1"]
            aggregate["alpha_max_abs_diff"] = max(aggregate["alpha_max_abs_diff"], alpha_delta["max_abs_diff"])
            aggregate["branches"] += 1
        elif kind == "counter":
            totals["int_tensors"] += 1
            if not exact_equal:
                totals["int_mismatch_tensors"] += 1
        else:
            totals["float_tensors"] += 1
            totals["float_numel"] += numel
            totals["float_l1"] += delta["l1"]
            totals["float_l2_squared"] += delta["l2"] ** 2
            totals["float_left_l2_squared"] += delta["left_l2"] ** 2
            totals["float_right_l2_squared"] += delta["right_l2"] ** 2
        rows.append(row)
        per_tensor.append(entry)

    layers = []
    for layer_key in sorted(per_layer, key=lambda text: int(text.split("=")[1])):
        aggregate = per_layer[layer_key]
        count = aggregate["binary_weight_count"]
        aggregate["sign_flip_fraction"] = aggregate["binary_weights_flipped"] / count if count else 0.0
        aggregate["latent_l2"] = float(np.sqrt(aggregate.pop("latent_l2_squared")))
        layers.append(aggregate)

    float_total_l1 = totals.pop("float_l1")
    float_total_l2 = float(np.sqrt(totals.pop("float_l2_squared")))
    float_left_l2 = float(np.sqrt(totals.pop("float_left_l2_squared")))
    float_right_l2 = float(np.sqrt(totals.pop("float_right_l2_squared")))
    denominator = max(float_left_l2, float_right_l2, 1e-30)
    summary = {
        "state_tensor_keys_compared": len(rows),
        **totals,
        "binary_weight_flip_fraction": (totals["binary_weights_flipped"] / totals["binary_weight_count"]
                                        if totals["binary_weight_count"] else 0.0),
        "float_total_l1": float_total_l1,
        "float_total_l2": float_total_l2,
        "float_total_left_l2": float_left_l2,
        "float_total_right_l2": float_right_l2,
        "float_total_relative_l2": float_total_l2 / denominator,
    }
    return {"key_mismatches": key_mismatches, "shape_mismatches": shape_mismatches,
            "dtype_mismatches": dtype_mismatches, "summary": summary,
            "per_layer": layers, "per_tensor": per_tensor, "rows": rows}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint-a", required=True)
    parser.add_argument("--checkpoint-b", required=True)
    parser.add_argument("--label-a", default="")
    parser.add_argument("--label-b", default="")
    parser.add_argument("--out-dir", default=str(common.campaign_paths.ARCH_OUT),
                        help="default: <repo>/work/arch_independence")
    parser.add_argument("--repo-root", default="")
    parser.add_argument("--seed", type=int, default=20261123)
    common.campaign_paths.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    common.campaign_paths.refuse_recorded(parser, args.overwrite_recorded, args.out_dir)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = Path(args.repo_root).resolve() if args.repo_root else common.default_repo_root()
    checkpoint_a, checkpoint_b = Path(args.checkpoint_a).resolve(), Path(args.checkpoint_b).resolve()
    label_a = args.label_a or common.label_from_path(checkpoint_a)
    label_b = args.label_b or common.label_from_path(checkpoint_b)

    upstream = common.Upstream(repo)
    description_a = describe_checkpoint(checkpoint_a, upstream, args.seed)
    description_b = describe_checkpoint(checkpoint_b, upstream, args.seed)
    info_a, info_b = description_a["info"], description_b["info"]

    comparison = compare_tensors(description_a, description_b, args.seed)
    config_a, config_b = description_a["config"].to_dict(), description_b["config"].to_dict()
    # Checkpoints produced by different tools legitimately carry different
    # top-level *metadata* wrappers (a frozen portable checkpoint stores
    # run_config/release_provenance, a training snapshot stores epoch/validation
    # records). Only the architecture-bearing keys must be present in both, and
    # every extra key must be a known training-metadata key; anything else would
    # mean a genuinely different checkpoint structure.
    architecture_keys = ("sd", "model_config")
    training_metadata_keys = {"run_config", "release_provenance", "resume_format", "epoch",
                              "epoch_numbering", "validation", "baseline_validation",
                              "validation_comparison", "history", "optimizer", "scheduler",
                              "rng", "best_linear_nmse", "best_checkpoint", "started_at",
                              "elapsed_seconds", "baseline_seconds", "sd_sha256"}
    extra_a = sorted(set(info_a["checkpoint_top_level_keys"]) - set(architecture_keys))
    extra_b = sorted(set(info_b["checkpoint_top_level_keys"]) - set(architecture_keys))
    top_level_compatible = (all(key in info_a["checkpoint_top_level_keys"] for key in architecture_keys)
                            and all(key in info_b["checkpoint_top_level_keys"] for key in architecture_keys)
                            and set(extra_a) <= training_metadata_keys
                            and set(extra_b) <= training_metadata_keys)
    structural = {
        "checkpoint_architecture_keys_present_in_both": top_level_compatible,
        "checkpoint_extra_top_level_keys": {label_a: extra_a, label_b: extra_b},
        "checkpoint_extra_keys_are_training_metadata_only": top_level_compatible,
        "raw_checkpoint_model_config_equal": info_a["checkpoint_model_config"] == info_b["checkpoint_model_config"],
        "validated_model_config_equal": config_a == config_b,
        "state_dict_key_count_equal": info_a["state_tensor_count"] == info_b["state_tensor_count"],
        "state_dict_ordered_keys_equal": comparison["key_mismatches"]["ordered_key_lists_equal"],
        "state_dict_shapes_equal": not comparison["shape_mismatches"],
        "state_dict_dtypes_equal": not comparison["dtype_mismatches"],
        "parameter_count_equal": info_a["parameter_count"] == info_b["parameter_count"],
        "module_tree_equal": info_a["module_tree_sha256"] == info_b["module_tree_sha256"],
        "forward_output_shape_equal": info_a["forward"]["output_shape"] == info_b["forward"]["output_shape"],
        "forward_builds_and_runs_for_both": bool(info_a["forward"]["all_finite"] and info_b["forward"]["all_finite"]),
        "export_built_for_both": True,  # proven by export_compare.py; placeholder replaced below
        "tensor_count": info_a["state_tensor_count"],
        "parameter_count": info_a["parameter_count"],
        "model_config": config_a,
    }
    export_compare_path = out_dir / "export_compare.json"
    if export_compare_path.is_file():
        try:
            export_json = json.loads(export_compare_path.read_text(encoding="utf-8"))
            structural["export_built_for_both"] = bool(export_json.get("verdict", {}).get("both_exports_pass", False))
        except (ValueError, OSError):
            structural["export_built_for_both"] = False
    else:
        structural["export_built_for_both"] = None
    structural_checks = {key: value for key, value in structural.items()
                         if isinstance(value, bool)}
    structural["all_structural_checks_pass"] = all(structural_checks.values())

    weight_difference = {
        "summary": comparison["summary"],
        "key_mismatches": comparison["key_mismatches"],
        "shape_mismatches": comparison["shape_mismatches"],
        "dtype_mismatches": comparison["dtype_mismatches"],
        "sign_disagreement_per_layer": comparison["per_layer"],
        "per_tensor": comparison["per_tensor"],
    }
    document = {
        "schema_version": common.SCHEMA_VERSION,
        "analysis": "architecture_independence_checkpoint_compare",
        "generated_utc": common.utc_now(),
        "out_dir": common.posix(out_dir),
        "environment": common.environment(),
        "upstream": upstream.code_bindings(),
        "inputs": {label_a: info_a, label_b: info_b},
        "structural_equality": structural,
        "forward_graph": {label_a: info_a["forward"], label_b: info_b["forward"]},
        "weight_difference": weight_difference,
        "scope": (
            "Checkpoint-level evidence only: identical configuration, state-dict schema, module tree and "
            "executable forward graph, with quantified numeric weight differences. Actual C++ header and "
            "six-MEM RTL parameter exports are compared by export_compare.py; no synthesis, timing or "
            "real-accuracy claim is made here."
        ),
    }
    json_path = common.write_json(out_dir / "checkpoint_compare.json", document)

    fieldnames = [
        "tensor", "rtl_layer", "kind", "shape", "numel", "dtype_a", "dtype_b",
        "exact_equal", "l1", "l2", "max_abs_diff", "relative_l2", "differing_count",
        "sign_flips", "sign_flip_fraction", "alpha_l1", "alpha_max_abs_diff", "latent_abs_max_a",
    ]
    csv_path = common.write_csv(out_dir / "checkpoint_compare.csv", fieldnames, comparison["rows"])

    summary = comparison["summary"]
    print(f"checkpoint_compare: {label_a} vs {label_b}")
    print(f"  structural checks pass: {structural['all_structural_checks_pass']}")
    print(f"  tensors={summary['state_tensor_keys_compared']} parameters={info_a['parameter_count']} "
          f"module-tree-equal={structural['module_tree_equal']}")
    print(f"  binary weights flipped: {summary['binary_weights_flipped']}/{summary['binary_weight_count']} "
          f"({100.0 * summary['binary_weight_flip_fraction']:.3f} %)")
    print(f"  float tensor total L2 delta: {summary['float_total_l2']:.6g} "
          f"(relative {summary['float_total_relative_l2']:.6g})")
    print(f"  wrote {common.posix(json_path)}")
    print(f"  wrote {common.posix(csv_path)}")
    if not structural["all_structural_checks_pass"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
