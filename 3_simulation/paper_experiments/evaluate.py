"""Frozen-model evaluation with per-record errors, grouped curves and provenance."""
from __future__ import annotations

import argparse
import csv
from dataclasses import replace
import json
import platform
from pathlib import Path
import re

import numpy as np

from .data import load_dataset, file_sha256
from .metrics import nmse_per_sample, summarize, summarize_training_seeds


def write_csv(path, rows):
    rows = list(rows)
    if not rows:
        return
    with Path(path).open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_report(dataset, predictions, out_dir, *, provenance=None, bootstrap=1000,
                 bootstrap_seed=20261002, save_predictions=False, plot=True):
    out = Path(out_dir)
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite {out}")
    if "ls" not in predictions:
        predictions = {"ls": (dataset["h1"] + dataset["h2"]) * .5, **predictions}
    ratios = {name: nmse_per_sample(value, dataset["href"], dataset["mask"]) for name, value in predictions.items()}
    rows, macros = [], []
    for name, r in ratios.items():
        method_rows, macro = summarize(r, ratios["ls"], dataset, method=name,
                                      bootstrap=bootstrap, seed=bootstrap_seed)
        rows.extend(method_rows)
        macros.append(macro)
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out / "summary.csv", rows)
    write_csv(out / "macro_summary.csv", macros)
    write_csv(out / "training_seed_summary.csv", summarize_training_seeds(macros, (provenance or {}).get("checkpoints", {})))
    with (out / "per_sample_errors.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["sample_id", "channel_id", "profile", "snr_db", *[f"{m}:linear_nmse" for m in ratios]])
        for i in range(len(dataset["h1"])):
            writer.writerow([dataset["sample_id"][i], dataset["channel_id"][i], dataset["profile"][i],
                             float(dataset["snr_db"][i]), *[float(r[i]) for r in ratios.values()]])
    if save_predictions:
        with (out / "predictions.npz").open("xb") as f:
            np.savez_compressed(f, **predictions)
    manifest = dict(schema_version=1, dataset=dataset["metadata"], methods=list(predictions),
                    provenance=provenance or {}, sample_count=len(dataset["h1"]),
                    bootstrap_seed=bootstrap_seed, bootstrap_repetitions=bootstrap,
                    uncertainty_scope="test channel sampling only; not training-seed variance",
                    metric="10log10(mean per-sample linear NMSE), 52 active tones",
                    environment=dict(python=platform.python_version(), numpy=np.__version__, platform=platform.platform()),
                    outputs={})
    if plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(7, 4.4))
        for index, method in enumerate(predictions):
            selected = [r for r in rows if r["method"] == method and r["grouping"] == "snr"]
            xs = [r["snr_db"] for r in selected]
            ys = [r["linear_mean_nmse_db"] for r in selected]
            color = plt.get_cmap("tab20")(index % 20)
            ax.plot(xs, ys, marker="o", markersize=3, label=method,
                    color=color, linestyle="-" if index < 20 else "--")
            if all(r["nmse_ci_low_db"] is not None for r in selected):
                ax.fill_between(xs, [r["nmse_ci_low_db"] for r in selected],
                                [r["nmse_ci_high_db"] for r in selected], alpha=.12, color=color)
        ax.set(xlabel="SNR (dB; see manifest for definition)", ylabel="NMSE (dB, linear mean)")
        ax.grid(alpha=.25)
        ax.legend(fontsize=7, ncol=2)
        fig.tight_layout()
        fig.savefig(out / "nmse.png", dpi=180)
        fig.savefig(out / "nmse.pdf")
        plt.close(fig)
    for path in out.iterdir():
        if path.is_file():
            manifest["outputs"][path.name] = file_sha256(path)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
    return dict(output=str(out), samples=len(dataset["h1"]), methods=list(predictions), summary=macros)


