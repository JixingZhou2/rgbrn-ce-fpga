"""Actual PyTorch FP64/FP32 RSign traces on identical supplied observations.

Inputs are never quantized here. A caller may supply a previously quantized
dataset. This measures PyTorch activation decisions, NOT C++ internal traces.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
from pathlib import Path
import platform

import numpy as np


MARGIN_THRESHOLDS = (0.0, 1e-8, 1e-6, 1e-4)
MARGIN_BIN_EDGES = (0.0, 1e-12, 1e-10, 1e-8, 1e-6, 1e-4, 1e-2, .1, 1., 10., 100.)


def _margin_accumulator():
    return dict(count=0, min_abs=None, max_abs=None, sum_abs=0.,
        near_zero_counts={format(t, ".8g"): 0 for t in MARGIN_THRESHOLDS},
        histogram_counts=[0] * len(MARGIN_BIN_EDGES))


def _accumulate_margin(state, margin):
    values = np.abs(np.asarray(margin, np.float64)).reshape(-1)
    if not values.size:
        return
    if not np.isfinite(values).all():
        raise FloatingPointError("RSign margin contains non-finite values")
    state["count"] += int(values.size)
    smallest, largest = float(values.min()), float(values.max())
    state["min_abs"] = smallest if state["min_abs"] is None else min(state["min_abs"], smallest)
    state["max_abs"] = largest if state["max_abs"] is None else max(state["max_abs"], largest)
    state["sum_abs"] += float(values.sum())
    for threshold in MARGIN_THRESHOLDS:
        state["near_zero_counts"][format(threshold, ".8g")] += int(np.count_nonzero(values <= threshold))
    counts, _ = np.histogram(values, bins=[*MARGIN_BIN_EDGES, np.inf])
    state["histogram_counts"] = [int(a + b) for a, b in zip(state["histogram_counts"], counts)]


def _finish_margin(state):
    return dict(count=state["count"], min_abs_margin=state["min_abs"], max_abs_margin=state["max_abs"],
        mean_abs_margin=state["sum_abs"] / state["count"] if state["count"] else None,
        near_zero_counts=state["near_zero_counts"],
        absolute_margin_histogram=dict(lower_bounds=list(MARGIN_BIN_EDGES),
            counts=state["histogram_counts"], bins="[lower,next_lower), final bin [100,+infinity)"))


def _normalized_batch(dataset, start, stop, precision, rms_floor):
    dtype = np.complex128 if precision == "double" else np.complex64
    real_dtype = np.float64 if precision == "double" else np.float32
    mask = np.asarray(dataset["mask"], bool)
    a = np.where(mask, dataset["h1"][start:stop], 0).astype(dtype)
    b = np.where(mask, dataset["h2"][start:stop], 0).astype(dtype)
    base = (a + b) * .5
    rms = np.sqrt((base.real[:, mask] ** 2 + base.imag[:, mask] ** 2).mean(axis=1)).clip(rms_floor)
    x = np.stack((a.real, a.imag, b.real, b.imag), axis=1) / rms[:, None, None]
    return x.astype(real_dtype, copy=False), rms


def compare_activation_precisions(model, dataset, *, batch_size=128, rms_floor=1e-6):
    """Return serializable layer aggregates and per-sample precision differences.

    Both model copies run on CPU with independent FP64/FP32 normalization and
    arithmetic, matching models.predict_precision. Supplied weights/BN buffers,
    module modes, and observations are left unchanged. All hidden RSign sites
    (including inactive frequency positions) are traced; output errors use the
    dataset's active-tone mask. No href or true channel is required.
    """
    import torch
    from .models import BinaryResidualEstimator, RSign
    if not isinstance(model, BinaryResidualEstimator) or model.config.model != "binary":
        raise ValueError("RSign precision diagnostics require a binary residual model")
    if batch_size < 1 or not np.isfinite(rms_floor) or rms_floor <= 0:
        raise ValueError("batch_size and rms_floor must be positive")
    h1, h2 = np.asarray(dataset["h1"]), np.asarray(dataset["h2"])
    mask = np.asarray(dataset["mask"], bool)
    if h1.ndim != 2 or h1.shape != h2.shape or h1.shape[1] != 64 or len(h1) == 0:
        raise ValueError("Expected nonempty matching [N,64] observations")
    if mask.shape != (64,) or not np.any(mask) or not np.isfinite(h1).all() or not np.isfinite(h2).all():
        raise ValueError("Invalid mask or non-finite observations")
    if model.config.gate == "oracle":
        if "snr_db" not in dataset or np.asarray(dataset["snr_db"]).shape != (len(h1),):
            raise ValueError("Oracle-gated model requires one explicitly supplied SNR per sample")
    models = {
        "fp64": copy.deepcopy(model).cpu().double().eval(),
        "fp32": copy.deepcopy(model).cpu().float().eval(),
    }
    models["fp64"].reference_precision = "double"
    models["fp32"].reference_precision = "float"
    layer_names = [name for name, module in models["fp64"].named_modules() if isinstance(module, RSign) and module.binary]
    if not layer_names:
        raise ValueError("No binary RSign layers found")
    traces = {precision: {} for precision in models}
    handles = []
    totals = {name: dict(layer=name, activation_count=0, flip_count=0,
        fp64=_margin_accumulator(), fp32=_margin_accumulator(),
        flipped_fp64=_margin_accumulator(), flipped_fp32=_margin_accumulator()) for name in layer_names}

    def hook(precision, name):
        def record(module, inputs, output):
            # Subtract in the layer's own dtype, matching the actual RSign step.
            margin = (inputs[0].detach() - module.beta.detach()).cpu().numpy().copy()
            signs = output.detach().cpu().numpy().copy()
            traces[precision][name] = (margin, signs)
        return record

    for precision, replica in models.items():
        for name, module in replica.named_modules():
            if name in totals:
                handles.append(module.register_forward_hook(hook(precision, name)))
    per_sample = []
    error_square_sum, output_square_sum, absolute_sum = 0., 0., 0.
    global_maximum = 0.
    try:
        with torch.inference_mode():
            for start in range(0, len(h1), batch_size):
                stop = min(start + batch_size, len(h1))
                outputs = {}
                for precision, arithmetic in (("fp64", "double"), ("fp32", "float")):
                    traces[precision].clear()
                    x, rms = _normalized_batch(dataset, start, stop, arithmetic, rms_floor)
                    xb = torch.from_numpy(x)
                    snr = torch.as_tensor(dataset["snr_db"][start:stop]) if model.config.gate == "oracle" else None
                    output = models[precision](xb, snr).numpy()
                    outputs[precision] = (output[:, 0] + 1j * output[:, 1]) * rms[:, None]
                    if not np.isfinite(outputs[precision]).all():
                        raise FloatingPointError(f"Non-finite {precision} output")
                sample_flips = np.zeros(stop - start, dtype=np.int64)
                sample_counts = np.zeros(stop - start, dtype=np.int64)
                sample_min64 = np.full(stop - start, np.inf)
                sample_min32 = np.full(stop - start, np.inf)
                sample_near64 = np.zeros(stop - start, dtype=np.int64)
                sample_near32 = np.zeros(stop - start, dtype=np.int64)
                for name in layer_names:
                    margin64, sign64 = traces["fp64"][name]
                    margin32, sign32 = traces["fp32"][name]
                    if sign64.shape != sign32.shape:
                        raise RuntimeError(f"Activation shape mismatch at {name}")
                    flipped = sign64 != sign32
                    state = totals[name]
                    state["activation_count"] += int(flipped.size)
                    state["flip_count"] += int(np.count_nonzero(flipped))
                    _accumulate_margin(state["fp64"], margin64)
                    _accumulate_margin(state["fp32"], margin32)
                    _accumulate_margin(state["flipped_fp64"], margin64[flipped])
                    _accumulate_margin(state["flipped_fp32"], margin32[flipped])
                    sample_flips += flipped.reshape(stop - start, -1).sum(axis=1)
                    sample_counts += int(np.prod(flipped.shape[1:]))
                    a, b = np.abs(margin64.astype(np.float64)).reshape(stop - start, -1), np.abs(margin32.astype(np.float64)).reshape(stop - start, -1)
                    sample_min64 = np.minimum(sample_min64, a.min(axis=1))
                    sample_min32 = np.minimum(sample_min32, b.min(axis=1))
                    sample_near64 += (a <= 1e-6).sum(axis=1)
                    sample_near32 += (b <= 1e-6).sum(axis=1)
                output64 = outputs["fp64"][:, mask].astype(np.complex128)
                difference = outputs["fp32"][:, mask].astype(np.complex128) - output64
                magnitudes = np.abs(difference)
                errors = np.sum(magnitudes ** 2, axis=1)
                powers = np.sum(np.abs(output64) ** 2, axis=1)
                error_square_sum += float(errors.sum())
                output_square_sum += float(powers.sum())
                absolute_sum += float(magnitudes.sum())
                global_maximum = max(global_maximum, float(magnitudes.max()))
                for offset, index in enumerate(range(start, stop)):
                    per_sample.append(dict(sample_index=index,
                        sample_id=str(dataset["sample_id"][index]) if "sample_id" in dataset else str(index),
                        channel_id=str(dataset["channel_id"][index]) if "channel_id" in dataset else None,
                        snr_db=float(dataset["snr_db"][index]) if "snr_db" in dataset else None,
                        total_rsign_activations=int(sample_counts[offset]), total_rsign_flips=int(sample_flips[offset]),
                        rsign_flip_rate=float(sample_flips[offset] / sample_counts[offset]),
                        fp64_min_abs_margin=float(sample_min64[offset]), fp32_min_abs_margin=float(sample_min32[offset]),
                        fp64_near_zero_count_1e_6=int(sample_near64[offset]), fp32_near_zero_count_1e_6=int(sample_near32[offset]),
                        output_max_abs_complex_error=float(magnitudes[offset].max()),
                        output_mean_squared_complex_error=float(errors[offset] / mask.sum()),
                        output_relative_l2_error=float(np.sqrt(errors[offset] / max(powers[offset], 1e-300)))))
    finally:
        for handle in handles:
            handle.remove()
    layer_rows = []
    for name in layer_names:
        state = totals[name]
        layer_rows.append(dict(layer=name, activation_count=state["activation_count"], flip_count=state["flip_count"],
            flip_rate=state["flip_count"] / state["activation_count"],
            fp64_margin=_finish_margin(state["fp64"]), fp32_margin=_finish_margin(state["fp32"]),
            flipped_fp64_margin=_finish_margin(state["flipped_fp64"]), flipped_fp32_margin=_finish_margin(state["flipped_fp32"])))
    count = sum(row["activation_count"] for row in layer_rows)
    flips = sum(row["flip_count"] for row in layer_rows)
    return dict(schema_version=1, scope="actual independent PyTorch FP64 versus FP32 RSign traces; not C++ internal traces",
        input_semantics="identical supplied observations; no automatic quantization; independent dtype-specific RMS normalization",
        normalization=dict(active_tones=int(mask.sum()), rms_floor=float(rms_floor), rule="RMS of two-observation LS mean"),
        sign_convention="margin=input-beta; sign is +1 for margin>=0, otherwise -1",
        model_config=model.config.to_dict(), oracle_gate=model.config.gate == "oracle",
        margin_units="normalized internal RSign preactivation units; no empirical threshold fitting",
        near_zero_thresholds=list(MARGIN_THRESHOLDS), sample_count=len(h1),
        activation_count=count, flip_count=flips, flip_rate=flips / count,
        output_difference=dict(active_tones_only=True, max_abs_complex_error=global_maximum,
            mean_abs_complex_error=absolute_sum / (len(h1) * mask.sum()),
            mean_squared_complex_error=error_square_sum / (len(h1) * mask.sum()),
            relative_l2_error=float(np.sqrt(error_square_sum / max(output_square_sum, 1e-300))),
            reference="independent PyTorch FP64 output, not true channel", denominator_floor=1e-300),
        layers=layer_rows, per_sample=per_sample)


def main(argv=None):
    import torch
    from .data import file_sha256, load_dataset
    from .models import load_checkpoint
    from .evaluate import _check_checkpoint_domain, _check_checkpoint_identity
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--rms-floor", type=float, default=1e-6)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--allow-domain-shift", action="store_true")
    args = parser.parse_args(argv)
    if args.threads < 1:
        parser.error("threads must be positive")
    out = Path(args.out)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite {out}")
    dataset = load_dataset(args.data)
    if dataset["metadata"]["split"] not in {"test", "historical_test"}:
        raise ValueError("CLI diagnostics require test or historical_test data")
    torch.set_num_threads(args.threads)
    model, _, checkpoint = load_checkpoint(args.checkpoint)
    identity = _check_checkpoint_identity(args.checkpoint, checkpoint, dataset)
    domain = _check_checkpoint_domain(checkpoint, dataset, allow_domain_shift=args.allow_domain_shift)
    result = compare_activation_precisions(model, dataset, batch_size=args.batch_size, rms_floor=args.rms_floor)
    # Verify serializability before creating artifacts.
    serialized = json.dumps(result, indent=2, allow_nan=False)
    out.mkdir(parents=True, exist_ok=False)
    (out / "report.json").write_text(serialized, encoding="utf-8")
    with (out / "per_sample.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(result["per_sample"][0]))
        writer.writeheader()
        writer.writerows(result["per_sample"])
    manifest = dict(scope=result["scope"], input_semantics=result["input_semantics"],
        data_sha256=file_sha256(args.data), checkpoint_sha256=file_sha256(args.checkpoint),
        identity_audit=identity, domain_audit=domain, dataset=dataset["metadata"],
        environment=dict(python=platform.python_version(), numpy=np.__version__, torch=torch.__version__, device="cpu"),
        source_sha256=file_sha256(__file__), outputs={p.name: file_sha256(p) for p in out.iterdir() if p.is_file()})
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(dict(output=str(out.resolve()), samples=result["sample_count"], flip_count=result["flip_count"],
        flip_rate=result["flip_rate"], input_semantics=result["input_semantics"]), indent=2))


if __name__ == "__main__":
    main()
