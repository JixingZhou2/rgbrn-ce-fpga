"""E07: same-input Python/C++ floating-reference and int16-interface checks.

All models see the identical, explicitly quantized observations. A float
aggregate PASS is not a statement of elementwise equivalence: sign-sensitive
outliers are listed without assigning a cause that was not measured.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import tempfile

import numpy as np

from .cpp_reference import ROOT, MASK52, find_compiler, run_reference, sha256_file

DEFAULT_CHECKPOINT = ROOT / "checkpoints" / "paper_model" / "model.pt"


def error_summary(actual, reference, href, mask=MASK52, pointwise_threshold=1e-3):
    """Report absolute/componentwise errors and explicitly defined relative errors."""
    actual, reference, href = map(np.asarray, (actual, reference, href))
    if actual.shape != reference.shape or actual.shape != href.shape:
        raise ValueError("Prediction/reference/target shapes must agree")
    if not (np.isfinite(actual).all() and np.isfinite(reference).all()):
        raise ValueError("Non-finite reference output")
    difference = actual[:, mask] - reference[:, mask]
    component = np.maximum(np.abs(difference.real), np.abs(difference.imag))
    target_rms = np.sqrt(np.mean(np.abs(href[:, mask]) ** 2, axis=1))
    reference_rms = np.sqrt(np.mean(np.abs(reference[:, mask]) ** 2, axis=1))
    denominator = np.where(target_rms > 1e-12, target_rms, np.maximum(reference_rms, 1e-12))
    per_sample = np.max(component, axis=1) / denominator
    element_relative = np.abs(difference) / np.maximum(np.abs(reference[:, mask]), 1e-12)
    outliers = np.flatnonzero(per_sample > pointwise_threshold)
    return {
        "max_abs_complex_error": float(np.max(np.abs(difference))),
        "max_abs_component_error": float(np.max(component)),
        "max_element_relative_complex_error": float(np.max(element_relative)),
        "element_relative_denominator_floor": 1e-12,
        "max_normalized_component_error": float(np.max(per_sample)),
        "median_normalized_component_error": float(np.median(per_sample)),
        "p99_normalized_component_error": float(np.quantile(per_sample, 0.99)),
        "pointwise_threshold": float(pointwise_threshold),
        "outlier_count": int(len(outliers)), "outlier_fraction": float(len(outliers) / len(actual)),
        "outlier_indices": outliers.tolist(), "per_sample_normalized_error": per_sample.tolist(),
        "normalization": "max active-tone I/Q absolute error / target active-tone complex RMS; for zero-energy targets use reference-output RMS floored at 1e-12",
        "outlier_cause": "Unclassified. No activation-margin instrumentation was used.",
    }


def nmse_by_snr(predictions, dataset):
    """Mean per-sample linear NMSE, then dB; zero-energy targets are excluded."""
    target = np.asarray(dataset["href"], dtype=np.complex128)
    mask = np.asarray(dataset.get("mask", MASK52), dtype=bool)
    power = np.sum(np.abs(target[:, mask]) ** 2, axis=1)
    valid = power > 1e-20
    snrs = np.asarray(dataset["snr_db"])
    errors = {name: np.sum(np.abs(np.asarray(pred)[:, mask] - target[:, mask]) ** 2, axis=1)
              for name, pred in predictions.items()}
    rows = []
    for snr in np.unique(snrs):
        selected = (snrs == snr) & valid
        row = {"snr_db": float(snr), "n": int(selected.sum()),
               "excluded_zero_target": int(((snrs == snr) & ~valid).sum())}
        for name, error in errors.items():
            row[name + "_nmse_db"] = (float(10 * np.log10(max(float(np.mean(error[selected] / power[selected])), 1e-300)))
                                     if selected.any() else None)
        if selected.any():
            for label, left, right in (
                ("double_minus_torch64_db", "cpp_double", "torch_double"),
                ("float_minus_torch32_db", "cpp_float", "torch_float"),
                ("float_minus_torch64_db", "cpp_float", "torch_double"),
                ("int16_double_extra_loss_db", "cpp_int16_double", "cpp_double"),
                ("int16_float_extra_loss_db", "cpp_int16_float", "cpp_float"),
            ):
                row[label] = row[left + "_nmse_db"] - row[right + "_nmse_db"]
        rows.append(row)
    return rows


def compare_references(dataset, out_dir, checkpoint=DEFAULT_CHECKPOINT, scale=256.0, compiler=None,
                       double_normalized_tolerance=1e-9, float_nmse_tolerance_db=0.005,
                       pointwise_threshold=1e-3, require_float_pointwise=False,
                       batch_size=128, threads=1, weights=None, trace_activations=False):
    """Compile/run both precisions and return a report with an explicit pass flag.

    Default PASS requires double pointwise agreement, <=0.005 dB FP32 per-SNR
    NMSE deltas against both Python references, exact independent round/clip I/O,
    and finite outputs. FP32 pointwise outliers are diagnostic unless the caller
    sets require_float_pointwise=True. I/O NMSE loss is measured, not bounded by
    an invented universal quality tolerance.
    """
    if min(double_normalized_tolerance, float_nmse_tolerance_db, pointwise_threshold) <= 0:
        raise ValueError("All numerical tolerances must be positive")
    if threads < 1 or batch_size < 1:
        raise ValueError("threads and batch_size must be positive")
    compiler = find_compiler(compiler)     # before anything is written: without one, the same --out can be used again
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="reference_check_", dir=out))
    # Always bind the compiled parameters to the selected checkpoint. An omitted
    # --weights means a fresh export, never a silent fallback to retained weights.
    from .export_cpp import export_checkpoint, verify_export
    if weights is None:
        weights = directory / "checkpoint_weights.h"
        export_checkpoint(checkpoint, weights)
    weight_binding = verify_export(weights, checkpoint)
    double = run_reference(dataset, directory, precision="double", scale=scale, compiler=compiler, weights=weights)
    single = run_reference(dataset, directory, precision="float", scale=scale, compiler=compiler, weights=weights)
    quantized = double["quantized_dataset"]
    if not (np.array_equal(quantized["h1"], single["quantized_dataset"]["h1"]) and
            np.array_equal(quantized["h2"], single["quantized_dataset"]["h2"])):
        raise AssertionError("The two compiled references received different quantized inputs")
    import torch
    from .models import load_checkpoint, predict_precision
    original_threads = torch.get_num_threads()
    try:
        torch.set_num_threads(threads)
        model, configuration, _ = load_checkpoint(checkpoint, device="cpu")
        # The legacy kernel normalizes in y units and floors RMS at 1e-6 there.
        torch64 = predict_precision(model, quantized, precision="double", batch_size=batch_size,
                                    device="cpu", rms_floor=1e-6 / scale)
        torch32 = predict_precision(model, quantized, precision="float", batch_size=batch_size,
                                    device="cpu", rms_floor=1e-6 / scale)
        activation_report = None
        if trace_activations:
            from .threshold_diagnostics import compare_activation_precisions
            activation_report = compare_activation_precisions(model, quantized, batch_size=batch_size, rms_floor=1e-6 / scale)
    finally:
        torch.set_num_threads(original_threads)
    predictions = {"cpp_double": double["predictions"]["real"], "cpp_float": single["predictions"]["real"],
                   "torch_double": torch64, "torch_float": torch32,
                   "cpp_int16_double": double["predictions"]["int16_io"],
                   "cpp_int16_float": single["predictions"]["int16_io"]}
    comparisons = {
        "cpp_double_vs_torch_double": error_summary(predictions["cpp_double"], torch64, dataset["href"],
                                                     pointwise_threshold=double_normalized_tolerance),
        "cpp_float_vs_torch_float": error_summary(predictions["cpp_float"], torch32, dataset["href"],
                                                   pointwise_threshold=pointwise_threshold),
        "cpp_float_vs_torch_double": error_summary(predictions["cpp_float"], torch64, dataset["href"],
                                                    pointwise_threshold=pointwise_threshold),
    }
    grouped = nmse_by_snr(predictions, dataset)
    float_deltas = [abs(row[key]) for row in grouped if row["n"]
                    for key in ("float_minus_torch32_db", "float_minus_torch64_db")]
    io_checks = {}
    for name, result in (("double", double), ("float", single)):
        real = result["predictions"]["real"] * scale
        expected = (np.clip(np.rint(real.real), -32768, 32767)
                    + 1j * np.clip(np.rint(real.imag), -32768, 32767)) / scale
        io_checks[name] = bool(np.array_equal(expected, result["predictions"]["int16_io"]))
    checks = {
        "double_pointwise": comparisons["cpp_double_vs_torch_double"]["outlier_count"] == 0,
        "float_aggregate_nmse": bool(float_deltas) and max(float_deltas) <= float_nmse_tolerance_db,
        "int16_io_round_clip_double": io_checks["double"],
        "int16_io_round_clip_float": io_checks["float"],
        "all_predictions_finite": all(np.isfinite(value).all() for value in predictions.values()),
    }
    if require_float_pointwise:
        checks["float_pointwise"] = (comparisons["cpp_float_vs_torch_float"]["outlier_count"] == 0 and
                                     comparisons["cpp_float_vs_torch_double"]["outlier_count"] == 0)
    report = {
        "experiment": "E07 same-input floating C++ numerical reference", "passed": all(checks.values()),
        "checks": checks, "output_dir": str(directory), "samples": len(dataset["h1"]),
        "checkpoint": str(Path(checkpoint).resolve()), "checkpoint_sha256": sha256_file(checkpoint),
        "weights": str(Path(weights).resolve()), "weight_binding": weight_binding,
        "python_source_hashes": {str(path): sha256_file(path) for path in
                                 (Path(__file__).resolve(), Path(__file__).with_name("cpp_reference.py"),
                                  Path(__file__).with_name("models.py"), Path(__file__).with_name("data.py"),
                                  Path(__file__).with_name("export_cpp.py"))},
        "python_model_configuration": configuration.to_dict(), "torch_version": torch.__version__,
        "torch_threads": threads, "torch_device": "cpu", "batch_size": batch_size,
        "tolerances": {"double_normalized_component": double_normalized_tolerance,
                       "float_per_snr_nmse_delta_db": float_nmse_tolerance_db,
                       "float_pointwise_diagnostic_threshold": pointwise_threshold,
                       "require_float_pointwise": require_float_pointwise},
        "comparisons": comparisons, "nmse_by_snr": grouped,
        "cpp_double": double["diagnostics"], "cpp_float": single["diagnostics"],
        "reference_plane": dataset.get("metadata", {}).get("reference_plane"),
        "dataset_metadata": dataset.get("metadata", {}),
        "python_activation_trace": None if activation_report is None else dict(
            file="python_activation_trace.json", activation_count=activation_report["activation_count"],
            flip_count=activation_report["flip_count"], flip_rate=activation_report["flip_rate"],
            scope=activation_report["scope"], source_sha256=sha256_file(Path(__file__).with_name("threshold_diagnostics.py"))),
        "scope": "Two floating arithmetic precisions plus int16 interfaces, not a fixed-point neural network. A default float aggregate PASS allows reported pointwise outliers and does not establish their cause.",
    }
    with (directory / "nmse_by_snr.csv").open("x", newline="", encoding="utf-8") as stream:
        fields = list(dict.fromkeys(key for row in grouped for key in row))
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader(); writer.writerows(grouped)
    with (directory / "per_sample_errors.csv").open("x", newline="", encoding="utf-8") as stream:
        names = list(comparisons)
        writer = csv.writer(stream)
        writer.writerow(["row", "sample_id", "snr_db", *names])
        sample_ids = dataset.get("sample_id", np.arange(len(dataset["h1"])))
        for index in range(len(dataset["h1"])):
            writer.writerow([index, sample_ids[index], dataset["snr_db"][index],
                             *[comparisons[name]["per_sample_normalized_error"][index] for name in names]])
    np.savez_compressed(directory / "all_predictions.npz", **predictions)
    if activation_report is not None:
        (directory / "python_activation_trace.json").write_text(json.dumps(activation_report, indent=2, allow_nan=False), encoding="utf-8")
    (directory / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--checkpoint", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument("--compiler")
    parser.add_argument("--weights", help="header with adjacent export manifest; omitted: export selected checkpoint automatically")
    parser.add_argument("--scale", type=float, default=256.0)
    parser.add_argument("--double-normalized-tolerance", type=float, default=1e-9)
    parser.add_argument("--float-nmse-tolerance-db", type=float, default=0.005)
    parser.add_argument("--pointwise-threshold", type=float, default=1e-3)
    parser.add_argument("--require-float-pointwise", action="store_true")
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--trace-activations", action="store_true", help="Also measure Python FP64/FP32 RSign flips on identical quantized inputs; not C++ internal traces")
    args = parser.parse_args(argv)
    from .data import load_dataset
    report = compare_references(load_dataset(args.data), args.out, args.checkpoint, args.scale, args.compiler,
                                args.double_normalized_tolerance, args.float_nmse_tolerance_db,
                                args.pointwise_threshold, args.require_float_pointwise,
                                args.batch_size, args.threads, weights=args.weights, trace_activations=args.trace_activations)
    print(json.dumps({"passed": report["passed"], "checks": report["checks"],
                      "output_dir": report["output_dir"]}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