def _check_checkpoint_identity(checkpoint_path, checkpoint, dataset):
    run = checkpoint.get("run_config", {})
    record = run.get("data_identity")
    if not record:
        return "unknown_historical_or_external_checkpoint"
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Checkpoint identity path must remain inside its experiment directory")
    identity_path = Path(checkpoint_path).resolve().parent / relative
    if not identity_path.is_file() or file_sha256(identity_path) != record.get("sha256"):
        raise ValueError("Checkpoint identity file missing or hash mismatch")
    checked = False
    with np.load(identity_path, allow_pickle=False) as ids:
        for key in ids.files:
            field = next((field for field in ("channel_fingerprint", "channel_id", "sample_id")
                          if key.endswith("_" + field)), None)
            checked = checked or field is not None and field in dataset
            if field and field in dataset and np.intersect1d(ids[key], dataset[field]).size:
                raise ValueError(f"Test data overlaps checkpoint {key}: {checkpoint_path}")
    if not checked:
        return "identity_file_present_but_comparable_fields_missing"
    if run.get("pretraining_overlap_audit") == "unknown":
        return "current_fit_checked_upstream_pretraining_unknown"
    return "checked_against_training_identity_file"


def _check_checkpoint_domain(checkpoint, dataset, allow_domain_shift=False):
    fitted = checkpoint.get("run_config", {}).get("training_domain", {})
    actual = dataset["metadata"]
    fields = ("reference_plane", "target_definition", "snr_definition")
    differences = {field: {"training": fitted[field], "evaluation": actual[field]}
                   for field in fields if fitted.get(field) is not None and actual.get(field) is not None
                   and fitted[field] != actual[field]}
    unknown = [field for field in fields if fitted.get(field) is None or actual.get(field) is None]
    if differences and not allow_domain_shift:
        raise ValueError(f"Checkpoint reference plane/target/SNR differs; explicit domain-shift evaluation required: {differences}")
    return dict(status="explicit_domain_shift" if differences else "partially_unknown" if unknown else "matched",
                training=fitted, differences=differences, unknown_fields=unknown)


def _check_baseline_identity(state, dataset):
    from .baselines import assert_evaluation_disjoint
    assert_evaluation_disjoint(dataset, {**state, "provenance": state.get("provenance", {})})
    provenance = state.get("provenance", {})
    checked = all(provenance.get(f"{split}_channel_ids") for split in ("train", "val"))
    return "checked" if checked else "identity_audit_metadata_not_available"


