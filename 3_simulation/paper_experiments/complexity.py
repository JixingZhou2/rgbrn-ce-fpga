"""Auditable algorithm/storage accounting, separate from CPU measurements.

Binary products, packed word operations and real MACs are different quantities;
none is an FPGA cycle, energy, area, or throughput prediction.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import re
import time

import numpy as np

from .cpp_reference import WEIGHTS, sha256_file

REPO = Path(__file__).resolve().parents[2]


def display_path(path):
    """Repository-relative POSIX path for reports (a path outside the repository is reduced to its file name)."""
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO).as_posix()
    except ValueError:
        return path.name


def current_bnn_complexity(weights=WEIGHTS, artifact_paths=()):
    """Count the exported parameter arrays of a floating C++ header without importing training.

    The header must follow the s16mr export schema (CE_NFFT/CE_CH/CE_NBLOCK/CE_KIO macros and the CE_STEM_W,
    CE_HEAD_W, CE_C1_W, CE_C2_W arrays); `cpp/receiver_checkpoint_weights.h` of this repository is such a header."""
    weights = Path(weights).resolve()
    source = weights.read_text(encoding="utf-8")
    arrays = {}
    for kind, name, dimensions in re.findall(
            r"static\s+const\s+(double|uint64_t|int)\s+(CE_\w+)\s*((?:\[\d+\])+)", source):
        shape = [int(size) for size in re.findall(r"\[(\d+)\]", dimensions)]
        arrays[name] = {"declared_type": kind, "shape": shape, "elements": int(np.prod(shape))}
    macros = {key: int(value) for key, value in re.findall(r"^#define\s+(CE_\w+)\s+(\d+)\s*$", source, re.M)}
    required = {"CE_NFFT", "CE_CH", "CE_NBLOCK", "CE_KIO"}
    if not required.issubset(macros) or not {"CE_STEM_W", "CE_HEAD_W", "CE_C1_W", "CE_C2_W"}.issubset(arrays):
        raise ValueError("The supplied header is not the supported s16mr export schema")
    words = sum(a["elements"] for a in arrays.values() if a["declared_type"] == "uint64_t")
    binary_weights = 64 * words
    doubles = {name: a["elements"] for name, a in arrays.items() if a["declared_type"] == "double"}
    bn_buffers = sum(count for name, count in doubles.items() if "RUNNING_" in name)
    derived_scales = sum(count for name, count in doubles.items() if name.endswith("_ALPHA"))
    gates = 2  # CE_MU and CE_S_RAW exported as scalar macros.
    nonbinary_trainable = sum(doubles.values()) - bn_buffers - derived_scales + gates
    trainable = binary_weights + nonbinary_trainable
    nfft = macros["CE_NFFT"]
    real_weights = arrays["CE_STEM_W"]["elements"] + arrays["CE_HEAD_W"]["elements"]
    n_bn = 2 * macros["CE_NBLOCK"] + 1
    binary_bytes = binary_weights // 8
    nonbinary_bytes = 4 * nonbinary_trainable
    buffer_bytes = 4 * bn_buffers
    scale_bytes = 4 * derived_scales
    # Inference needs derived per-channel alpha scales as well as the signs.
    packed_fp32 = binary_bytes + nonbinary_bytes + buffer_bytes + scale_bytes
    report = {
        "model": "s16mr_pc export schema, unfused numerical representation",
        "header": display_path(weights), "header_sha256": sha256_file(weights),
        "parameters": {"trainable": trainable, "binary_latent_trainable": binary_weights,
                       "nonbinary_trainable": nonbinary_trainable,
                       "derived_binary_alpha_scales": derived_scales,
                       "bn_running_mean_variance_elements": bn_buffers,
                       "bn_training_counters": n_bn},
        "storage_bytes": {
            "packed_binary_signs_only": binary_bytes,
            "nonbinary_trainable_fp32": nonbinary_bytes,
            "bn_running_mean_variance_fp32": buffer_bytes,
            "derived_binary_alpha_fp32": scale_bytes,
            "complete_unfused_packed_inference_fp32": packed_fp32,
            "training_counters_int64_optional": n_bn * 8,
            "complete_packed_with_training_counters": packed_fp32 + n_bn * 8,
            "fp32_latent_training_state_excluding_optimizer": trainable * 4 + buffer_bytes + n_bn * 8,
            "exported_header_file": weights.stat().st_size,
        },
        "operations_per_64_tone_estimate": {
            "logical_binary_products": binary_weights * nfft,
            "packed_64bit_word_dot_products": words * nfft,
            "stem_head_real_MACs": real_weights * nfft,
        },
        "operation_count_scope": "Convolution dot products only. Excludes alpha scaling, normalization, BN, residual adds, activations, gate, exp/log/sqrt, masking, packing and memory traffic.",
        "storage_scope": "Theoretical parameter representation, not executable size or peak runtime RAM. Keeps unfused BN parameters and running statistics; includes inference alpha scales. Does not include optimizer state.",
        "claims_scope": "No hardware power, cycles, area, latency or throughput inference.",
        "artifacts": [{"path": display_path(path), "bytes": Path(path).stat().st_size,
                       "sha256": sha256_file(path)} for path in artifact_paths],
        "parameter_arrays": arrays,
    }
    return report


def inspect_model_parameters(model, binary_parameter_names=()):
    """Count an instantiated model; callers explicitly identify binary weights."""
    binary_names = set(binary_parameter_names)
    names = {name for name, _ in model.named_parameters()}
    missing = binary_names - names
    if missing:
        raise ValueError(f"Unknown binary parameter names: {sorted(missing)}")
    parameters = [{"name": name, "elements": int(value.numel()), "dtype": str(value.dtype),
                   "requires_grad": bool(value.requires_grad), "binary_inference": name in binary_names}
                  for name, value in model.named_parameters()]
    buffers = [{"name": name, "elements": int(value.numel()), "dtype": str(value.dtype),
                "bytes": int(value.numel() * value.element_size())}
               for name, value in model.named_buffers()]
    return {"trainable": sum(p["elements"] for p in parameters if p["requires_grad"]),
            "binary": sum(p["elements"] for p in parameters if p["binary_inference"]),
            "parameters": parameters, "buffers": buffers}


def software_latency(function, *args, warmup=5, repeats=30, synchronize=None, **kwargs):
    """Measure a synchronous software call; use synchronize for accelerator calls.

    The caller controls batch size, thread count and input allocation. The timing
    includes everything in function; it is not a per-estimate metric unless the
    call is explicitly batch one. This helper does not change global settings.
    """
    if warmup < 0 or repeats < 1:
        raise ValueError("warmup must be nonnegative and repeats must be positive")
    for _ in range(warmup):
        function(*args, **kwargs)
        if synchronize is not None:
            synchronize()
    durations = []
    for _ in range(repeats):
        if synchronize is not None:
            synchronize()
        start = time.perf_counter_ns()
        function(*args, **kwargs)
        if synchronize is not None:
            synchronize()
        durations.append((time.perf_counter_ns() - start) / 1e6)
    return {"warmup_calls": warmup, "measured_calls": repeats, "milliseconds": durations,
            "median_ms_per_call": float(np.median(durations)),
            "p95_ms_per_call": float(np.quantile(durations, 0.95)),
            "platform": platform.platform(), "processor": platform.processor(),
            "scope": "Software wall time per call; batch and threads are caller-controlled; not hardware latency"}


def model_complexity(model):
    """Architecture-aware accounting for the experiment models, without inference.

    Packed representations are hypothetical inference parameter formats. The
    actual PyTorch binary and QAT models still store floating latent weights and
    execute floating tensor kernels. Unfused BN and derived scales are included.
    """
    import math
    import torch
    from .models import ConvBranch, QATConv1d, SymmetricFakeQuant

    state_keys = set(model.state_dict())
    parameters = dict(model.named_parameters())
    buffers = dict(model.named_buffers())
    binary_names, int8_names = set(), set()
    derived_alpha_count = 0
    operations = {"logical_binary_products": 0, "packed_64bit_word_dot_products": 0,
                  "logical_W8A8_MACs": 0, "real_convolution_MACs": 0, "real_dense_MACs": 0,
                  "eager_float_convolution_MACs_including_discarded_padding_outputs": 0}
    layers = []
    modules = dict(model.named_modules())
    for name, module in modules.items():
        if isinstance(module, ConvBranch):
            weight = module.weight
            cout, cin, kernel = weight.shape
            logical = int(weight.numel() * 64)
            group = modules[name.rsplit(".branches.", 1)[0]]
            largest = max(branch.pad for branch in group.branches)
            executed_length = 64 + 2 * (largest - module.pad) if group.padding_mode == "circular" else 64
            executed = int(weight.numel() * executed_length)
            if module.kind == "binary":
                kind = "binary"
                binary_names.add(name + ".weight")
                derived_alpha_count += int(cout)
                operations["logical_binary_products"] += logical
                operations["packed_64bit_word_dot_products"] += int(cout * kernel * math.ceil(cin / 64) * 64)
            elif module.kind == "int8":
                kind = "W8A8_fake_quant"
                int8_names.add(name + ".weight")
                operations["logical_W8A8_MACs"] += logical
            else:
                kind = "real_convolution"
                operations["real_convolution_MACs"] += logical
            operations["eager_float_convolution_MACs_including_discarded_padding_outputs"] += executed
            layers.append({"name": name, "kind": kind, "weight_shape": list(weight.shape),
                           "logical_products": logical, "eager_float_products": executed,
                           "kept_output_length": 64, "computed_output_length": executed_length})
        elif isinstance(module, torch.nn.Conv1d):
            logical = int(module.weight.numel() * 64)
            if isinstance(module, QATConv1d):
                kind = "W8A8_fake_quant"
                int8_names.add(name + ".weight")
                operations["logical_W8A8_MACs"] += logical
            else:
                kind = "real_convolution"
                operations["real_convolution_MACs"] += logical
            operations["eager_float_convolution_MACs_including_discarded_padding_outputs"] += logical
            layers.append({"name": name, "kind": kind, "weight_shape": list(module.weight.shape),
                           "logical_products": logical, "eager_float_products": logical,
                           "kept_output_length": 64, "computed_output_length": 64})
        elif isinstance(module, torch.nn.Linear):
            logical = int(module.weight.numel())
            operations["real_dense_MACs"] += logical
            layers.append({"name": name, "kind": "real_dense", "weight_shape": list(module.weight.shape),
                           "logical_products": logical, "eager_float_products": logical})
    binary_count = sum(parameters[name].numel() for name in binary_names)
    int8_count = sum(parameters[name].numel() for name in int8_names)
    all_count = sum(value.numel() for value in parameters.values())
    other_count = all_count - binary_count - int8_count
    bn_range_names = [name for name in buffers if name.endswith((".running_mean", ".running_var"))]
    bn_counter_names = [name for name in buffers if name.endswith(".num_batches_tracked")]
    observer_names = [name for name in buffers if name.endswith(".observed_max")]
    bn_range_elements = sum(buffers[name].numel() for name in bn_range_names)
    quantization_scales = sum(buffers[name].numel() for name in observer_names)
    represented = set(bn_range_names + bn_counter_names + observer_names)
    persistent_other = {name: value for name, value in buffers.items()
                        if name in state_keys and name not in represented and
                        not name.endswith((".initialized", ".observe_enabled"))}
    persistent_other_bytes = sum(value.numel() * value.element_size() for value in persistent_other.values())
    # Pack each weight tensor separately: padding a partial byte is part of storage.
    binary_bytes = sum(math.ceil(parameters[name].numel() / 8) for name in binary_names)
    pieces = {"binary_weight_signs": int(binary_bytes), "W8_weight_values": int(int8_count),
              "other_parameters_fp32": int(other_count * 4), "bn_running_statistics_fp32": int(bn_range_elements * 4),
              "derived_binary_alpha_fp32": int(derived_alpha_count * 4),
              "quantizer_ranges_or_equivalent_scales_fp32": int(quantization_scales * 4),
              "other_persistent_inference_buffers": int(persistent_other_bytes)}
    raw_parameter_bytes = sum(value.numel() * value.element_size() for value in parameters.values())
    persistent_buffer_bytes = sum(value.numel() * value.element_size() for name, value in buffers.items() if name in state_keys)
    nonpersistent_buffer_bytes = sum(value.numel() * value.element_size() for name, value in buffers.items() if name not in state_keys)
    quantizers = [module for module in modules.values() if isinstance(module, SymmetricFakeQuant)]
    report = {
        "model_config": model.config.to_dict(),
        "parameters": {"total": int(all_count),
                       "trainable": int(sum(value.numel() for value in parameters.values() if value.requires_grad)),
                       "binary_weight_elements": int(binary_count), "W8_weight_elements": int(int8_count),
                       "other_parameter_elements": int(other_count), "derived_alpha_elements": int(derived_alpha_count)},
        "buffers": {"total_elements": int(sum(value.numel() for value in buffers.values())),
                    "bn_running_statistics_elements": int(bn_range_elements),
                    "bn_training_counter_elements": int(sum(buffers[name].numel() for name in bn_counter_names)),
                    "quantizer_range_elements": int(quantization_scales),
                    "persistent_bytes": int(persistent_buffer_bytes),
                    "nonpersistent_bytes": int(nonpersistent_buffer_bytes)},
        "storage_bytes": {"theoretical_unfused_inference_components": pieces,
                          "theoretical_unfused_packed_inference": int(sum(pieces.values())),
                          "actual_parameter_tensors": int(raw_parameter_bytes),
                          "actual_persistent_state_tensors": int(raw_parameter_bytes + persistent_buffer_bytes),
                          "actual_nonpersistent_buffers": int(nonpersistent_buffer_bytes)},
        "operations_per_estimate": operations, "layers": layers,
        "quantization": {"is_fake_quantization": bool(quantizers), "quantizers": len(quantizers),
                         "all_observers_initialized": all(bool(q.initialized) for q in quantizers) if quantizers else None,
                         "native_integer_kernel": False},
        "operation_scope": "Dot products only; excludes binarization/packing, fake quantization, alpha scales, BN, bias, residuals, nonlinearities, gate, normalization and memory traffic. Logical kept outputs and actual eager floating convolution work are separate; shared circular padding computes some outputs that are discarded.",
        "storage_scope": "Theoretical packed inference representation, with FP32 nonpacked parameters, BN statistics and needed scales. Excludes BN training counters and observer control flags. Actual state tensor bytes and checkpoint file bytes are separate; the QAT checkpoint is not a native INT8 model.",
        "peak_memory": {"measured": False, "bytes": None,
                        "reason": "No allocator/RSS isolation is implemented; tensor storage is not peak runtime memory."},
        "hardware_metrics": {"measured": False, "reason": "Behavioral software experiments only."},
    }
    return report


def checkpoint_complexity(checkpoint, *, measure_latency=False, dataset=None, repeats=30, warmup=5, threads=1):
    """Load any new experiment checkpoint and optionally time batch-one CPU calls."""
    import torch
    from .models import load_checkpoint
    from .data import normalize_observations

    checkpoint = Path(checkpoint).resolve()
    model, _, _ = load_checkpoint(checkpoint, device="cpu")
    report = model_complexity(model)
    report["checkpoint"] = {"path": display_path(checkpoint), "bytes": checkpoint.stat().st_size,
                            "sha256": sha256_file(checkpoint)}
    report["software"] = {"torch_version": torch.__version__, "numpy_version": np.__version__,
                          "model_source_sha256": sha256_file(Path(__file__).with_name("models.py")),
                          "complexity_source_sha256": sha256_file(Path(__file__))}
    report["latency"] = {"measured": False, "reason": "CPU timing not requested."}
    if not measure_latency:
        return report
    if threads < 1:
        raise ValueError("threads must be positive")
    if report["quantization"]["is_fake_quantization"] and not report["quantization"]["all_observers_initialized"]:
        raise ValueError("Cannot time uncalibrated QAT checkpoint; calibrate using training/calibration data first")
    if dataset is None:
        rng = np.random.default_rng(20261002)
        x = rng.normal(size=(1, 4, 64)).astype(np.float32)
        x[:, :, ~np.asarray([i in range(1, 27) or i in range(38, 64) for i in range(64)])] = 0
        snr = np.array([10], dtype=np.float32)
        input_label = "deterministic synthetic normalized batch-one input; no accuracy interpretation"
    else:
        # Allocate once outside timing. Only the first sample is used for batch one.
        from .data import subset
        one = subset(dataset, np.array([0]))
        x, _, _ = normalize_observations(one)
        snr = np.asarray(one["snr_db"], dtype=np.float32)
        input_label = "first supplied dataset sample; preprocessing excluded"
    xt = torch.from_numpy(x[:1]).to("cpu")
    st = torch.from_numpy(snr[:1]).to("cpu")
    previous_threads = torch.get_num_threads()
    try:
        torch.set_num_threads(threads)
        with torch.inference_mode():
            timings = software_latency(lambda: model(xt, st), repeats=repeats, warmup=warmup)
    finally:
        torch.set_num_threads(previous_threads)
    report["latency"] = {"measured": True, **timings, "device": "cpu", "batch_size": 1,
                         "threads": threads, "input": input_label,
                         "kernel": "PyTorch floating kernels with fake quantization" if report["quantization"]["is_fake_quantization"]
                         else "PyTorch floating kernels (binary weights are simulated in floating tensors)" if report["parameters"]["binary_weight_elements"]
                         else "PyTorch floating kernels",
                         "scope": "CPU model forward wall time; includes model binarization/fakequant/gating, excludes file loading, preprocessing and input allocation. Not native INT8 or packed-binary kernel performance; not FPGA latency."}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="New output JSON file; existing files are never replaced")
    parser.add_argument("--weights", default=str(WEIGHTS))
    parser.add_argument("--artifact", action="append", default=[])
    parser.add_argument("--checkpoint", help="New experiment checkpoint; omit for the retained C++ header report")
    parser.add_argument("--latency", action="store_true", help="Measure batch-one CPU forward time for --checkpoint")
    parser.add_argument("--data", help="Optional dataset supplying the first CPU timing input")
    parser.add_argument("--repeats", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args(argv)
    if args.checkpoint:
        from .data import load_dataset
        report = checkpoint_complexity(args.checkpoint, measure_latency=args.latency,
                                       dataset=load_dataset(args.data) if args.data else None,
                                       repeats=args.repeats, warmup=args.warmup, threads=args.threads)
    else:
        if args.latency or args.data:
            parser.error("--latency/--data require --checkpoint")
        report = current_bnn_complexity(args.weights, args.artifact)
    text = json.dumps(report, indent=2)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
