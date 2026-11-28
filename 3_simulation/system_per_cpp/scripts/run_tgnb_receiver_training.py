"""Resumable TGn-B data/training/evaluation pipeline, isolated from old results."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from scripts.prepare_tgnb_receiver_training import PIPELINE, atomic, load, sha, stamp


def process_identity():
    """Actual OS creation time disambiguates a reused PID on Windows."""
    started = None
    command = list(sys.argv)
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(kernel.GetCurrentProcess(), *[ctypes.byref(t) for t in times]):
            raise ctypes.WinError(ctypes.get_last_error())
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        started = datetime.fromtimestamp((ticks - 116444736000000000) / 1e7, timezone.utc).isoformat()
        kernel.GetCommandLineW.restype = ctypes.c_wchar_p
        command = kernel.GetCommandLineW()
    else:
        started = stamp()
    return {"pid": os.getpid(), "process_started_utc": started,
            "command_line": command, "executable": str(Path(sys.executable).resolve())}


@contextmanager
def runner_lock(run):
    """OS-held lock survives no process; the inert lock file is never deleted."""
    path = Path(run) / "campaign.lock"
    if path.is_symlink(): raise ValueError("Linked campaign lock is not allowed")
    stream = path.open("a+b")
    locked = False
    try:
        if path.stat().st_size == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    except OSError as error:
        if not locked: raise RuntimeError("A TGn-B runner already holds the campaign lock") from error
        raise
    finally:
        if locked:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def validate_recipe(run, cfg):
    if cfg.get("pipeline") != PIPELINE or Path(cfg["run_dir"]).resolve() != run:
        raise ValueError("Recipe belongs to another pipeline or run")
    if Path(cfg["python"]).resolve() != Path(sys.executable).resolve() or sha(sys.executable) != cfg["python_sha256"]:
        raise ValueError("Use the frozen Python executable")
    for field in ("source_sha256", "input_sha256", "identity_sources"):
        for path, digest in cfg[field].items():
            if sha(path) != digest: raise ValueError("Frozen provenance changed: " + path)
    for relative, digest in cfg["source_snapshot_sha256"].items():
        path = (run / relative).resolve()
        if not path.is_relative_to(run / "source_snapshot") or sha(path) != digest:
            raise ValueError("Source snapshot changed: " + relative)
    for field, digest in (("waveform_manifest", "waveform_sha256"), ("channel_bank", "channel_bank_sha256"),
                          ("pretrained", "pretrained_sha256"), ("baseline_checkpoint", "baseline_sha256")):
        if sha(cfg[field]) != cfg[digest]: raise ValueError("Frozen input changed: " + field)
    if cfg["pretrained_sha256"] != cfg["baseline_sha256"]:
        raise ValueError("Baseline must remain the warm-start model")
    if sha(run / "preservation_manifest.json") != cfg["preservation_manifest_sha256"]:
        raise ValueError("Preservation manifest changed")


def preserve(run):
    record = load(run / "preservation_manifest.json")
    for path, digest in record["protected_files"].items():
        if sha(path) != digest: raise ValueError("Retained artifact changed: " + path)
    for relative, digest in record.get("backup_files", {}).items():
        path = (run / relative).resolve()
        if not path.is_relative_to(run) or sha(path) != digest: raise ValueError("Retained backup changed")
    return len(record["protected_files"])


def _load_dataset(path):
    from paper_experiments.data import load_dataset
    return load_dataset(path)


def verify_dataset(run, cfg, split):
    dest = run / "data" / split
    manifest = load(dest / "manifest.json")
    if manifest.get("status") != "completed" or manifest.get("samples") != cfg["samples"][split]:
        raise ValueError("Dataset is incomplete or has a different sample budget: " + split)
    if sha(dest / "dataset.npz") != manifest["dataset_sha256"]:
        raise ValueError("Dataset hash differs: " + split)
    for relative,digest in manifest.get("committed_evidence_files",{}).items():
        artifact=(dest / relative).resolve()
        if not artifact.is_relative_to(dest) or sha(artifact)!=digest:
            raise ValueError("Committed dataset evidence changed: " + split + "/" + relative)
    metadata = manifest["metadata"]
    required = {"split": split, "seed": cfg["data_seed"], "snr_grid": cfg["snr_grid"],
        "channel_model": "TGn-B", "waveform_manifest_sha256": cfg["waveform_sha256"],
        "channel_bank_sha256": cfg["channel_bank_sha256"], "channel_bank_data_sha256": cfg["channel_bank_data_sha256"], "cpp_scale": 1.0}
    for key, value in required.items():
        if metadata.get(key) != value: raise ValueError("Dataset recipe mismatch: " + split + "/" + key)
    if not metadata.get("source_hashes"): raise ValueError("Dataset source hashes are required")
    for path, digest in metadata["source_hashes"].items():
        expected = cfg["source_sha256"].get(path, cfg["input_sha256"].get(path))
        if expected != digest: raise ValueError("Data generator source differs: " + path)
    data = _load_dataset(dest / "dataset.npz")
    if len(data["h1"]) != cfg["samples"][split] or any(data["metadata"].get(k) != v for k,v in metadata.items()):
        raise ValueError("Dataset contents and manifest disagree")
    return data


def audit_identities(run, cfg, data):
    import numpy as np
    from paper_experiments.data import assert_disjoint
    assert_disjoint(*data.values())
    records = {}
    for raw, digest in cfg["identity_sources"].items():
        if sha(raw) != digest: raise ValueError("Upstream identity changed")
        fields = []
        with np.load(raw, allow_pickle=False) as saved:
            for field in ("channel_id", "sample_id", "channel_fingerprint"):
                arrays = [saved[k].astype(str) for k in saved.files if k.endswith("_" + field)]
                if not arrays: continue
                old = np.unique(np.concatenate(arrays))
                for split, fresh in data.items():
                    if field not in fresh: raise ValueError("New data lack identity field: " + field)
                    if np.intersect1d(old, np.asarray(fresh[field]).astype(str)).size:
                        raise ValueError(f"New {split} overlaps upstream {field}")
                fields.append(field)
        if "channel_id" not in fields or "channel_fingerprint" not in fields:
            raise ValueError("Upstream physical-channel identity audit is incomplete")
        records[raw] = {"sha256": digest, "fields": fields}
    result = {"passed": True, "config_sha256": sha(run / "config.json"),
        "new_splits_disjoint": True, "upstream_identity_checks": records,
        "dataset_sha256": {s:sha(run / "data" / s / "dataset.npz") for s in data},
        "scope": "Identity checks only; independent test metrics never select training or epochs"}
    atomic(run / "data_identity_audit.json", result)
    return result


def training_args(run, cfg):
    args = ["--train", str(run / "data/train/dataset.npz"), "--val", str(run / "data/val/dataset.npz"),
            "--pretrained", cfg["pretrained"], "--out", str(run / "model")]
    for key, value in cfg["training"].items():
        if isinstance(value,bool):
            args.append("--" + ("" if value else "no-") + key.replace("_", "-"))
        else: args.extend(["--" + key.replace("_", "-"), str(value)])
    return args


def verify_training(run, cfg):
    out = run / "model"
    summary, config, history = load(out / "summary.json"), load(out / "run_config.json"), load(out / "history.json")
    expected = dict(cfg["training"], pin_memory=cfg["training"].get("pin_memory",False),
                    non_blocking=cfg["training"].get("non_blocking",False),
                    train=str(run / "data/train/dataset.npz"), val=str(run / "data/val/dataset.npz"),
                    pretrained=cfg["pretrained"], out=str(out))
    if config["training_config"] != expected: raise ValueError("Final model training recipe differs")
    if summary["epochs"] != cfg["training"]["epochs"] or [r["epoch"] for r in history] != list(range(1, summary["epochs"]+1)):
        raise ValueError("Incomplete training history")
    best = min(history, key=lambda r:r["validation"]["mean_linear_nmse"])
    if summary["best_epoch"] != best["epoch"] or Path(summary["checkpoint"]).resolve() != out / "best.pt" or sha(out / "best.pt") != summary["checkpoint_sha256"]:
        raise ValueError("Best checkpoint/selection binding differs")
    for key,path in (("train",run / "data/train/dataset.npz"),("validation",run / "data/val/dataset.npz"),("pretrained",Path(cfg["pretrained"]))):
        if config["data"][key]["sha256"] != sha(path): raise ValueError("Model input binding differs: " + key)
    if set(config["source_sha256"]) != {"receiver_training.py", "training.py", "models.py", "data.py", "export_cpp.py"}:
        raise ValueError("Incomplete model training source binding")
    for name,digest in config["source_sha256"].items():
        if cfg["source_sha256"].get(str((ROOT / "paper_experiments" / name).resolve())) != digest:
            raise ValueError("Model training source differs: " + name)
    record = config["data_identity"]
    identity = (out / record["path"]).resolve()
    if not identity.is_relative_to(out) or sha(identity) != record["sha256"]:
        raise ValueError("Model identity binding differs")
    return summary


def verify_evaluation(run, cfg):
    out = run / "evaluation"
    evaluation = load(out / "evaluation_manifest.json")
    if evaluation.get("status") != "complete": raise ValueError("Incomplete evaluation")
    expected = {"tgnb_adapted":sha(run / "model/best.pt"), "retained_receiver_v2":cfg["baseline_sha256"]}
    for key,digest in expected.items():
        if evaluation["checkpoints"][key]["sha256"] != digest: raise ValueError("Evaluation model binding differs")
    for split in ("val","test"):
        if evaluation["datasets"][split]["sha256"] != sha(run / "data" / split / "dataset.npz"):
            raise ValueError("Evaluation dataset binding differs")
    for relative,digest in evaluation["artifacts_sha256"].items():
        p = (out / relative).resolve()
        if not p.is_relative_to(out) or sha(p) != digest: raise ValueError("Evaluation artifact changed")
    for path,digest in evaluation.get("source_sha256",{}).items():
        p = Path(path); p = (p if p.is_absolute() else ROOT / p).resolve()
        if cfg["source_sha256"].get(str(p)) != digest: raise ValueError("Evaluation source differs")
    return evaluation


def _generate(cfg, dest, split, pause_file, resume):
    from paper_experiments.tgnb_receiver_data import generate_tgnb_dataset
    return generate_tgnb_dataset(cfg["waveform_manifest"], cfg["channel_bank"], dest,
        split=split, n_samples=cfg["samples"][split], seed=cfg["data_seed"], snr_grid=cfg["snr_grid"],
        pause_file=pause_file, resume=resume)


def _train(args):
    from paper_experiments.receiver_training import main
    return main(args)


def _evaluate(run,cfg):
    from scripts.evaluate_tgnb_receiver_model import evaluate_tgnb_receiver_model
    return evaluate_tgnb_receiver_model(run / "data/val/dataset.npz", run / "data/test/dataset.npz",
        run / "model/best.pt", run / "evaluation", baseline_checkpoint=cfg["baseline_checkpoint"],
        baseline_sha256=cfg["baseline_sha256"], device=cfg["training"]["device"], threads=cfg["training"]["threads"],
        export_cpp=True, cpp_check=True, **cfg["evaluation"])


def execute(run, resume=False):
    run = Path(run).resolve()
    cfg = load(run / "config.json")
    with runner_lock(run):
        validate_recipe(run,cfg)
        previous = load(run / "campaign_progress.json")
        if previous["status"] in ("completed","completed_with_validation_limitations"):
            preserve(run); verify_training(run,cfg); verify_evaluation(run,cfg)
            return 0
        if not resume and previous["status"] != "ready": raise ValueError("Use explicit Resume for unfinished work")
        marker, cancel = run / "PAUSE_REQUESTED", run / "CANCEL_REQUESTED"
        identity = process_identity()
        identity.update(run_dir=str(run), pipeline=PIPELINE, runner=str(Path(__file__).resolve()))
        atomic(run / "runner_identity.json",identity)
        progress = {**identity,"status":"running","stage":previous.get("stage","ready"),"started_utc":stamp()}
        def update(**changes):
            progress.update(changes,updated_utc=stamp());atomic(run / "campaign_progress.json",progress)
        def stopped():
            if cancel.exists(): update(status="cancelled");return 76
            if marker.exists(): update(status="paused");return 75
            return 0
        try:
            update(stage="preservation")
            preserve(run)
            stop = stopped()
            if stop:return stop
            data = {}
            for split in ("train","val","test"):
                if stop := stopped():return stop
                update(stage="data_"+split)
                dest=run / "data" / split
                complete=(dest / "manifest.json").exists() and load(dest / "manifest.json").get("status")=="completed"
                if not complete:
                    if dest.exists() and not resume:raise ValueError("Partial data require explicit resume")
                    result=_generate(cfg,dest,split,marker,dest.exists())
                    if result.get("status")=="paused":
                        code=stopped()
                        if not code:update(status="paused")
                        return code or 75
                    if result.get("status")!="completed":raise ValueError("Generator did not commit a complete dataset")
                data[split]=verify_dataset(run,cfg,split)
            update(stage="data_identity_audit")
            audit_identities(run,cfg,data)
            del data
            if stop := stopped():return stop
            update(stage="training")
            if not (run / "model/summary.json").exists():
                args=training_args(run,cfg)
                if (run / "model").exists():
                    if not resume:raise ValueError("Existing model requires explicit resume")
                    args += ["--resume"]
                old_marker=os.environ.get("PAPER_TRAINING_PAUSE_FILE")
                os.environ["PAPER_TRAINING_PAUSE_FILE"]=str(marker)
                try: result=_train(args)
                finally:
                    if old_marker is None:os.environ.pop("PAPER_TRAINING_PAUSE_FILE",None)
                    else:os.environ["PAPER_TRAINING_PAUSE_FILE"]=old_marker
                if result.get("status")=="paused":
                    code=stopped()
                    if not code:update(status="paused")
                    return code or 75
            training=verify_training(run,cfg)
            if stop := stopped():return stop
            update(stage="evaluation")
            if (run / "evaluation").exists() and not (run / "evaluation/evaluation_manifest.json").exists():
                if not resume:raise ValueError("Partial evaluation requires explicit resume")
                # Preserve the interrupted attempt; always evaluate into a fresh canonical path.
                src=(run / "evaluation").resolve();dest=run / ("evaluation_incomplete_"+uuid.uuid4().hex)
                if src.parent!=run or dest.parent!=run:raise ValueError("Unsafe recovery path")
                src.rename(dest)
                atomic(run / (dest.name+".json"),{"retained_attempt":str(dest),"reason":"Evaluation has no completed manifest; retained before a fresh attempt","updated_utc":stamp()})
            if not (run / "evaluation").exists():_evaluate(run,cfg)
            evaluation=verify_evaluation(run,cfg)
            if stop := stopped():return stop
            update(stage="final_preservation_audit")
            validate_recipe(run,cfg)
            count=preserve(run)
            cpp_passed=evaluation["cpp_check"]["passed"]
            atomic(run / "final_audit.json",{"passed":True,"structural_and_provenance_audit_only":True,
                "config_sha256":sha(run / "config.json"),"evaluation_manifest_sha256":sha(run / "evaluation/evaluation_manifest.json"),
                "preserved_files":count,"original_artifacts_unchanged":True,"training_epochs":training["epochs"],
                "best_epoch":training["best_epoch"],"checkpoint_sha256":sha(run / "model/best.pt"),
                "cpp_check_passed":cpp_passed,"old_system_simulation_resumed":False,"updated_utc":stamp()})
            good=training["validation_comparison"]["all_available_validation_checks_pass"] and cpp_passed
            update(status="completed" if good else "completed_with_validation_limitations",stage="complete",finished_utc=stamp(),
                checkpoint=str(run / "model/best.pt"),weights=str(run / "evaluation/cpp_export/receiver_checkpoint_weights.h"),
                evaluation=str(run / "evaluation/report_zh.txt"))
            return 0
        except BaseException as error:
            update(status="interrupted" if isinstance(error,KeyboardInterrupt) else "failed",
                error=f"{type(error).__name__}: {error}",traceback=traceback.format_exc())
            raise


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("run","resume"))
    p.add_argument("--run-dir",required=True)
    a=p.parse_args(argv)
    return execute(a.run_dir,resume=a.action=="resume")


if __name__=="__main__":
    raise SystemExit(main())