def evaluate(data_path, out_dir, *, baseline_path=None, methods=None, checkpoints=(),
             ablation_gates=(), batch_size=128, device="cpu", threads=2, bootstrap=1000,
             save_predictions=False, plot=True, allow_domain_shift=False, phase_alignment=False):
    if Path(out_dir).exists():
        raise FileExistsError(out_dir)
    dataset = load_dataset(data_path)
    if dataset["metadata"]["split"] not in ("test", "historical_test"):
        raise ValueError("Final evaluation requires test or explicitly historical_test data")
    prediction = {"ls": (dataset["h1"] + dataset["h2"]) * .5}
    provenance = dict(data_sha256=file_sha256(data_path), dataset_path=str(Path(data_path).resolve()),
                      allow_domain_shift=allow_domain_shift, baseline=None, checkpoints={}, skipped={})
    state = None
    if baseline_path:
        from .baselines import load_baselines, predict_baseline, _paths
        state = load_baselines(baseline_path)
        audit = _check_baseline_identity(state, dataset)
        domain = _check_checkpoint_domain({"run_config": {"training_domain": state.get("training_domain", {})}}, dataset, allow_domain_shift)
        provenance["baseline"] = dict(path=str(baseline_path), identity_audit=audit,
                                       fit_reference_plane=state["reference_plane"],
                                       domain_audit=domain,
                                       artifacts={str(p.resolve()): file_sha256(p) for p in _paths(baseline_path)})
        names = list(methods) if methods else list(state["models"])
        for name in names:
            if name in ("oracle_lmmse", "practical_lmmse") and dataset["metadata"]["reference_plane"] != "A":
                provenance["skipped"][name] = "covariance/noise shrinkage model requires ideal Plane A; augmented linear_lmmse remains available"
                continue
            prediction[name] = predict_baseline(name, dataset, state, allow_domain_shift=allow_domain_shift)
    if phase_alignment:
        from .diagnostics import phase_aligned_predictions
        prediction.update(phase_aligned_predictions(dataset, state))
        provenance["phase_alignment"] = "phi_hat from observed LTF correlation; align h2 to h1 then map estimate by (1+exp(j*phi_hat))/2 to pair-average target"
    if checkpoints:
        import torch
        from .models import build_model, load_checkpoint, predict
        torch.set_num_threads(threads)
        for spec in checkpoints:
            if "=" not in spec:
                raise ValueError("Checkpoint specification must be NAME=PATH")
            name, path = spec.split("=", 1)
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in prediction:
                raise ValueError(f"Duplicate or invalid method name {name}")
            model, config, saved = load_checkpoint(path, device=device)
            identity = _check_checkpoint_identity(path, saved, dataset)
            domain = _check_checkpoint_domain(saved, dataset, allow_domain_shift)
            run = saved.get("run_config", {})
            training = run.get("training_config", {})
            provenance["checkpoints"][name] = dict(path=str(Path(path).resolve()), sha256=file_sha256(path),
                model_config=config.to_dict(), overlap_audit=identity, domain_audit=domain,
                training_seed=training.get("seed"),
                training_recipe={**{key: value for key, value in training.items()
                                     if key not in ("seed", "train", "val", "out", "device", "threads")},
                                 "train_data_sha256": run.get("data", {}).get("train", {}).get("sha256"),
                                 "val_data_sha256": run.get("data", {}).get("validation", {}).get("sha256")})
            prediction[name] = predict(model, dataset, batch_size=batch_size, device=device)
            if config.model != "optcomnet":
                for gate in ablation_gates:
                    tag = f"{name}__gate_{gate}_frozen"
                    if tag in prediction:
                        raise ValueError(f"Duplicate method/diagnostic name {tag}")
                    altered = build_model(replace(config, gate=gate)).to(device)
                    altered.load_state_dict(model.state_dict(), strict=True)
                    prediction[tag] = predict(altered, dataset, batch_size=batch_size, device=device)
                    provenance["checkpoints"][tag] = dict(parent=name, gate=gate,
                        experiment="frozen_weight_diagnostic_not_retrained_ablation", oracle=gate == "oracle")
    return write_report(dataset, prediction, out_dir, provenance=provenance, bootstrap=bootstrap,
                        save_predictions=save_predictions, plot=plot)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--baselines")
    p.add_argument("--methods", nargs="+")
    p.add_argument("--checkpoint", action="append", default=[])
    p.add_argument("--ablation-gates", nargs="*", choices=["pc", "l2", "fixed", "none", "oracle"], default=[])
    p.add_argument("--batch-size", type=int, default=128)
    p.add_argument("--device", default="cpu")
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--bootstrap", type=int, default=1000)
    p.add_argument("--save-predictions", action="store_true")
    p.add_argument("--no-plots", action="store_true")
    p.add_argument("--allow-domain-shift", action="store_true")
    a = p.parse_args()
    if a.threads < 1 or a.batch_size < 1 or a.bootstrap < 0:
        p.error("Invalid thread, batch or bootstrap count")
    print(json.dumps(evaluate(a.data, a.out, baseline_path=a.baselines, methods=a.methods,
        checkpoints=a.checkpoint, ablation_gates=a.ablation_gates, batch_size=a.batch_size,
        device=a.device, threads=a.threads, bootstrap=a.bootstrap, save_predictions=a.save_predictions,
        plot=not a.no_plots, allow_domain_shift=a.allow_domain_shift), indent=2))


if __name__ == "__main__":
    main()
