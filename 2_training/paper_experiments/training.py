"""Controlled train/validation-only baselines for the paper experiments.

Example: python -m paper_experiments.training --train train.npz --val val.npz
    --out results/paper_binary_seed1 --model binary --epochs 80 --seed 1

Every new run requires a new directory; --resume restores an unfinished run.
No test set is accepted by this CLI.
The default optimizer/loss/budget is shared across models; this trainer does not
claim to reproduce the legacy multi-stage training/EMA schedule.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F
from torch.utils.data import DataLoader, TensorDataset

from .models import (
    ModelConfig, build_model, clamp_binary_weights, initialize_from_checkpoint,
    set_observers_enabled,
)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(value, path):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _atomic_torch_save(value, path):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("wb") as stream:
        torch.save(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _cpu_copy(value):
    if torch.is_tensor(value):
        return value.detach().cpu().clone()
    if isinstance(value, dict):
        return {key: _cpu_copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_cpu_copy(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_cpu_copy(item) for item in value)
    return value


def _rng_state(generator):
    return {"python": random.getstate(), "numpy": np.random.get_state(),
            "torch": torch.get_rng_state(),
            "cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else [],
            "loader_generator": generator.get_state()}


def _restore_rng(state, generator):
    random.setstate(state["python"])
    np.random.set_state(state["numpy"])
    torch.set_rng_state(state["torch"])
    if state["cuda"]:
        if not torch.cuda.is_available() or len(state["cuda"]) != torch.cuda.device_count():
            raise ValueError("resume CUDA RNG device count differs from saved run")
        torch.cuda.set_rng_state_all(state["cuda"])
    generator.set_state(state["loader_generator"])


def _training_config(args):
    # Resume is an invocation mode, not a hyperparameter. Everything else,
    # including device, total epochs, paths, and transfer settings, is immutable.
    result = {key: value for key, value in vars(args).items() if key != "resume"}
    for key in ("train", "val", "out", "pretrained"):
        if result.get(key):
            result[key] = str(Path(result[key]).resolve())
    return result


def _source_hashes():
    folder = Path(__file__).resolve().parent
    return {name: sha256_file(folder / name) for name in ("training.py", "models.py", "data.py")}


def _read_resume(out, config, training_config, provenance):
    if not (out / "last.pt").is_file() or not (out / "run_config.json").is_file():
        raise ValueError("unfinished run has no complete last.pt/run_config.json recovery point")
    saved = torch.load(out / "last.pt", map_location="cpu", weights_only=False)
    if saved.get("resume_format") != 1:
        raise ValueError("unsupported or legacy last.pt resume format")
    run = saved["run_config"]
    if run != json.loads((out / "run_config.json").read_text(encoding="utf-8")):
        raise ValueError("resume run_config.json differs from committed last.pt")
    expected = {"model_config": asdict(config), "training_config": training_config,
                "data": provenance, "source_sha256": _source_hashes(),
                "torch": str(torch.__version__), "numpy": np.__version__,
                "cuda_runtime": torch.version.cuda}
    for key, value in expected.items():
        if run.get(key) != value:
            raise ValueError(f"resume mismatch in {key}; use the exact original data/configuration/environment")
    record = run["data_identity"]
    identity_path = Path(record["path"])
    if identity_path.is_absolute() or ".." in identity_path.parts:
        raise ValueError("resume identity path is unsafe")
    identity_path = out / identity_path
    if not identity_path.is_file() or sha256_file(identity_path) != record["sha256"]:
        raise ValueError("resume data identity hash mismatch")
    completed = saved["epoch"]
    if not isinstance(completed, int) or not 0 <= completed <= training_config["epochs"]:
        raise ValueError("invalid committed resume epoch")
    if len(saved["history"]) != completed or any(row["epoch"] != i + 1 for i, row in enumerate(saved["history"])):
        raise ValueError("resume epoch/history mismatch")
    if completed and (saved["best_checkpoint"] is None or saved["best_linear_nmse"] != min(row["mean_linear_nmse"] for row in saved["history"])):
        raise ValueError("resume best/history mismatch")
    return saved


def validate_training_splits(train, val):
    """Reject test data and identity overlap before allocating an output folder."""
    from .data import assert_disjoint
    for name, dataset, accepted in (
        ("train", train, {"train"}), ("validation", val, {"val", "validation"})
    ):
        metadata = dataset.get("metadata", {})
        split = metadata.get("split")
        if split not in accepted:
            raise ValueError(f"{name} dataset metadata.split must be {sorted(accepted)}, got {split!r}")
        count = len(dataset["h1"])
        if count == 0:
            raise ValueError(f"{name} dataset is empty")
        ids = np.asarray(dataset["channel_id"]).astype(str)
        samples = np.asarray(dataset["sample_id"]).astype(str)
        if ids.shape != (count,) or samples.shape != (count,):
            raise ValueError(f"{name} dataset identity arrays have incorrect length")
        if np.any(ids == "") or np.any(samples == ""):
            raise ValueError(f"{name} dataset has empty identities")
        if len(set(samples)) != count:
            raise ValueError(f"{name} dataset has duplicate sample IDs")
    shared_channels = set(np.asarray(train["channel_id"]).astype(str)) & set(np.asarray(val["channel_id"]).astype(str))
    shared_samples = set(np.asarray(train["sample_id"]).astype(str)) & set(np.asarray(val["sample_id"]).astype(str))
    if shared_channels or shared_samples:
        raise ValueError(f"train/validation overlap: {len(shared_channels)} channel IDs, {len(shared_samples)} sample IDs")
    assert_disjoint(train, val)
    if not np.array_equal(train["mask"], val["mask"]):
        raise ValueError("train/validation tone masks differ")
    for key in ("reference_plane", "target_definition", "snr_definition"):
        train_value = train.get("metadata", {}).get(key)
        val_value = val.get("metadata", {}).get(key)
        # Missing historical/mock metadata remains explicitly unknown. Present
        # definitions must agree so validation selects within the declared task.
        if train_value is not None and val_value is not None and train_value != val_value:
            raise ValueError(f"train/validation domain mismatch in {key}: {train_value!r} != {val_value!r}")


def _provenance(path):
    path = Path(path).resolve()
    result = {"path": str(path), "sha256": sha256_file(path)}
    candidates = [path.with_suffix(".manifest.json"), path.with_suffix(".json"), path.parent / "manifest.json"]
    result["manifests"] = {
        str(item): sha256_file(item) for item in candidates if item.is_file() and item != path
    }
    return result


def _dataset_tensors(dataset):
    from .data import normalize_observations
    x, y, _ = normalize_observations(dataset)
    return TensorDataset(torch.from_numpy(x), torch.from_numpy(y), torch.as_tensor(dataset["snr_db"], dtype=torch.float32))


def _identities(train, val, pretrained_path=None, pretrained_checkpoint=None):
    """Compact identity artifact, including auditable upstream exposure if known."""
    identity = {}
    for split, dataset in (("train", train), ("val", val)):
        for key in ("channel_id", "channel_fingerprint"):
            if key in dataset:
                identity[f"{split}_{key}"] = np.unique(np.asarray(dataset[key]).astype(str))
    audit = "not_applicable"
    if pretrained_path:
        audit = "unknown"
        upstream = (pretrained_checkpoint or {}).get("run_config", {})
        record = upstream.get("data_identity")
        if record:
            relative = Path(record["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("pretrained identity path must be relative within its experiment directory")
            source = Path(pretrained_path).resolve().parent / relative
            if not source.is_file() or sha256_file(source) != record.get("sha256"):
                raise ValueError("pretrained identity file missing or hash mismatch")
            with np.load(source, allow_pickle=False) as saved:
                for key in ("channel_id", "channel_fingerprint"):
                    arrays = [saved[name].astype(str) for name in saved.files if name.endswith("_" + key)]
                    if arrays:
                        identity[f"pretrained_{key}"] = np.unique(np.concatenate(arrays))
                    # Exposure as upstream training data invalidates current validation.
                    fit_arrays = [saved[name].astype(str) for name in saved.files
                                  if name.endswith("_" + key) and not name.startswith("val_")]
                    if key in val and fit_arrays and np.intersect1d(np.concatenate(fit_arrays), val[key]).size:
                        raise ValueError(f"current validation overlaps pretrained training {key}")
            audit = "identities_recorded" if upstream.get("pretraining_overlap_audit") != "unknown" else "unknown"
    return identity, audit


@torch.inference_mode()
def validation_metrics(model, loader, mask, device, non_blocking=False):
    model.eval()
    ratios = []
    for x, y, snr in loader:
        x, y, snr = (value.to(device, non_blocking=non_blocking) for value in (x, y, snr))
        prediction = model(x, snr)
        numerator = ((prediction - y).double()[:, :, mask] ** 2).sum((1, 2))
        denominator = (y.double()[:, :, mask] ** 2).sum((1, 2))
        if torch.any(denominator <= 0):
            raise ValueError("validation contains zero-energy targets")
        ratio = numerator / denominator
        if not torch.isfinite(ratio).all():
            raise FloatingPointError("non-finite validation NMSE")
        ratios.append(ratio.cpu())
    values = torch.cat(ratios)
    # Selection uses the predeclared linear mean, not mean of per-sample dB.
    mean_ratio = float(values.mean())
    return {
        "mean_linear_nmse": mean_ratio,
        "linear_mean_nmse_db": float(10 * np.log10(max(mean_ratio, np.finfo(float).tiny))),
        "mean_sample_nmse_db": float((10 * torch.log10(values.clamp_min(1e-300))).mean()),
        "samples": len(values),
    }


def train(args):
    from .data import load_dataset
    if args.epochs < 1 or args.batch_size < 1 or args.lr <= 0 or args.threads < 1:
        raise ValueError("epochs, batch size, learning rate, and threads must be positive")
    if args.freeze_observers_after is not None and args.freeze_observers_after < 1:
        raise ValueError("freeze-observers-after must be >= 1 (completed training epochs)")
    out = Path(args.out).resolve()
    if out.exists() and not args.resume:
        raise FileExistsError(f"output directory already exists: {out}; --resume is required for an unfinished run")
    if args.resume and not out.is_dir():
        raise FileNotFoundError(f"--resume requires an existing experiment directory: {out}")
    if args.resume and (out / "summary.json").exists():
        raise FileExistsError(f"a finalized run cannot be resumed or overwritten: {out}")
    train_data, val_data = load_dataset(args.train), load_dataset(args.val)
    validate_training_splits(train_data, val_data)
    config = ModelConfig(
        model=args.model, gate="none" if args.model == "optcomnet" else args.gate,
        channels=args.channels, blocks=args.blocks, dilation=args.dilation,
        uniform_dilation=args.uniform_dilation, padding=args.padding,
        fixed_gate=args.fixed_gate, mlp_width=args.mlp_width, mlp_depth=args.mlp_depth,
    )
    training_config = _training_config(args)
    provenance = {"train": _provenance(args.train), "validation": _provenance(args.val)}
    if args.pretrained:
        provenance["pretrained"] = _provenance(args.pretrained)
    # All immutable checks precede any mutation of the existing run.
    saved = _read_resume(out, config, training_config, provenance) if args.resume else None
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
    device = torch.device(args.device)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but unavailable")
    model = build_model(config)
    pretrained_checkpoint = None
    if args.pretrained and saved is None:
        pretrained_checkpoint = initialize_from_checkpoint(model, args.pretrained)
    model.to(device)
    mask = torch.as_tensor(train_data["mask"], dtype=torch.bool, device=device)
    generator = torch.Generator().manual_seed(args.seed)
    loader = DataLoader(_dataset_tensors(train_data), batch_size=args.batch_size, shuffle=True,
                        generator=generator, num_workers=0, drop_last=False, pin_memory=args.pin_memory)
    val_loader = DataLoader(_dataset_tensors(val_data), batch_size=args.batch_size, shuffle=False,
                            num_workers=0, pin_memory=args.pin_memory)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=min(args.lr, 1e-5))
    if saved is None:
        identities, pretraining_audit = _identities(train_data, val_data, args.pretrained, pretrained_checkpoint)
        run = {
            "model_config": asdict(config), "training_config": training_config, "data": provenance,
            "selection_metric": "validation linear mean NMSE; 52 tones; no test data",
            "loss": "masked normalized MSE", "optimizer": "Adam", "scheduler": "cosine",
            "precision": "FP32 training, W8A8 fake quantization only for int8 convolutions",
            "initialization": "pretrained" if args.pretrained else "from_scratch",
            "pretraining_overlap_audit": pretraining_audit,
            "training_domain": {key: train_data.get("metadata", {}).get(key)
                                for key in ("reference_plane", "target_definition", "snr_definition")},
            "training_recipe_note": "shared new baseline budget; not legacy EMA/multistage reproduction",
            "optcomnet_note": "52-tone LS residual MLP adaptation, not exact published reproduction" if args.model == "optcomnet" else None,
            "torch": str(torch.__version__), "numpy": np.__version__, "device": str(device),
            "cuda_runtime": torch.version.cuda, "source_sha256": _source_hashes(),
            "timing_definition": "completed epoch training+validation wall seconds; excludes setup, checkpoint IO, offline time, and discarded partial epochs",
            "pause_behavior": "At epoch boundaries, pause while PAPER_TRAINING_PAUSE_FILE (or out/PAUSE_REQUESTED by default) exists; remove it before --resume. CLI exit code 75 means paused.",
        }
        # Exclusive creation protects all existing experiments and old weights.
        out.mkdir(parents=True, exist_ok=False)
        identity_path = out / "data_identity.npz"
        with identity_path.open("xb") as stream:
            np.savez_compressed(stream, **identities)
        run["data_identity"] = {"path": identity_path.name, "sha256": sha256_file(identity_path)}
        _atomic_json(run, out / "run_config.json")
        _atomic_json(asdict(config), out / "model_config.json")
        best, history, completed, elapsed = float("inf"), [], 0, 0.0
        best_checkpoint, started_at = None, _utc_now()
    else:
        run = saved["run_config"]
        model.load_state_dict(saved["sd"], strict=True)
        optimizer.load_state_dict(saved["optimizer"])
        scheduler.load_state_dict(saved["scheduler"])
        best, history, completed = saved["best_linear_nmse"], saved["history"], saved["epoch"]
        elapsed, started_at = saved["elapsed_seconds"], saved["started_at"]
        best_checkpoint = saved["best_checkpoint"]
        _restore_rng(saved["rng"], generator)
        # last.pt is the epoch transaction. Repair secondary artifacts if the
        # previous process died between its commit and best/history publication.
        if best_checkpoint is not None:
            _atomic_torch_save(best_checkpoint, out / "best.pt")
        _atomic_json(history, out / "history.json")

    def snapshot():
        return {"resume_format": 1, "sd": _cpu_copy(model.state_dict()),
                "model_config": asdict(config), "run_config": run,
                "optimizer": _cpu_copy(optimizer.state_dict()), "scheduler": scheduler.state_dict(),
                "rng": _rng_state(generator), "epoch": completed, "epoch_numbering": "completed_epochs",
                "history": history, "best_linear_nmse": best, "best_checkpoint": best_checkpoint,
                "elapsed_seconds": elapsed, "started_at": started_at}

    if saved is None:
        # Epoch zero also permits a restart after an interruption in epoch one.
        _atomic_torch_save(snapshot(), out / "last.pt")
        _atomic_json(history, out / "history.json")
    progress = {"status": "running", "current_epoch": min(completed + 1, args.epochs),
                "completed_epochs": completed, "total_epochs": args.epochs,
                "elapsed_seconds": elapsed,
                "eta_seconds": elapsed / completed * (args.epochs - completed) if completed else None,
                "epoch_started_at": None, "started_at": started_at}

    def publish_progress(**updates):
        progress.update(updates)
        progress["updated_at"] = _utc_now()
        _atomic_json(progress, out / "progress.json")

    def requested_pause():
        # The control path is an operational setting, never a training input or
        # immutable hyperparameter. A persistent request also prevents replay.
        control = Path(os.environ.get("PAPER_TRAINING_PAUSE_FILE") or out / "PAUSE_REQUESTED").resolve()
        if completed >= args.epochs or not control.exists():
            return None
        result = {"status": "paused", "completed_epochs": completed, "total_epochs": args.epochs,
                  "elapsed_seconds": elapsed, "pause_file": str(control),
                  "recovery_checkpoint": str(out / "last.pt"),
                  "best_linear_nmse": best if best_checkpoint is not None else None}
        publish_progress(status="paused", current_epoch=max(1, completed), completed_epochs=completed,
                         elapsed_seconds=elapsed, pause_file=str(control),
                         recovery="Remove the pause control file, then repeat the original command with --resume")
        print(json.dumps(result), flush=True)
        return result

    publish_progress()
    epoch_start = None
    try:
        for epoch in range(completed, args.epochs):
            paused = requested_pause()
            if paused is not None:
                return paused
            epoch_start = time.perf_counter()
            last_progress = epoch_start
            publish_progress(current_epoch=epoch + 1, completed_epochs=completed,
                             epoch_started_at=_utc_now(), batches_completed=0, total_batches=len(loader))
            model.train()
            if args.freeze_observers_after is not None and epoch >= args.freeze_observers_after:
                set_observers_enabled(model, False)
            loss_sum, seen = 0.0, 0
            for batch_index, (x, y, snr) in enumerate(loader, start=1):
                x, y, snr = (value.to(device, non_blocking=args.non_blocking) for value in (x, y, snr))
                prediction = model(x, snr)
                loss = F.mse_loss(prediction[:, :, mask], y[:, :, mask])
                if not torch.isfinite(loss):
                    raise FloatingPointError("non-finite training loss")
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                optimizer.step()
                clamp_binary_weights(model)
                loss_sum += float(loss.detach()) * len(x)
                seen += len(x)
                now = time.perf_counter()
                if now - last_progress >= 10:
                    partial = now - epoch_start
                    average_epoch = elapsed / completed if completed else partial / batch_index * len(loader)
                    publish_progress(batches_completed=batch_index, elapsed_seconds=elapsed + partial,
                                     eta_seconds=max(0.0, average_epoch * (args.epochs - completed) - partial))
                    last_progress = now
            scheduler.step()
            metrics = validation_metrics(model, val_loader, mask, device, args.non_blocking)
            epoch_seconds = time.perf_counter() - epoch_start
            elapsed += epoch_seconds
            epoch_start = None  # Already accounted for, even if a later disk write fails.
            completed = epoch + 1
            row = {"epoch": completed, "training_loss": loss_sum / seen, **metrics,
                   "epoch_seconds": epoch_seconds, "elapsed_seconds": elapsed,
                   "eta_seconds": elapsed / completed * (args.epochs - completed)}
            history.append(row)
            improved = metrics["mean_linear_nmse"] < best
            if improved:
                best = metrics["mean_linear_nmse"]
                best_checkpoint = {"sd": _cpu_copy(model.state_dict()),
                                   "model_config": asdict(config), "epoch": completed,
                                   "epoch_numbering": "one_based", "validation": metrics, "run_config": run}
            # Commit the full state first, so best/history can always be rebuilt.
            _atomic_torch_save(snapshot(), out / "last.pt")
            if improved:
                _atomic_torch_save(best_checkpoint, out / "best.pt")
            _atomic_json(history, out / "history.json")
            publish_progress(completed_epochs=completed, batches_completed=len(loader),
                             elapsed_seconds=elapsed, eta_seconds=row["eta_seconds"])
            epoch_start = None
            print(json.dumps(row), flush=True)
            paused = requested_pause()
            if paused is not None:
                return paused
        result = {"status": "completed", "epochs": args.epochs, "best_linear_nmse": best,
                  "checkpoint": str(out / "best.pt"), "checkpoint_sha256": sha256_file(out / "best.pt"),
                  "elapsed_seconds": elapsed, "started_at": started_at, "finished_at": _utc_now(),
                  "timing_definition": run["timing_definition"]}
        publish_progress(status="completed", current_epoch=args.epochs, completed_epochs=args.epochs,
                         elapsed_seconds=elapsed, eta_seconds=0.0, finished_at=result["finished_at"])
        _atomic_json(result, out / "summary.json")
        return result
    except BaseException as error:
        try:
            publish_progress(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                             elapsed_seconds=elapsed + (time.perf_counter() - epoch_start if epoch_start else 0.0),
                             error=f"{type(error).__name__}: {error}",
                             recovery="--resume replays any uncommitted epoch from last.pt")
        except OSError:
            pass
        raise


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--train", required=True)
    result.add_argument("--val", required=True)
    result.add_argument("--out", required=True, help="new output directory, or the original directory with --resume")
    result.add_argument("--resume", action="store_true", help="restore an unfinished run with exactly the original configuration")
    result.add_argument("--model", choices=["binary", "fp32", "int8", "optcomnet"], default="binary")
    result.add_argument("--gate", choices=["pc", "l2", "fixed", "none", "oracle"], default="pc")
    result.add_argument("--epochs", type=int, default=80)
    result.add_argument("--batch-size", type=int, default=128)
    result.add_argument("--seed", type=int, default=1)
    result.add_argument("--device", default="cpu")
    result.add_argument("--pretrained")
    result.add_argument("--lr", type=float, default=5e-4)
    result.add_argument("--threads", type=int, default=2)
    result.add_argument("--pin-memory", action=argparse.BooleanOptionalAction, default=False,
                        help="explicitly enable pinned host buffers; original default is disabled")
    result.add_argument("--non-blocking", action=argparse.BooleanOptionalAction, default=False,
                        help="explicitly request asynchronous device transfers; default is disabled")
    result.add_argument("--channels", type=int, default=64)
    result.add_argument("--blocks", type=int, default=7)
    result.add_argument("--dilation", choices=["mixed", "uniform"], default="mixed")
    result.add_argument("--uniform-dilation", type=int, default=1)
    result.add_argument("--padding", choices=["circular", "zeros"], default="circular")
    result.add_argument("--fixed-gate", type=float, default=0.5)
    result.add_argument("--mlp-width", type=int, default=128)
    result.add_argument("--mlp-depth", type=int, default=2)
    result.add_argument("--freeze-observers-after", type=int, default=None,
                        help="freeze QAT ranges after this many completed training epochs")
    return result


def main(argv=None):
    return train(parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(75 if main().get("status") == "paused" else 0)
