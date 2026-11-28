"""Warm-start receiver-domain fine-tuning without changing the frozen trainer.

The equalization term is a regularized reference-channel sensitivity proxy, not
BER, PER, or an implementation of the receiver equalizer. Only train/validation
data are accepted. A completed run always remains a separately named candidate.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import random
import time

import numpy as np
import torch
from torch.utils.data import DataLoader, TensorDataset

from .data import load_dataset, normalize_observations
from .export_cpp import require_supported
from .models import clamp_binary_weights, load_checkpoint
from .training import (
    _atomic_json, _atomic_torch_save, _cpu_copy, _identities, _provenance,
    _restore_rng, _rng_state, _utc_now, sha256_file, validate_training_splits,
)

DOMAIN_KEYS = ("reference_plane", "target_definition", "snr_definition")
PROTOCOL_KEYS = ("cpp_scale", "units", "input_quantization", "sampling_rate_hz",
                 "added_cfo_hz", "added_phase_noise", "added_iq_imbalance", "max_delay",
                 "delay_scale", "receiver_reset_samples", "frontend_samples", "fft_win_shift",
                 "min_plateau", "normalization", "label_adc_quantized", "label_control_source",
                 "training_window_rule", "source_hashes")
RESUME_FORMAT = "receiver_training_v1"


def source_hashes():
    folder = Path(__file__).resolve().parent
    return {name: sha256_file(folder / name) for name in (
        "receiver_training.py", "training.py", "models.py", "data.py", "export_cpp.py",
    )}


def loss_vectors(prediction, target, inputs, snr_db, mask, *, eq_tau=0.05,
                 high_snr_db=25.0, residual_factor=2.0):
    """Return one loss value per observation, using normalized complex channels.

    P=mean_k |Href|^2, e=Hpred-Href, b=(H1+H2)/2. Terms are
    mean|e|^2/P; mean |conj(Href)*e/(|Href|^2+tau*P)|^2;
    1[SNR>=threshold]*relu(mean|Hpred-b|^2-kappa^2*mean|Href-b|^2)/P.
    The final term allows the oracle-sized correction even at high SNR.
    The reference and training SNR labels are never inference inputs.
    """
    if eq_tau <= 0 or residual_factor < 1:
        raise ValueError("eq_tau must be positive and residual_factor >= 1")
    pred, truth = prediction[:, :, mask], target[:, :, mask]
    tone_power = truth.square().sum(1)
    power = tone_power.mean(1)
    if torch.any(power <= 0) or not torch.isfinite(power).all():
        raise ValueError("loss requires finite positive target energy")
    error = (pred - truth).square().sum(1)
    nmse = error.mean(1) / power
    # |conj(Href)*e|^2 = |Href|^2*|e|^2; no division by Hpred.
    eq_proxy = (tone_power * error / (tone_power + eq_tau * power[:, None]).square()).mean(1)
    base = torch.stack(((inputs[:, 0] + inputs[:, 2]) * 0.5,
                        (inputs[:, 1] + inputs[:, 3]) * 0.5), dim=1)[:, :, mask]
    correction = (pred - base).square().sum(1).mean(1)
    needed = (truth - base).square().sum(1).mean(1)
    excess = torch.relu(correction - residual_factor ** 2 * needed) / power
    excess = excess * (snr_db >= high_snr_db).to(excess.dtype)
    return {"nmse": nmse, "equalization_proxy": eq_proxy, "excess_residual": excess}


def receiver_loss(prediction, target, inputs, snr_db, mask, *, eq_weight=0.1,
                  stable_weight=0.05, eq_tau=0.05, high_snr_db=25.0, residual_factor=2.0):
    if eq_weight < 0 or stable_weight < 0:
        raise ValueError("loss weights must be nonnegative")
    values = loss_vectors(prediction, target, inputs, snr_db, mask, eq_tau=eq_tau,
                         high_snr_db=high_snr_db, residual_factor=residual_factor)
    parts = {key: value.mean() for key, value in values.items()}
    loss = parts["nmse"] + eq_weight * parts["equalization_proxy"] + stable_weight * parts["excess_residual"]
    return loss, parts


def _loss_options(args):
    return {key: getattr(args, key) for key in (
        "eq_weight", "stable_weight", "eq_tau", "high_snr_db", "residual_factor",
    )}


def _tensors(data):
    x, y, _ = normalize_observations(data)
    return TensorDataset(torch.from_numpy(x), torch.from_numpy(y),
                         torch.as_tensor(data["snr_db"], dtype=torch.float32), torch.arange(len(x)))


@torch.inference_mode()
def validation_metrics(model, loader, dataset, mask, device, args):
    model.eval()
    collected = {key: np.empty(len(dataset["h1"]), np.float64)
                 for key in ("nmse", "equalization_proxy", "excess_residual")}
    seen = np.zeros(len(dataset["h1"]), bool)
    for x, y, snr, index in loader:
        x, y, snr = (v.to(device, non_blocking=args.non_blocking) for v in (x, y, snr))
        prediction = model(x)  # PC gate derives its feature from observations.
        values = loss_vectors(prediction.double(), y.double(), x.double(), snr, mask,
                              eq_tau=args.eq_tau, high_snr_db=args.high_snr_db,
                              residual_factor=args.residual_factor)
        positions = index.numpy()
        if seen[positions].any():
            raise ValueError("duplicate validation observation")
        seen[positions] = True
        for key, value in values.items():
            if not torch.isfinite(value).all():
                raise FloatingPointError(f"non-finite validation {key}")
            collected[key][positions] = value.cpu().numpy()
    if not seen.all():
        raise ValueError("validation loader did not cover every observation")

    def summarize(select):
        count = int(np.count_nonzero(select))
        if not count:
            return None
        means = {key: float(values[select].mean()) for key, values in collected.items()}
        return {"samples": count, "mean_linear_nmse": means["nmse"],
                "linear_mean_nmse_db": 10 * math.log10(max(means["nmse"], np.finfo(float).tiny)),
                "equalization_proxy": means["equalization_proxy"],
                "excess_residual": means["excess_residual"]}

    snrs = np.asarray(dataset["snr_db"])
    profiles = np.asarray(dataset["profile"]).astype(str)
    result = summarize(np.ones(len(snrs), bool))
    result["by_snr"] = {f"{float(level):g}": summarize(snrs == level) for level in np.unique(snrs)}
    result["by_profile"] = {profile: summarize(profiles == profile) for profile in np.unique(profiles)}
    result["high_snr"] = summarize(snrs >= args.high_snr_db)
    result["high_snr_threshold_db"] = args.high_snr_db
    return result


def _configuration(args):
    values = {key: value for key, value in vars(args).items() if key != "resume"}
    for key in ("train", "val", "pretrained", "out"):
        values[key] = str(Path(values[key]).resolve())
    return values


def _validate_args(args):
    if args.epochs < 1 or args.batch_size < 1 or args.threads < 1:
        raise ValueError("epochs, batch size and threads must be positive")
    numeric = [args.lr, args.eq_weight, args.stable_weight, args.eq_tau,
               args.high_snr_db, args.residual_factor]
    if not all(math.isfinite(value) for value in numeric):
        raise ValueError("non-finite training configuration")
    if args.lr <= 0 or args.eq_weight < 0 or args.stable_weight < 0 or args.eq_tau <= 0 or args.residual_factor < 1:
        raise ValueError("invalid learning-rate or loss configuration")


def _read_resume(out, expected):
    if not (out / "last.pt").is_file() or not (out / "run_config.json").is_file():
        raise ValueError("unfinished run has no committed last.pt/run_config.json")
    saved = torch.load(out / "last.pt", map_location="cpu", weights_only=False)
    if saved.get("resume_format") != RESUME_FORMAT:
        raise ValueError("unsupported receiver resume format")
    run = saved["run_config"]
    if run != json.loads((out / "run_config.json").read_text(encoding="utf-8")):
        raise ValueError("run_config differs from the committed transaction")
    for key, value in expected.items():
        if run.get(key) != value:
            raise ValueError(f"resume mismatch in {key}")
    identity = run["data_identity"]
    relative = Path(identity["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("unsafe data identity path")
    if not (out / relative).is_file() or sha256_file(out / relative) != identity["sha256"]:
        raise ValueError("data identity hash mismatch")
    epoch = saved["epoch"]
    if type(epoch) is not int or not 0 <= epoch <= expected["training_config"]["epochs"]:
        raise ValueError("invalid committed epoch")
    history = saved["history"]
    if len(history) != epoch or [row["epoch"] for row in history] != list(range(1, epoch + 1)):
        raise ValueError("history/epoch mismatch")
    if epoch:
        best_row = min(history, key=lambda row: row["validation"]["mean_linear_nmse"])
        if (saved["best_checkpoint"] is None or saved["best_checkpoint"]["epoch"] != best_row["epoch"] or
                saved["best_linear_nmse"] != best_row["validation"]["mean_linear_nmse"]):
            raise ValueError("best/history mismatch")
    elif saved["best_checkpoint"] is not None:
        raise ValueError("epoch zero may not be selected as the new best checkpoint")
    return saved


def _comparison(baseline, best):
    overall = best["mean_linear_nmse"] < baseline["mean_linear_nmse"]
    eq = best["equalization_proxy"] <= baseline["equalization_proxy"]
    high = None if baseline["high_snr"] is None else (
        best["high_snr"]["mean_linear_nmse"] <= baseline["high_snr"]["mean_linear_nmse"])
    return {"mean_nmse_improved": overall, "equalization_proxy_not_worse": eq,
            "high_snr_nmse_not_worse": high,
            "all_available_validation_checks_pass": overall and eq and high is not False,
            "scope": "Validation only; no BER/PER improvement or old-weight replacement is claimed."}


def train(args):
    _validate_args(args)
    out = Path(args.out).resolve()
    if out.exists() and not args.resume:
        raise FileExistsError(f"new output directory required: {out}")
    if args.resume and (not out.is_dir() or (out / "summary.json").exists()):
        raise ValueError("resume requires an unfinished existing run")
    train_data, val_data = load_dataset(args.train), load_dataset(args.val)
    validate_training_splits(train_data, val_data)
    for key in DOMAIN_KEYS:
        if not train_data["metadata"].get(key) or train_data["metadata"].get(key) != val_data["metadata"].get(key):
            raise ValueError(f"receiver train/validation require equal, declared {key}")
    for key in PROTOCOL_KEYS:
        if train_data["metadata"].get(key) != val_data["metadata"].get(key):
            raise ValueError(f"receiver train/validation protocol mismatch in {key}")
    # This loads only the independently supplied trusted checkpoint on CPU.
    model, config, pretrained = load_checkpoint(args.pretrained, device="cpu")
    require_supported(config)
    provenance = {"train": _provenance(args.train), "validation": _provenance(args.val),
                  "pretrained": _provenance(args.pretrained)}
    expected = {"model_config": asdict(config), "training_config": _configuration(args),
                "data": provenance, "source_sha256": source_hashes(),
                "dataset_metadata": {"train": train_data["metadata"], "validation": val_data["metadata"]},
                "torch": str(torch.__version__), "numpy": np.__version__, "cuda_runtime": torch.version.cuda}
    saved = _read_resume(out, expected) if args.resume else None
    identities, overlap_audit = _identities(train_data, val_data, args.pretrained, pretrained)
    for split, dataset in (("train", train_data), ("val", val_data)):
        identities[f"{split}_sample_id"] = np.unique(np.asarray(dataset["sample_id"]).astype(str))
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
    model.to(device)
    mask = torch.as_tensor(train_data["mask"], dtype=torch.bool, device=device)
    generator = torch.Generator().manual_seed(args.seed)
    loader = DataLoader(_tensors(train_data), batch_size=args.batch_size, shuffle=True,
                        generator=generator, num_workers=0, drop_last=False, pin_memory=args.pin_memory)
    val_loader = DataLoader(_tensors(val_data), batch_size=args.batch_size, shuffle=False,
                            num_workers=0, pin_memory=args.pin_memory)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs,
                                                          eta_min=min(args.lr, 1e-6))
    if saved is None:
        baseline_started = time.perf_counter()
        baseline = validation_metrics(model, val_loader, val_data, mask, device, args)
        baseline_seconds = time.perf_counter() - baseline_started
        run = dict(expected, initialization="warm_start_same_architecture", pretraining_overlap_audit=overlap_audit,
                   selection_metric="minimum validation sample-linear-mean NMSE, epochs >= 1 only",
                   loss={"formula": "mean(sample NMSE)+eq_weight*mean(regularized reference equalization proxy)+stable_weight*mean(high-SNR excess residual)",
                         "parameters": _loss_options(args), "equalization_is_proxy_not_BER": True},
                   optimizer="Adam", scheduler="cosine", training_domain={key: train_data["metadata"][key] for key in DOMAIN_KEYS},
                   pause_behavior="Epoch-boundary PAPER_TRAINING_PAUSE_FILE or out/PAUSE_REQUESTED; persistent marker blocks resume; CLI exit75",
                   timing_definition="committed train+validation epoch wall seconds; excludes setup, baseline validation, checkpoint IO and discarded partial epochs",
                   original_weights_replaced=False)
        out.mkdir(parents=True, exist_ok=False)
        with (out / "data_identity.npz").open("xb") as stream:
            np.savez_compressed(stream, **identities)
        run["data_identity"] = {"path": "data_identity.npz", "sha256": sha256_file(out / "data_identity.npz")}
        _atomic_json(run, out / "run_config.json")
        _atomic_json(asdict(config), out / "model_config.json")
        history, completed, best = [], 0, float("inf")
        best_checkpoint, elapsed, started_at = None, 0.0, _utc_now()
    else:
        run, baseline, baseline_seconds = saved["run_config"], saved["baseline_validation"], saved["baseline_seconds"]
        model.load_state_dict(saved["sd"], strict=True)
        optimizer.load_state_dict(saved["optimizer"])
        scheduler.load_state_dict(saved["scheduler"])
        history, completed, best = saved["history"], saved["epoch"], saved["best_linear_nmse"]
        best_checkpoint, elapsed, started_at = saved["best_checkpoint"], saved["elapsed_seconds"], saved["started_at"]
        _restore_rng(saved["rng"], generator)

    def snapshot():
        return {"resume_format": RESUME_FORMAT, "sd": _cpu_copy(model.state_dict()),
                "model_config": asdict(config), "run_config": run, "epoch": completed,
                "optimizer": _cpu_copy(optimizer.state_dict()), "scheduler": scheduler.state_dict(),
                "rng": _rng_state(generator), "history": history, "best_linear_nmse": best,
                "best_checkpoint": best_checkpoint, "baseline_validation": baseline,
                "baseline_seconds": baseline_seconds, "elapsed_seconds": elapsed, "started_at": started_at}

    if saved is None:
        _atomic_torch_save(snapshot(), out / "last.pt")
    # Repair all secondary publications from the committed transaction on resume.
    if best_checkpoint is not None:
        _atomic_torch_save(best_checkpoint, out / "best.pt")
    _atomic_json(history, out / "history.json")
    _atomic_json({"epoch": 0, "validation": baseline, "seconds": baseline_seconds,
                  "checkpoint_sha256": provenance["pretrained"]["sha256"]}, out / "baseline_validation.json")
    progress = {"status": "running", "current_epoch": min(completed + 1, args.epochs),
                "completed_epochs": completed, "total_epochs": args.epochs, "elapsed_seconds": elapsed,
                "eta_seconds": elapsed / completed * (args.epochs - completed) if completed else None,
                "epoch_started_at": None, "started_at": started_at}

    def publish(**updates):
        progress.update(updates)
        progress["updated_at"] = _utc_now()
        _atomic_json(progress, out / "progress.json")

    def paused():
        marker = Path(os.environ.get("PAPER_TRAINING_PAUSE_FILE") or out / "PAUSE_REQUESTED").resolve()
        if completed >= args.epochs or not marker.exists():
            return None
        result = {"status": "paused", "completed_epochs": completed, "total_epochs": args.epochs,
                  "elapsed_seconds": elapsed, "pause_file": str(marker), "recovery_checkpoint": str(out / "last.pt")}
        publish(**result)
        return result

    publish()
    epoch_start = None
    try:
        for epoch in range(completed, args.epochs):
            stop = paused()
            if stop is not None:
                return stop
            epoch_start = time.perf_counter()
            last_progress = epoch_start
            publish(current_epoch=epoch + 1, completed_epochs=completed, epoch_started_at=_utc_now(),
                    batches_completed=0, total_batches=len(loader))
            model.train()
            accumulated = {key: 0.0 for key in ("loss", "nmse", "equalization_proxy", "excess_residual")}
            seen = 0
            for batch, (x, y, snr, _) in enumerate(loader, 1):
                x, y, snr = (v.to(device, non_blocking=args.non_blocking) for v in (x, y, snr))
                prediction = model(x)
                loss, components = receiver_loss(prediction, y, x, snr, mask, **_loss_options(args))
                if not torch.isfinite(loss):
                    raise FloatingPointError("non-finite receiver training loss")
                optimizer.zero_grad(set_to_none=True)
                loss.backward()
                optimizer.step()
                clamp_binary_weights(model)
                for key, value in dict(components, loss=loss).items():
                    accumulated[key] += float(value.detach()) * len(x)
                seen += len(x)
                now = time.perf_counter()
                if now - last_progress >= 10:
                    partial = now - epoch_start
                    estimate = elapsed / completed if completed else partial / batch * len(loader)
                    publish(batches_completed=batch, elapsed_seconds=elapsed + partial,
                            eta_seconds=max(0.0, estimate * (args.epochs - completed) - partial))
                    last_progress = now
            scheduler.step()
            metrics = validation_metrics(model, val_loader, val_data, mask, device, args)
            seconds = time.perf_counter() - epoch_start
            elapsed += seconds
            epoch_start = None
            completed = epoch + 1
            row = {"epoch": completed, "training": {key: value / seen for key, value in accumulated.items()},
                   "validation": metrics, "epoch_seconds": seconds, "elapsed_seconds": elapsed,
                   "eta_seconds": elapsed / completed * (args.epochs - completed)}
            history.append(row)
            improved = metrics["mean_linear_nmse"] < best
            if improved:
                best = metrics["mean_linear_nmse"]
                best_checkpoint = {"sd": _cpu_copy(model.state_dict()), "model_config": asdict(config),
                                   "run_config": run, "epoch": completed, "epoch_numbering": "one_based",
                                   "validation": metrics, "baseline_validation": baseline,
                                   "validation_comparison": _comparison(baseline, metrics)}
            _atomic_torch_save(snapshot(), out / "last.pt")
            if improved:
                _atomic_torch_save(best_checkpoint, out / "best.pt")
            _atomic_json(history, out / "history.json")
            publish(completed_epochs=completed, batches_completed=len(loader), elapsed_seconds=elapsed,
                    eta_seconds=row["eta_seconds"])
            print(json.dumps(row), flush=True)
            stop = paused()
            if stop is not None:
                return stop
        comparison = _comparison(baseline, best_checkpoint["validation"])
        result = {"status": "completed", "epochs": args.epochs, "best_epoch": best_checkpoint["epoch"],
                  "best_linear_nmse": best, "best_validation": best_checkpoint["validation"],
                  "baseline_validation": baseline, "validation_comparison": comparison,
                  "model_disposition": "candidate_validation_improved" if comparison["mean_nmse_improved"] else "candidate_no_overall_validation_improvement",
                  "original_weights_replaced": False, "checkpoint": str(out / "best.pt"),
                  "checkpoint_sha256": sha256_file(out / "best.pt"), "elapsed_seconds": elapsed,
                  "baseline_seconds": baseline_seconds, "started_at": started_at, "finished_at": _utc_now(),
                  "timing_definition": run["timing_definition"]}
        publish(status="completed", current_epoch=args.epochs, completed_epochs=args.epochs,
                elapsed_seconds=elapsed, eta_seconds=0.0, finished_at=result["finished_at"])
        _atomic_json(result, out / "summary.json")
        return result
    except BaseException as error:
        try:
            publish(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                    elapsed_seconds=elapsed + (time.perf_counter() - epoch_start if epoch_start else 0.0),
                    error=f"{type(error).__name__}: {error}", recovery="--resume replays the uncommitted epoch")
        except OSError:
            pass
        raise


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("train", "val", "pretrained", "out"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--epochs", type=int, default=40)
    p.add_argument("--batch-size", type=int, default=128)
    p.add_argument("--lr", type=float, default=5e-5)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--device", default="cuda")
    p.add_argument("--threads", type=int, default=2)
    p.add_argument("--pin-memory", action=argparse.BooleanOptionalAction, default=False)
    p.add_argument("--non-blocking", action=argparse.BooleanOptionalAction, default=False)
    p.add_argument("--eq-weight", type=float, default=0.1)
    p.add_argument("--stable-weight", type=float, default=0.05)
    p.add_argument("--eq-tau", type=float, default=0.05)
    p.add_argument("--high-snr-db", type=float, default=25.0)
    p.add_argument("--residual-factor", type=float, default=2.0)
    return p


def main(argv=None):
    return train(parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(75 if main().get("status") == "paused" else 0)
