"""E03/E05 reliability and frozen-gate diagnostics; no fitting on held-out data.

The model's legacy L2 feature is deliberately reported separately from a
noise-corrected physical-SNR estimate: these quantities are not identical.
SNR labels and true noise powers are scoring references, not practical inputs.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import replace
import json
from pathlib import Path
import platform
import re

import numpy as np

from .baselines import estimate_noise_features
from .data import file_sha256, load_dataset, normalize_observations
from .metrics import db, nmse_per_sample


FEATURE_DEFINITIONS = {
    "pc_model": "models.reliability_db(pc): normalized input, FP32, legacy absolute epsilon and [-30,60] dB clipping",
    "l2_model": "models.reliability_db(l2): 10log10(sum|LS|^2 / sum|H1-H2|^2); not an unbiased physical-SNR estimate",
    "pc_analytical": "10log10(2|C|/(P-2|C|)); relative epsilon, float64, raw observations",
    "l2_corrected": "10log10((P-D)/D), D=sum|H1-H2|^2; relative epsilon and nonnegative signal clipping",
}


def _groups(dataset):
    levels = np.unique(dataset["snr_db"])
    for snr in levels:
        yield "snr", "ALL", float(snr), dataset["snr_db"] == snr
    for profile in np.unique(dataset["profile"]):
        for snr in levels:
            keep = (dataset["profile"] == profile) & (dataset["snr_db"] == snr)
            if np.any(keep):
                yield "profile_snr", str(profile), float(snr), keep


def _write_rows(path, rows):
    rows = iter(rows)
    first = next(rows, None)
    if first is None:
        return False
    with Path(path).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(first))
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(rows)
    return True


def reliability_measurements(dataset, *, batch_size=128, device="cpu"):
    """Score exact model features and explicitly named analytical alternatives."""
    import torch
    from .models import reliability_db
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    x, _, _ = normalize_observations(dataset)
    features = {name: np.empty(len(x), np.float64) for name in ("pc_model", "l2_model")}
    with torch.inference_mode():
        for start in range(0, len(x), batch_size):
            stop = min(start + batch_size, len(x))
            xb = torch.as_tensor(x[start:stop], device=device)
            for mode in ("pc", "l2"):
                features[f"{mode}_model"][start:stop] = reliability_db(xb, mode).cpu().numpy()
    analytical = estimate_noise_features(dataset)
    features["pc_analytical"] = analytical["snr_phasepc_db"]
    features["l2_corrected"] = analytical["snr_l2_db"]
    noise = {"pc": analytical["noise_var_phasepc"], "l2": analytical["noise_var_l2"]}
    return features, noise


def _feature_summary(dataset, features, noise):
    snr_truth = np.asarray(dataset["snr_db"], np.float64)
    true_noise = np.asarray(dataset["noise_var"], np.float64) if "noise_var" in dataset else None
    for grouping, profile, snr, keep in _groups(dataset):
        for name, values in features.items():
            estimate = values[keep]
            error = estimate - snr_truth[keep]
            noise_estimate = noise["pc" if name.startswith("pc") else "l2"][keep]
            noise_error = noise_estimate - true_noise[keep] if true_noise is not None else None
            yield dict(grouping=grouping, profile=profile, snr_db=snr,
                feature=name, count=int(keep.sum()), independent_channels=len(np.unique(dataset["channel_id"][keep])),
                estimated_snr_mean_db=float(estimate.mean()), bias_db=float(error.mean()),
                rmse_db=float(np.sqrt(np.mean(error ** 2))),
                estimated_snr_p05_db=float(np.quantile(estimate, .05)),
                estimated_snr_p50_db=float(np.quantile(estimate, .50)),
                estimated_snr_p95_db=float(np.quantile(estimate, .95)),
                estimated_noise_variance_mean=float(noise_estimate.mean()),
                true_noise_variance_mean=float(true_noise[keep].mean()) if true_noise is not None else None,
                noise_variance_bias=float(noise_error.mean()) if noise_error is not None else None,
                noise_variance_rmse=float(np.sqrt(np.mean(noise_error ** 2))) if noise_error is not None else None,
                model_feature=name.endswith("_model"), true_snr_used_for_scoring_only=True)


def _feature_sample_rows(dataset, features, noise):
    for i in range(len(dataset["h1"])):
        row = dict(sample_id=str(dataset["sample_id"][i]), channel_id=str(dataset["channel_id"][i]),
                   profile=str(dataset["profile"][i]), snr_db=float(dataset["snr_db"][i]))
        for name, values in features.items():
            row[f"{name}_db"] = float(values[i])
            row[f"{name}_error_db"] = float(values[i] - dataset["snr_db"][i])
        row.update(estimated_noise_var_pc=float(noise["pc"][i]), estimated_noise_var_l2=float(noise["l2"][i]),
                   true_noise_var=float(dataset["noise_var"][i]) if "noise_var" in dataset else None)
        yield row


def measure_model(model, dataset, *, batch_size=128, device="cpu"):
    """Measure the actual head residual via a hook, without duplicating forward."""
    import torch
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    x, _, rms = normalize_observations(dataset)
    mask = np.asarray(dataset["mask"], bool)
    model = model.to(device).eval()
    has_gate = hasattr(model, "gate_value")
    count = len(x)
    result = {key: np.empty(count, np.float64) for key in (
        "raw_residual_power", "applied_residual_power", "applied_residual_to_reference_ratio", "nmse", "ls_nmse")}
    result["gate"] = np.empty(count, np.float64) if has_gate else None
    captured = {}
    handle = model.head.register_forward_hook(lambda module, inputs, output: captured.update(delta=output.detach())) if has_gate else None
    try:
        with torch.inference_mode():
            for start in range(0, count, batch_size):
                stop = min(start + batch_size, count)
                xb = torch.as_tensor(x[start:stop], device=device, dtype=next(model.parameters()).dtype)
                snr = torch.as_tensor(dataset["snr_db"][start:stop], device=device)
                gate = model.gate_value(xb, snr) if has_gate else None
                captured.clear()
                output = model(xb, snr)
                base = (xb[:, :2] + xb[:, 2:]) * .5
                delta = captured["delta"] if has_gate else output - base
                output = output.cpu().numpy()
                delta = delta.cpu().numpy()
                prediction = (output[:, 0] + 1j * output[:, 1]) * rms[start:stop, None]
                raw_residual = (delta[:, 0] + 1j * delta[:, 1]) * rms[start:stop, None]
                ls = (dataset["h1"][start:stop] + dataset["h2"][start:stop]) * .5
                reference = dataset["href"][start:stop]
                applied = prediction.astype(np.complex128) - ls.astype(np.complex128)
                reference_power = np.mean(np.abs(reference[:, mask].astype(np.complex128)) ** 2, axis=1)
                raw_power = np.mean(np.abs(raw_residual[:, mask].astype(np.complex128)) ** 2, axis=1)
                applied_power = np.mean(np.abs(applied[:, mask]) ** 2, axis=1)
                result["raw_residual_power"][start:stop] = raw_power
                result["applied_residual_power"][start:stop] = applied_power
                result["applied_residual_to_reference_ratio"][start:stop] = applied_power / reference_power
                result["nmse"][start:stop] = nmse_per_sample(prediction, reference, mask)
                result["ls_nmse"][start:stop] = nmse_per_sample(ls, reference, mask)
                if has_gate:
                    result["gate"][start:stop] = gate.cpu().numpy().reshape(-1)
    finally:
        if handle is not None:
            handle.remove()
    for key, values in result.items():
        if values is not None and not np.all(np.isfinite(values)):
            raise FloatingPointError(f"Non-finite diagnostic quantity: {key}")
    return result


def _model_summary(dataset, name, measurements, metadata, saturation_threshold):
    for grouping, profile, snr, keep in _groups(dataset):
        gate = measurements["gate"][keep] if measurements["gate"] is not None else None
        r, ls = measurements["nmse"][keep], measurements["ls_nmse"][keep]
        yield dict(method=name, grouping=grouping, profile=profile, snr_db=snr,
            count=int(keep.sum()), independent_channels=len(np.unique(dataset["channel_id"][keep])),
            gate_mode=metadata["gate_mode"], oracle=metadata["oracle"], experiment=metadata["experiment"],
            gate_mean=float(gate.mean()) if gate is not None else None,
            gate_p05=float(np.quantile(gate, .05)) if gate is not None else None,
            gate_p50=float(np.quantile(gate, .50)) if gate is not None else None,
            gate_p95=float(np.quantile(gate, .95)) if gate is not None else None,
            gate_low_saturation_fraction=float(np.mean(gate <= saturation_threshold)) if gate is not None else None,
            gate_high_saturation_fraction=float(np.mean(gate >= 1 - saturation_threshold)) if gate is not None else None,
            gate_saturation_fraction=float(np.mean((gate <= saturation_threshold) | (gate >= 1 - saturation_threshold))) if gate is not None else None,
            raw_residual_power_mean=float(measurements["raw_residual_power"][keep].mean()),
            applied_residual_power_mean=float(measurements["applied_residual_power"][keep].mean()),
            applied_residual_to_reference_ratio_mean=float(measurements["applied_residual_to_reference_ratio"][keep].mean()),
            linear_mean_nmse_db=float(db(r.mean())), gain_vs_ls_db=float(db(ls.mean()) - db(r.mean())),
            fraction_worse_than_ls=float(np.mean(r > ls)))


def _model_sample_rows(dataset, name, measurements, metadata):
    for i in range(len(dataset["h1"])):
        yield dict(method=name, sample_id=str(dataset["sample_id"][i]), channel_id=str(dataset["channel_id"][i]),
            profile=str(dataset["profile"][i]), snr_db=float(dataset["snr_db"][i]),
            gate_mode=metadata["gate_mode"], oracle=metadata["oracle"], experiment=metadata["experiment"],
            gate=float(measurements["gate"][i]) if measurements["gate"] is not None else None,
            raw_residual_power=float(measurements["raw_residual_power"][i]),
            applied_residual_power=float(measurements["applied_residual_power"][i]),
            applied_residual_to_reference_ratio=float(measurements["applied_residual_to_reference_ratio"][i]),
            linear_nmse=float(measurements["nmse"][i]), ls_linear_nmse=float(measurements["ls_nmse"][i]),
            gain_vs_ls_db=float(db(measurements["ls_nmse"][i]) - db(measurements["nmse"][i])),
            worse_than_ls=bool(measurements["nmse"][i] > measurements["ls_nmse"][i]))


def report_gate_diagnostics(data_path, out_dir, checkpoints=(), *, ablation_gates=(),
                            batch_size=128, device="cpu", threads=2,
                            allow_domain_shift=False, saturation_threshold=.05):
    """Export feature accuracy, actual gate behavior and residual diagnostics."""
    import torch
    from .models import build_model, load_checkpoint
    from .evaluate import _check_checkpoint_identity
    if batch_size < 1 or threads < 1 or not 0 <= saturation_threshold < .5:
        raise ValueError("Invalid batch size, thread count, or saturation threshold")
    if len(set(ablation_gates)) != len(ablation_gates) or set(ablation_gates) - {"pc", "l2", "fixed", "none", "oracle"}:
        raise ValueError("Replacement gates must be unique supported gate names")
    out = Path(out_dir)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite {out}")
    dataset = load_dataset(data_path)
    if dataset["metadata"]["split"] not in {"test", "historical_test"}:
        raise ValueError("Gate diagnostics require test or historical_test data")
    specifications, used_names = [], set()
    for specification in checkpoints:
        if "=" not in specification:
            raise ValueError("Checkpoint must be NAME=PATH")
        name, path = specification.split("=", 1)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in used_names:
            raise ValueError("Checkpoint names must be unique filesystem-safe names")
        used_names.add(name)
        specifications.append((name, path))
    torch.set_num_threads(threads)
    features, noise = reliability_measurements(dataset, batch_size=batch_size, device=device)
    # Audit all inputs before creating any report files.
    loaded = []
    provenance = {}
    for name, path in specifications:
        from .evaluate import _check_checkpoint_domain
        model, config, checkpoint = load_checkpoint(path, device=device)
        identity = _check_checkpoint_identity(path, checkpoint, dataset)
        domain = _check_checkpoint_domain(checkpoint, dataset, allow_domain_shift=allow_domain_shift)
        provenance[name] = dict(path=str(Path(path).resolve()), sha256=file_sha256(path),
            model_config=config.to_dict(), overlap_audit=identity, domain_audit=domain)
        loaded.append((name, model, config))
    planned_names = set(used_names)
    for name, _, config in loaded:
        if config.model != "optcomnet":
            for mode in ablation_gates:
                tag = f"{name}__gate_{mode}_frozen"
                if tag in planned_names:
                    raise ValueError(f"Duplicate model/diagnostic name: {tag}")
                planned_names.add(tag)
    out.mkdir(parents=True, exist_ok=False)
    _write_rows(out / "per_sample_features.csv", _feature_sample_rows(dataset, features, noise))
    _write_rows(out / "feature_summary.csv", _feature_summary(dataset, features, noise))
    summary_rows, method_records, skipped = [], {}, {}

    def iter_model_rows():
        for name, model, config in loaded:
            variants = [(name, model, config, "frozen_checkpoint_diagnostic")]
            if config.model == "optcomnet":
                if ablation_gates:
                    skipped[name] = "OptComNet adaptation has no gate to replace"
            else:
                for mode in ablation_gates:
                    tag = f"{name}__gate_{mode}_frozen"
                    altered_config = replace(config, gate=mode)
                    altered = build_model(altered_config).to(device)
                    altered.load_state_dict(model.state_dict(), strict=True)
                    variants.append((tag, altered, altered_config, "frozen_weight_gate_replacement_not_retrained_ablation"))
            for tag, variant, variant_config, experiment in variants:
                record = dict(parent_checkpoint=name, gate_mode=variant_config.gate if variant_config.model != "optcomnet" else "not_applicable",
                    oracle=variant_config.gate == "oracle" and variant_config.model != "optcomnet",
                    experiment=experiment, additional_information="dataset SNR labels" if variant_config.gate == "oracle" else None)
                method_records[tag] = record
                measurements = measure_model(variant, dataset, batch_size=batch_size, device=device)
                summary_rows.extend(_model_summary(dataset, tag, measurements, record, saturation_threshold))
                yield from _model_sample_rows(dataset, tag, measurements, record)

    _write_rows(out / "per_sample_models.csv", iter_model_rows())
    _write_rows(out / "model_summary.csv", summary_rows)
    manifest = dict(schema_version=1, dataset=dataset["metadata"], data_path=str(Path(data_path).resolve()),
        data_sha256=file_sha256(data_path), sample_count=len(dataset["h1"]), checkpoints=provenance,
        methods=method_records, skipped=skipped, feature_definitions=FEATURE_DEFINITIONS,
        allow_domain_shift=allow_domain_shift, saturation_threshold=saturation_threshold,
        gate_definition="g is LS-retention gate; output=LS+(1-g)*delta; g also enters the residual head",
        residual_definition="mean complex magnitude-squared over 52 active tones, after undoing input RMS normalization",
        feature_reference="dataset snr_db and optional noise_var are scoring references only; interpret using dataset SNR definition",
        uncertainty_scope="descriptive diagnostics only; no training or hyperparameter selection; no confidence intervals",
        comparison_scope="gate replacement changes both head conditioning and residual scaling; frozen replacements are not retrained comparisons",
        oracle_definition="oracle means access to dataset SNR labels; it is not a channel-estimation error lower bound",
        environment=dict(python=platform.python_version(), numpy=np.__version__, torch=torch.__version__, device=device),
        source_hashes={name: file_sha256(Path(__file__).parent / name) for name in ("gate_diagnostics.py", "models.py", "baselines.py", "data.py", "evaluate.py")},
        outputs={path.name: file_sha256(path) for path in out.iterdir() if path.is_file()})
    with (out / "manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2, ensure_ascii=False, allow_nan=False)
    return dict(output=str(out.resolve()), samples=len(dataset["h1"]), methods=list(method_records), features=list(features))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--checkpoint", action="append", default=[])
    parser.add_argument("--ablation-gates", nargs="*", choices=["pc", "l2", "fixed", "none", "oracle"], default=[])
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--allow-domain-shift", action="store_true")
    parser.add_argument("--saturation-threshold", type=float, default=.05)
    args = parser.parse_args(argv)
    result = report_gate_diagnostics(args.data, args.out, args.checkpoint, ablation_gates=args.ablation_gates,
        batch_size=args.batch_size, threads=args.threads, device=args.device,
        allow_domain_shift=args.allow_domain_shift, saturation_threshold=args.saturation_threshold)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
