"""Evaluate independent TGn-B-adapted weights against retained receiver v2.

The target is a clean LLTF replay under noisy front-end decisions. Equalization
numbers here are channel-mismatch proxies, not DATA-symbol EVM, BER, or PER.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]          # 3_simulation (holds paper_experiments/)
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _layout import RESULTS  # noqa: E402

from paper_experiments.data import assert_disjoint, file_sha256, load_dataset, subset
from paper_experiments.evaluate import _check_checkpoint_domain
from paper_experiments.metrics import db, nmse_per_sample, paired_cluster_interval

BASELINE_CHECKPOINT = RESULTS / "receiver_aligned_v2_20261007/model/best.pt"
BASELINE_SHA256 = "2d4eedd8d70181b103690041112d6ca6326a540cd9f7958c9ff2b51f9f062076"
METHODS = ("ls", "retained_receiver_v2", "tgnb_adapted")
METHOD_LABELS = {"ls": "Dual-L-LTF LS", "retained_receiver_v2": "Retained receiver BNN v2",
                 "tgnb_adapted": "TGn-B-adapted BNN v3"}
IDENTITY_FIELDS = ("channel_fingerprint", "channel_id", "sample_id")
DOMAIN_FIELDS = ("reference_plane", "target_definition", "snr_definition")
TGN_FIELDS = ("channel_model", "profiles", "channel_bank_sha256", "channel_bank_data_sha256",
              "channel_implementation", "channel_parameters")
PROTOCOL_FIELDS = ("cpp_scale", "units", "input_quantization", "sampling_rate_hz",
                   "added_cfo_hz", "added_phase_noise", "added_iq_imbalance", "max_delay",
                   "delay_scale", "receiver_reset_samples", "frontend_samples", "fft_win_shift",
                   "min_plateau", "normalization", "label_adc_quantized", "label_control_source",
                   "training_window_rule", "source_hashes") + TGN_FIELDS


def validate_tgnb_protocol(datasets):
    """Validate declared MATLAB channel provenance, never claim conformance from a name alone."""
    fixture = all(d["metadata"].get("test_fixture") is True for d in datasets.values())
    checked = {}
    for split, data in datasets.items():
        meta = data["metadata"]
        if not all(field in data for field in IDENTITY_FIELDS):
            raise ValueError("TGn-B data require channel/sample IDs and physical CIR fingerprints")
        if fixture:
            checked[split] = {"test_fixture": True}
            continue
        if meta.get("test_fixture") is True:
            raise ValueError("Artificial and formal splits cannot be mixed")
        missing = [field for field in DOMAIN_FIELDS + PROTOCOL_FIELDS if field not in meta]
        if missing:
            raise ValueError(f"Missing TGn-B protocol fields: {missing}")
        if meta["channel_model"] != "TGn-B" or meta["profiles"] != ["tgn_b_nlos"]:
            raise ValueError("Expected explicitly declared TGn-B / tgn_b_nlos data")
        if set(np.asarray(data["profile"]).astype(str)) != {"tgn_b_nlos"}:
            raise ValueError("TGn-B profile labels disagree with metadata")
        if meta["channel_implementation"] != "MATLAB WLAN Toolbox wlanTGnChannel":
            raise ValueError("TGn-B channel implementation provenance is missing or changed")
        if not isinstance(meta["channel_parameters"], dict) or meta["channel_parameters"].get("DelayProfile") != "Model-B":
            raise ValueError("TGn-B channel parameters must bind DelayProfile Model-B")
        for field in ("channel_bank_sha256", "channel_bank_data_sha256"):
            digest = meta[field]
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError(f"Invalid TGn-B bank digest: {field}")
        if float(meta["cpp_scale"]) != 1.0 or float(meta["sampling_rate_hz"]) != 20_000_000:
            raise ValueError("TGn-B receiver observations require CE integer units at 20 MHz, cpp_scale=1")
        if meta.get("old_test_data_used") is not False or meta.get("bit_exact_receiver_claim") is not False:
            raise ValueError("TGn-B data must exclude old tests and declare the approximate frontend")
        sources = meta["source_hashes"]
        if not isinstance(sources, dict) or not sources:
            raise ValueError("TGn-B generator/frontend source hashes are required")
        for path, digest in sources.items():
            if not Path(path).is_file() or file_sha256(path) != digest:
                raise ValueError(f"TGn-B generation source changed or missing: {path}")
        checked[split] = {field: meta[field] for field in TGN_FIELDS}
        checked[split]["checked_source_files"] = len(sources)
    return dict(status="checked", test_fixture=fixture, datasets=checked,
                standard_source="Bound MATLAB WLAN Toolbox wlanTGnChannel, DelayProfile Model-B; bank artifacts are verified by the campaign audit",
                frontend_scope="Approximate LLTF frontend; no new bit-exact or full receiver equivalence claim")


def check_checkpoint_files(path, saved, config, *, fixture):
    """Require the selected candidate's unchanged training recipe and selected epoch."""
    if fixture:
        return {"test_fixture": True}
    folder = Path(path).resolve().parent
    run_path, config_path, summary_path = (folder / n for n in ("run_config.json", "model_config.json", "summary.json"))
    run = json.loads(run_path.read_text(encoding="utf-8"))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    if saved.get("run_config") != run or json.loads(config_path.read_text(encoding="utf-8")) != config.to_dict():
        raise ValueError("Checkpoint differs from its saved run/model configuration")
    if (summary.get("status") != "completed" or summary.get("checkpoint_sha256") != file_sha256(path)
            or summary.get("best_epoch") != saved.get("epoch") or summary.get("best_validation") != saved.get("validation")):
        raise ValueError("Checkpoint differs from completed model selection evidence")
    return {str(p): file_sha256(p) for p in (run_path, config_path, summary_path)}


def _json(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _csv(path, rows):
    rows = list(rows)
    if not rows:
        return
    with Path(path).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def check_checkpoint_identity(path, checkpoint, dataset, *, allow_own_validation=False):
    """Permit the current model's validation exposure only for validation reports.

    Training, upstream-pretraining and all test exposure always remain errors.
    A hash-bound identity sidecar is mandatory; unknown exposure is not a pass.
    """
    run = checkpoint.get("run_config", {})
    record = run.get("data_identity")
    if not record:
        raise ValueError("Checkpoint lacks an auditable data_identity sidecar")
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Checkpoint identity path must stay inside its checkpoint directory")
    identity_path = Path(path).resolve().parent / relative
    if not identity_path.is_file() or file_sha256(identity_path) != record.get("sha256"):
        raise ValueError("Checkpoint identity file missing or hash mismatch")
    if run.get("pretraining_overlap_audit") == "unknown":
        raise ValueError("Upstream pretraining identity is unknown")
    if allow_own_validation and dataset["metadata"]["split"] not in ("val", "validation"):
        raise ValueError("Only validation data can permit own-validation overlap")
    checked, overlaps, present = [], {}, []
    with np.load(identity_path, allow_pickle=False) as archive:
        for key in archive.files:
            field = next((f for f in IDENTITY_FIELDS if key.endswith("_" + f)), None)
            if field is None or field not in dataset:
                continue
            present.append(key)
            overlap = np.intersect1d(np.asarray(archive[key]).astype(str),
                                     np.asarray(dataset[field]).astype(str))
            permitted = allow_own_validation and key.startswith(("val_", "validation_"))
            if len(overlap) and not permitted:
                raise ValueError(f"Evaluation data overlaps checkpoint {key}")
            checked.append(key)
            if len(overlap):
                overlaps[key] = int(len(overlap))
    if not any(k.startswith("train_") for k in present) or not any(k.startswith(("val_", "validation_")) for k in present):
        raise ValueError("Identity sidecar must expose comparable train and validation identities")
    return dict(status="checked", identity_path=str(identity_path),
                identity_sha256=record["sha256"], checked_fields=checked,
                permitted_own_validation_overlaps=overlaps,
                scope="own validation may be reused for selection; test excludes all recorded exposure")


def equalization_proxy_per_sample(prediction, dataset, *, tau=.05):
    """Target-fixed inverse-channel sensitivity, matching the training loss.

    Gref=conj(Href)/(|Href|^2 + tau*mean52|Href|^2);
    proxy=mean52|Gref*(Hhat-Href)|^2. The reference enters only the reported
    error, never inference. This is not a measured DATA-symbol equalization EVM.
    """
    if not np.isfinite(tau) or tau <= 0:
        raise ValueError("equalizer tau must be finite and positive")
    mask = np.asarray(dataset["mask"], bool)
    pred = np.asarray(prediction, np.complex128)
    ref = np.asarray(dataset["href"], np.complex128)
    if pred.shape != ref.shape or not np.isfinite(pred).all():
        raise ValueError("Invalid equalization-proxy prediction")
    power = np.mean(np.abs(ref[:, mask]) ** 2, axis=1)
    if np.any(power <= 1e-20):
        raise ValueError("Zero reference energy makes the equalization proxy undefined")
    inverse = ref[:, mask].conj() / (np.abs(ref[:, mask]) ** 2 + tau * power[:, None])
    values = np.mean(np.abs(inverse * (pred[:, mask] - ref[:, mask])) ** 2, axis=1)
    if not np.isfinite(values).all():
        raise ValueError("Nonfinite equalization proxy")
    return values


def summarize_predictions(dataset, predictions, *, high_snr_db=25., equalizer_tau=.05,
                          bootstrap=1000, seed=20261009):
    """Pure count-preserving summaries, with paired physical-channel intervals."""
    if set(predictions) != set(METHODS):
        raise ValueError(f"Exactly these method identities are required: {METHODS}")
    if not np.isfinite(high_snr_db) or bootstrap < 0:
        raise ValueError("Invalid high-SNR threshold or bootstrap count")
    n = len(dataset["h1"])
    snrs = np.asarray(dataset["snr_db"])
    profiles = np.asarray(dataset["profile"]).astype(str)
    metrics = {
        "nmse": {m: nmse_per_sample(predictions[m], dataset["href"], dataset["mask"]) for m in METHODS},
        "equalization_mismatch_proxy": {m: equalization_proxy_per_sample(predictions[m], dataset, tau=equalizer_tau)
                                         for m in METHODS},
    }
    selections = [("all", "ALL", None, np.ones(n, bool)),
                  ("high_snr", "ALL", None, snrs >= high_snr_db)]
    selections += [("snr", "ALL", float(s), snrs == s) for s in np.unique(snrs)]
    selections += [("profile", str(p), None, profiles == p) for p in np.unique(profiles)]
    selections += [("profile_snr", str(p), float(s), (profiles == p) & (snrs == s))
                   for p in np.unique(profiles) for s in np.unique(snrs)]
    rows, macros, per_sample = [], [], []
    split = dataset["metadata"]["split"]
    for metric, values in metrics.items():
        for method in METHODS:
            current, baseline, old = values[method], values["ls"], values["retained_receiver_v2"]
            means = [current[snrs == s].mean() for s in np.unique(snrs)]
            macros.append(dict(split=split, metric=metric, method=method,
                               equal_snr_mean_linear=float(np.mean(means)),
                               equal_snr_mean_db=float(db(np.mean(means))),
                               count=n, snr_levels=len(means),
                               weighting="equal SNR linear means, then dB; not mean per-sample dB"))
            for grouping, profile, snr, keep in selections:
                if not keep.any():
                    continue
                r, b, o = current[keep], baseline[keep], old[keep]
                ci = paired_cluster_interval(r, b, np.asarray(dataset["channel_id"])[keep],
                                             repetitions=bootstrap, seed=seed)
                rows.append(dict(split=split, metric=metric, method=method, grouping=grouping,
                                 profile=profile, snr_db=snr, count=int(keep.sum()),
                                 mean_linear=float(r.mean()), linear_mean_db=float(db(r.mean())),
                                 p95_linear=float(np.quantile(r, .95)), exact_zero_count=int(np.sum(r == 0)),
                                 gain_vs_ls_db=float(db(b.mean()) - db(r.mean())),
                                 gain_vs_v2_db=float(db(o.mean()) - db(r.mean())),
                                 fraction_worse_than_ls=float(np.mean(r > b)),
                                 fraction_worse_than_v2=float(np.mean(r > o)),
                                 independent_channels=ci["independent_clusters"],
                                 mean_ci_low_db=ci["nmse_ci_low_db"], mean_ci_high_db=ci["nmse_ci_high_db"],
                                 gain_vs_ls_ci_low_db=ci["gain_ci_low_db"], gain_vs_ls_ci_high_db=ci["gain_ci_high_db"],
                                 bootstrap_repetitions=bootstrap))
    for index in range(n):
        row = dict(split=split, sample_id=str(dataset["sample_id"][index]),
                   channel_id=str(dataset["channel_id"][index]), profile=str(profiles[index]),
                   snr_db=float(snrs[index]))
        for metric, values in metrics.items():
            for method in METHODS:
                row[f"{method}:{metric}"] = float(values[method][index])
        per_sample.append(row)
    return dict(summary=rows, macro_summary=macros, per_sample=per_sample)


def _cpp_subset(dataset, limit):
    """Deterministic round-robin across profile/SNR strata; never ranks errors."""
    if limit < 0:
        raise ValueError("cpp_max_samples must be nonnegative; zero means all")
    if not limit or limit >= len(dataset["h1"]):
        return dataset
    groups = {}
    for i, (profile, snr) in enumerate(zip(dataset["profile"], dataset["snr_db"])):
        groups.setdefault((str(profile), float(snr)), []).append(i)
    selected, depth = [], 0
    ordered = sorted(groups)
    while len(selected) < limit:
        for key in ordered:
            if depth < len(groups[key]):
                selected.append(groups[key][depth])
                if len(selected) == limit:
                    break
        depth += 1
    return subset(dataset, np.array(selected))


def validate_int16_input(dataset, scale):
    from paper_experiments.cpp_reference import quantize_observations
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("cpp_scale must be finite and positive")
    declared = dataset["metadata"].get("cpp_scale")
    if declared is None or float(declared) != float(scale):
        raise ValueError("C++ scale must match explicit dataset metadata.cpp_scale")
    _, reconstructed, diagnostics = quantize_observations(dataset, scale=scale)
    mask = dataset["mask"]
    exact = all(np.array_equal(dataset[k][:, mask], reconstructed[k][:, mask]) for k in ("h1", "h2"))
    if not exact or diagnostics["input_clipped_scalars"]:
        raise ValueError("Receiver int16 input was changed by C++ round/clip; units or quantization mismatch")
    return dict(**diagnostics, exact_receiver_input_roundtrip=exact)


def check_new_training_contract(checkpoint, datasets, *, baseline_sha256, equalizer_tau, high_snr_db,
                                baseline_checkpoint=None, baseline_saved=None):
    """Bind reported diagnostics and preprocessing to the frozen training recipe."""
    run = checkpoint.get("run_config", {})
    fixture = all(d["metadata"].get("test_fixture") is True for d in datasets.values())
    loss = run.get("loss", {})
    params = loss.get("parameters", {}) if isinstance(loss, dict) else {}
    for key, value in (("eq_tau", equalizer_tau), ("high_snr_db", high_snr_db)):
        if key not in params and not fixture:
            raise ValueError(f"New checkpoint must declare loss.parameters.{key}")
        if key in params and float(params[key]) != float(value):
            raise ValueError(f"Evaluation {key} differs from the frozen training loss")
    pretrained = run.get("data", {}).get("pretrained", {}).get("sha256")
    if pretrained is None and not fixture:
        raise ValueError("New checkpoint must bind its frozen upstream checkpoint")
    if pretrained is not None and pretrained != baseline_sha256:
        raise ValueError("New checkpoint's upstream weights do not match the frozen comparator")
    training_dataset = None
    tgnb = validate_tgnb_protocol(datasets)
    if not fixture:
        if run.get("initialization") != "warm_start_same_architecture" or run.get("original_weights_replaced") is not False:
            raise ValueError("TGn-B training must preserve the frozen warm-start model")
        if run.get("training_config", {}).get("epochs") != 40:
            raise ValueError("Expected the declared 40-epoch TGn-B adaptation budget")
        for split, expected_count in (("val", 6912), ("test", 13824)):
            if len(datasets[split]["h1"]) != expected_count:
                raise ValueError(f"TGn-B {split} count differs from declared budget")
        record = run.get("data", {}).get("train", {})
        train_path = Path(record.get("path", ""))
        if not train_path.is_file() or file_sha256(train_path) != record.get("sha256"):
            raise ValueError("TGn-B training data provenance changed or missing")
        training_data = load_dataset(train_path)
        if training_data["metadata"].get("split") != "train" or len(training_data["h1"]) != 54000:
            raise ValueError("Expected 54000 explicitly labelled TGn-B training observations")
        if run.get("data", {}).get("validation", {}).get("sha256") != datasets["val"]["metadata"]["file_sha256"]:
            raise ValueError("Evaluation validation differs from the model-selection data")
        recorded = run.get("dataset_metadata", {})
        if recorded.get("train") != training_data["metadata"] or recorded.get("validation") != datasets["val"]["metadata"]:
            raise ValueError("Checkpoint dataset metadata differs from its hash-bound training/validation files")
        assert_disjoint(training_data, datasets["val"], datasets["test"])
        if baseline_checkpoint is None or baseline_saved is None:
            raise ValueError("TGn-B training exposure requires the audited retained-v2 checkpoint")
        exposure = check_checkpoint_identity(baseline_checkpoint, baseline_saved, training_data)
        tgnb = validate_tgnb_protocol({"train": training_data, **datasets})
        sources = run.get("source_sha256", {})
        if not {"receiver_training.py", "training.py", "models.py", "data.py", "export_cpp.py"}.issubset(sources):
            raise ValueError("Checkpoint lacks complete training implementation provenance")
        for name, digest in sources.items():
            path = ROOT / "paper_experiments" / name
            if not path.is_file() or file_sha256(path) != digest:
                raise ValueError(f"Training implementation changed: {name}")
        training_dataset = dict(path=str(train_path), sha256=record["sha256"], samples=54000,
                                upstream_identity=exposure)
    trained = run.get("dataset_metadata", {}).get("train", {})
    checks = {}
    for split, dataset in datasets.items():
        actual = dataset["metadata"]
        differences = {key: dict(training=trained.get(key), evaluation=actual.get(key))
                       for key in PROTOCOL_FIELDS if key in trained and trained[key] != actual.get(key)}
        if differences:
            raise ValueError(f"Receiver preprocessing/protocol mismatch: {differences}")
        if actual.get("old_test_data_used") is True:
            raise ValueError("Old system test data cannot be used for receiver adaptation")
        checks[split] = dict(compared_fields=[key for key in PROTOCOL_FIELDS if key in trained],
                             unavailable_fields=[key for key in PROTOCOL_FIELDS if key not in trained],
                             old_test_data_used=actual.get("old_test_data_used"))
    return dict(loss_parameters=params, upstream_checkpoint_sha256=pretrained,
                receiver_protocol=checks, test_fixture=fixture, training_dataset=training_dataset,
                tgnb_protocol=tgnb)


def evaluate_tgnb_receiver_model(val_path, test_path, checkpoint, out_dir, *, baseline_checkpoint=BASELINE_CHECKPOINT,
                            baseline_sha256=BASELINE_SHA256, batch_size=128, device="cuda", threads=2,
                            bootstrap=1000, seed=20261009, high_snr_db=25., equalizer_tau=.05,
                            save_predictions=False, export_cpp=True, cpp_check=True,
                            cpp_scale=1.0, cpp_max_samples=128, compiler=None):
    """Write a new auditable report; no optimizer, calibration, or PER is run."""
    import torch
    from paper_experiments.models import load_checkpoint, predict

    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError(out)
    if batch_size < 1 or threads < 1 or bootstrap < 0 or cpp_max_samples < 0:
        raise ValueError("Invalid batch/threads/bootstrap/C++ sample settings")
    if not np.isfinite(equalizer_tau) or equalizer_tau <= 0 or not np.isfinite(high_snr_db):
        raise ValueError("Invalid equalization tau or high-SNR threshold")
    checkpoint, baseline_checkpoint = Path(checkpoint).resolve(), Path(baseline_checkpoint).resolve()
    hashes = {"tgnb_adapted": file_sha256(checkpoint), "retained_receiver_v2": file_sha256(baseline_checkpoint)}
    if hashes["retained_receiver_v2"] != baseline_sha256:
        raise ValueError("Frozen old checkpoint hash mismatch")
    datasets = {"val": load_dataset(val_path), "test": load_dataset(test_path)}
    if baseline_sha256 != BASELINE_SHA256 and not all(d["metadata"].get("test_fixture") is True for d in datasets.values()):
        raise ValueError("Formal evaluation must retain the retained receiver-v2 checkpoint hash; overrides are fixture-only")
    for split, data in datasets.items():
        if data["metadata"]["split"] != split:
            raise ValueError(f"Expected explicitly labelled {split} data")
        if not str(data["metadata"]["reference_plane"]).startswith("receiver_"):
            raise ValueError("This evaluator requires an explicit receiver reference plane")
    assert_disjoint(datasets["val"], datasets["test"])
    for field in DOMAIN_FIELDS + PROTOCOL_FIELDS:
        if datasets["val"]["metadata"].get(field) != datasets["test"]["metadata"].get(field):
            raise ValueError(f"Validation/test domain mismatch in {field}")

    models, provenance, training_contract, saved_models = {}, {}, None, {}
    for name, path in (("retained_receiver_v2", baseline_checkpoint), ("tgnb_adapted", checkpoint)):
        model, config, saved = load_checkpoint(path, device=device)
        files = check_checkpoint_files(path, saved, config, fixture=all(d["metadata"].get("test_fixture") is True for d in datasets.values()))
        if config.model != "binary" or config.gate != "pc":
            raise ValueError("Receiver comparison requires binary, non-oracle PC-gated checkpoints")
        if name == "tgnb_adapted":
            training_contract = check_new_training_contract(saved, datasets, baseline_sha256=hashes["retained_receiver_v2"],
                                                            equalizer_tau=equalizer_tau, high_snr_db=high_snr_db,
                                                            baseline_checkpoint=baseline_checkpoint,
                                                            baseline_saved=saved_models["retained_receiver_v2"])
        audits = {}
        for split, data in datasets.items():
            audits[split] = dict(identity=check_checkpoint_identity(
                path, saved, data, allow_own_validation=name == "tgnb_adapted" and split == "val"),
                domain=_check_checkpoint_domain(saved, data, allow_domain_shift=name == "retained_receiver_v2"))
            if name == "tgnb_adapted" and audits[split]["domain"]["status"] != "matched":
                raise ValueError("New checkpoint must fully declare and match the receiver evaluation domain")
        models[name] = model
        saved_models[name] = saved
        provenance[name] = dict(path=str(path), sha256=hashes[name], model_config=config.to_dict(),
                                epoch=saved.get("epoch"), training_seed=saved.get("run_config", {}).get("training_config", {}).get("seed"),
                                audits=audits, training_artifacts=files, label=METHOD_LABELS[name])
    if export_cpp or cpp_check:
        from paper_experiments.export_cpp import require_supported
        require_supported(models["tgnb_adapted"].config)
    cpp_input = None
    if cpp_check:
        chosen = _cpp_subset(datasets["test"], cpp_max_samples)
        cpp_scale = chosen["metadata"].get("cpp_scale") if cpp_scale is None else cpp_scale
        if cpp_scale is None:
            raise ValueError("C++ check requires metadata.cpp_scale or matching explicit --cpp-scale")
        cpp_input = validate_int16_input(chosen, cpp_scale)

    out.mkdir(parents=True, exist_ok=False)
    all_rows, all_macros, all_samples = [], [], []
    original_threads = torch.get_num_threads()
    started = datetime.now(timezone.utc).isoformat()
    try:
        torch.set_num_threads(threads)
        for split, dataset in datasets.items():
            predictions = {"ls": (dataset["h1"] + dataset["h2"]) * .5}
            predictions.update({name: predict(model, dataset, batch_size=batch_size, device=device)
                                for name, model in models.items()})
            summary = summarize_predictions(dataset, predictions, high_snr_db=high_snr_db,
                                            equalizer_tau=equalizer_tau, bootstrap=bootstrap, seed=seed)
            all_rows.extend(summary["summary"])
            all_macros.extend(summary["macro_summary"])
            all_samples.extend(summary["per_sample"])
            if save_predictions:
                with (out / f"{split}_predictions.npz").open("xb") as stream:
                    np.savez_compressed(stream, **predictions)
    finally:
        torch.set_num_threads(original_threads)
    _csv(out / "summary.csv", all_rows)
    _csv(out / "macro_summary.csv", all_macros)
    _csv(out / "high_snr_summary.csv", [r for r in all_rows if r["grouping"] == "high_snr"])
    _csv(out / "profile_summary.csv", [r for r in all_rows if r["grouping"] in ("profile", "profile_snr")])
    _csv(out / "per_sample_errors.csv", all_samples)

    exported, cpp = None, None
    if export_cpp or cpp_check:
        from paper_experiments.export_cpp import export_checkpoint, verify_export
        header = out / "cpp_export" / "receiver_checkpoint_weights.h"
        header.parent.mkdir()
        export_checkpoint(checkpoint, header)
        exported = dict(header=str(header), binding=verify_export(header, checkpoint))
        if cpp_check:
            from paper_experiments.cpp_check import compare_references
            cpp = compare_references(chosen, out / "cpp_check", checkpoint=checkpoint, scale=cpp_scale,
                                     compiler=compiler, batch_size=batch_size, threads=threads, weights=header)
            cpp = dict(passed=cpp["passed"], checks=cpp["checks"], report=str(Path(cpp["output_dir"]) / "report.json"),
                       input_validation=cpp_input, samples=len(chosen["h1"]),
                       sample_selection="deterministic round-robin profile/SNR strata; no error-based selection",
                       sample_ids=np.asarray(chosen["sample_id"]).astype(str).tolist(),
                       scope="same integer inputs: C++ double/float versus independent Python precision; int16 output round/clip, not PER")

    for name, path in (("retained_receiver_v2", baseline_checkpoint), ("tgnb_adapted", checkpoint)):
        if file_sha256(path) != hashes[name]:
            raise RuntimeError("Checkpoint changed during evaluation")
        for audit in provenance[name]["audits"].values():
            identity = audit["identity"]
            if file_sha256(identity["identity_path"]) != identity["identity_sha256"]:
                raise RuntimeError("Checkpoint identity sidecar changed during evaluation")
        for source, digest in provenance[name]["training_artifacts"].items():
            if source != "test_fixture" and file_sha256(source) != digest:
                raise RuntimeError("Checkpoint training evidence changed during evaluation")
    for split, path in (("val", val_path), ("test", test_path)):
        if file_sha256(path) != datasets[split]["metadata"]["file_sha256"]:
            raise RuntimeError("Dataset changed during evaluation")
    train_record = training_contract["training_dataset"]
    if train_record and file_sha256(train_record["path"]) != train_record["sha256"]:
        raise RuntimeError("Training dataset changed during evaluation")
    limitations = [
        "目标为按含噪前端控制决策重放的干净双 LLTF 均值，52 个 legacy 有效子载波；不是 HT 56-tone DATA 通道。",
        "均衡失配 proxy 不包含 DATA 波形、信道随时间变化、解调、译码或 CRC，不能推出 BER/PER 改善。",
        "验证集参与新模型选择，验证结果不是独立泛化证据；测试集排除已记录训练、验证及预训练身份。",
        "保留v2模型保持固定；其在新 receiver 域上的结果是显式域迁移比较，不是旧系统 120 包结果重算。",
        "配对 bootstrap 仅表示物理信道抽样不确定性；这里只有单个旧模型和单个新模型，不表示训练种子波动。",
        "数据只包含能够形成有效 LLTF 输入的捕获；检测失败应由数据集 manifest 单独报告，不能视为成功 PER。",
        "C++ 数值与 int16 接口一致性只验证行为级软件，不证明端到端接收正确性或硬件时序。",
    ]
    text_lines = ["TGn-B接收域模型独立评估", "", *limitations, "", f"高 SNR 阈值：{high_snr_db:g} dB。",
                  f"固定均衡 proxy tau：{equalizer_tau:g}；Gref=conj(Href)/(|Href|²+tau·mean52|Href|²)，均值 |Gref·(Hhat−Href)|²。", "", "独立测试集结果："]
    acceptance = {}
    for split, dataset in datasets.items():
        attempted = dataset["metadata"].get("candidate_count")
        if attempted is not None and (not isinstance(attempted, int) or attempted < len(dataset["h1"])):
            raise ValueError("Dataset candidate count is invalid or smaller than its accepted sample count")
        acceptance[split] = dict(accepted_records=len(dataset["h1"]), attempted_candidates=attempted,
                                 acceptance_fraction=None if attempted is None else len(dataset["h1"]) / attempted,
                                 conditioning="accepted receiver LLTF inputs only; not packet-success coverage")
        if attempted is not None:
            text_lines.append(f"{split}: {len(dataset['h1'])}/{attempted} 候选得到所需有效训练输入；这是输入条件筛选比例，不是成功解码比例。")
    for row in all_rows:
        if row["split"] == "test" and row["grouping"] in ("all", "high_snr"):
            text_lines.append(f"{row['grouping']} / {row['metric']} / {row['method']}: {row['linear_mean_db']:.4f} dB, "
                              f"对 LS 增益 {row['gain_vs_ls_db']:+.4f} dB, 对保留v2模型增益 {row['gain_vs_v2_db']:+.4f} dB, n={row['count']}。")
    (out / "report_zh.txt").write_text("\n".join(text_lines) + "\n", encoding="utf-8")
    manifest = dict(schema_version=1, status="complete", test_fixture=training_contract["test_fixture"], started_utc=started,
                    finished_utc=datetime.now(timezone.utc).isoformat(),
                    evaluation_scope="receiver LLTF CE and channel-equalization mismatch proxy; no DATA/BER/PER simulation",
                    checkpoints=provenance, training_contract=training_contract, input_acceptance=acceptance,
                    method_labels=METHOD_LABELS, baseline_identity=dict(method="retained_receiver_v2", sha256=hashes["retained_receiver_v2"]),
                    tgnb_protocol=training_contract["tgnb_protocol"],
                    datasets={split: dict(path=str(Path(path).resolve()), sha256=file_sha256(path),
                                                               samples=len(datasets[split]["h1"]), metadata=datasets[split]["metadata"])
                                                     for split, path in (("val", val_path), ("test", test_path))},
                    settings=dict(batch_size=batch_size, device=device, threads=threads, bootstrap=bootstrap, seed=seed,
                                  high_snr_db=high_snr_db, equalizer_tau=equalizer_tau,
                                  metric="10log10(mean of per-sample linear errors); exact zeros retained in CSV, -300 dB display floor"),
                    export_cpp=exported, cpp_check=cpp, limitations=limitations,
                    source_sha256={str(p.relative_to(ROOT)): file_sha256(p) for p in
                                   (Path(__file__).resolve(), ROOT / "paper_experiments/models.py", ROOT / "paper_experiments/data.py",
                                    ROOT / "paper_experiments/metrics.py", ROOT / "paper_experiments/evaluate.py")},
                    environment=dict(python=platform.python_version(), numpy=np.__version__, torch=str(torch.__version__)),
                    artifacts_sha256={str(p.relative_to(out)).replace("\\", "/"): file_sha256(p)
                                      for p in sorted(out.rglob("*")) if p.is_file()})
    _json(out / "evaluation_manifest.json", manifest)
    return dict(output_dir=str(out), samples={k: len(v["h1"]) for k, v in datasets.items()},
                methods=list(METHODS), cpp_passed=None if cpp is None else cpp["passed"],
                manifest=str(out / "evaluation_manifest.json"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--val", required=True)
    parser.add_argument("--test", required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--baseline-checkpoint", default=str(BASELINE_CHECKPOINT))
    parser.add_argument("--baseline-sha256", default=BASELINE_SHA256, help="Frozen receiver-v2 binding; other digests accepted only for explicitly artificial fixtures")
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261009)
    parser.add_argument("--high-snr-db", type=float, default=25.)
    parser.add_argument("--equalizer-tau", type=float, default=.05)
    parser.add_argument("--save-predictions", action="store_true")
    parser.add_argument("--export-cpp", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--cpp-check", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--cpp-scale", type=float, default=1.0)
    parser.add_argument("--cpp-max-samples", type=int, default=128, help="0: all; positive: deterministic profile/SNR coverage subset")
    parser.add_argument("--compiler")
    args = vars(parser.parse_args(argv))
    args["val_path"] = args.pop("val")
    args["test_path"] = args.pop("test")
    args["out_dir"] = args.pop("out")
    result = evaluate_tgnb_receiver_model(**args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["cpp_passed"] is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
