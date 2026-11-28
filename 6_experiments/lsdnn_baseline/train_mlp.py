"""Runner for PROTOCOL.md Sec. 3-5: from-scratch training of the two LS-augmented DNN variants.

The unchanged loop 2_training/paper_experiments/training.py train() is called; only the model configuration and the
model constructor are substituted (module attributes ModelConfig and build_model, in memory only).
Recipe: Adam lr 5e-4, CosineAnnealingLR(T_max=80, eta_min=1e-5), batch 128, 80 epochs, masked MSE on
the 52 active tones in RMS-normalised units, best epoch = minimum validation sample-linear-mean NMSE,
cuDNN deterministic, benchmark off, TF32 off.  This script never opens the test or A-F data, except in
the separate --preflight mode, which only hashes file bytes.  Output goes to work/lsdnn_baseline (or $RGBRN_LSDNN_OUT).

usage (repository root):
  python -B 6_experiments/lsdnn_baseline/train_mlp.py --preflight
  python -B 6_experiments/lsdnn_baseline/train_mlp.py --queue                     # A s1, B s1, A s2, B s2, A s3, B s3
  python -B 6_experiments/lsdnn_baseline/train_mlp.py --variant lsdnn1 --seed 1   # one run; resumes automatically from last.pt

Differences to the script of the campaign (the training loop and the recipe are unchanged): repository locations
(lsdnn_common.py), data accepted with the research or the release-asset hash, option --device (default cuda).
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import lsdnn_common as L  # noqa: E402

RUNS = L.RUNS
LOGS = L.OUT / "logs"
QUEUE = [("lsdnn1", 1), ("lsdnn2", 1), ("lsdnn1", 2), ("lsdnn2", 2), ("lsdnn1", 3), ("lsdnn2", 3)]
EPOCHS, BATCH, LR, THREADS = 80, 128, 5e-4, 3
RECORDED_ENV = dict(python="3.12.14", torch="2.14.0+cu130", numpy="2.5.2")


def utc():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2), encoding="utf-8")


def own_sources():
    from paper_experiments.data import file_sha256
    return {name: file_sha256(HERE / name) for name in ("train_mlp.py", "mlp_model.py", "lsdnn_common.py")}


def environment():
    import numpy as np
    import torch
    return dict(python=platform.python_version(), torch=str(torch.__version__), numpy=np.__version__,
                cuda_runtime=torch.version.cuda,
                gpu=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None)


def preflight():
    import mlp_model
    env = environment()
    result = dict(started_utc=utc(), environment=env, own_source_sha256=own_sources(),
                  note="file bytes hashed only; no dataset content is loaded in this mode",
                  data=L.check_data_files(("train", "val", "test", "af")), sources=L.check_sources(),
                  environment_differs_from_recorded={k: [env[k], v] for k, v in RECORDED_ENV.items() if env[k] != v},
                  variants={name: mlp_model.check_variant_counts(name) for name in mlp_model.VARIANTS})
    result["finished_utc"] = utc()
    L.OUT.mkdir(parents=True, exist_ok=True)
    write_json(L.OUT / "preflight.json", result)
    print("preflight passed: data %s; variants %s" % ({k: v["copy"] for k, v in result["data"].items()}, result["variants"]))
    if result["environment_differs_from_recorded"]:
        print("note: library versions differ from the recorded run:", result["environment_differs_from_recorded"])


def peak_ram_bytes():
    try:
        import psutil
        info = psutil.Process().memory_info()
        return int(getattr(info, "peak_wset", info.rss))
    except ImportError:
        return None


def run_one(variant, seed, device):
    name = f"{variant}_s{seed}"
    run = RUNS / name
    run.mkdir(parents=True, exist_ok=True)
    out = run / "train"
    meta_path = run / "job_meta.json"
    if (out / "summary.json").exists():
        print(f"{name}: already completed; not repeated")
        return 0
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.setdefault("restarts_utc", []).append(utc())
    else:
        meta = dict(name=name, variant=variant, seed=seed, job_started_utc=utc(), restarts_utc=[])
    t0 = time.time()
    meta["data_and_code_sha256"] = dict(data=L.check_data_files(("train", "val")), sources=L.check_sources())
    meta["own_source_sha256"] = own_sources()

    import mlp_model
    meta["counts"] = mlp_model.check_variant_counts(variant)
    meta["environment"] = environment()

    training = L.C.load_trainer()
    # Substitute only the model configuration and constructor of the unchanged loop.
    training.ModelConfig = lambda **kwargs: mlp_model.variant_config(kwargs["model"])
    training.build_model = mlp_model.build_mlp

    argv = ["--train", str(L.data_path("train")), "--val", str(L.data_path("val")),
            "--out", str(out), "--model", "fp32", "--gate", "none", "--epochs", str(EPOCHS),
            "--batch-size", str(BATCH), "--lr", str(LR), "--seed", str(seed), "--device", device,
            "--threads", str(THREADS)]
    resume = out.exists()
    if resume:
        argv.append("--resume")
    args = training.parser().parse_args(argv)
    args.model = variant  # the stock parser does not list the new model name
    meta["train_args"] = {k: (L.C.rel(v) if k in ("train", "val", "out") else v) for k, v in vars(args).items()}
    meta["resumed"] = resume
    meta["train_started_utc"] = meta.get("train_started_utc") or utc()
    write_json(meta_path, meta)

    result = training.train(args)
    if result.get("status") != "completed":
        meta["status"] = result.get("status")
        write_json(meta_path, meta)
        raise SystemExit(f"training did not complete: {result}")

    import torch
    from paper_experiments.data import file_sha256
    meta.update(status="completed", train_finished_utc=utc(),
                checkpoint=L.C.rel(out / "best.pt"), checkpoint_sha256=file_sha256(out / "best.pt"),
                epochs_elapsed_seconds=result["elapsed_seconds"],
                job_wall_seconds_this_process=time.time() - t0,
                peak_host_ram_bytes=peak_ram_bytes(),
                peak_cuda_allocated_bytes=int(torch.cuda.max_memory_allocated()) if torch.cuda.is_available() else 0)
    if meta["checkpoint_sha256"] != result["checkpoint_sha256"]:
        raise SystemExit("best.pt hash differs from the training summary")
    write_json(meta_path, meta)
    print(f"JOB_DONE {name} wall {meta['job_wall_seconds_this_process']:.1f} s", flush=True)
    return 0


def queue(device):
    LOGS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / "queue.log"

    def log(text):
        line = f"{utc()} {text}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")

    log("queue start: " + ", ".join(f"{v}_s{s}" for v, s in QUEUE))
    failures = []
    for variant, seed in QUEUE:
        name = f"{variant}_s{seed}"
        run = RUNS / name
        if (run / "train/summary.json").exists():
            log(f"{name}: completed earlier; skipped")
            continue
        run.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        log(f"{name}: start")
        with (run / "job.log").open("a", encoding="utf-8") as stream:
            code = subprocess.run([L.C.python_exe(), "-B", str(Path(__file__).resolve()),
                                   "--variant", variant, "--seed", str(seed), "--device", device],
                                  stdout=stream, stderr=subprocess.STDOUT, cwd=str(L.REPO)).returncode
        log(f"{name}: exit {code} after {time.time() - t0:.1f} s")
        if code != 0:
            failures.append(name)
    log(f"queue end; failures: {failures}")
    return 1 if failures else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--preflight", action="store_true")
    p.add_argument("--queue", action="store_true")
    p.add_argument("--variant", choices=["lsdnn1", "lsdnn2"])
    p.add_argument("--seed", type=int, choices=[1, 2, 3])
    p.add_argument("--device", default="cuda")
    a = p.parse_args(argv)
    if a.preflight:
        preflight()
        return 0
    if a.queue:
        return queue(a.device)
    if a.variant is None or a.seed is None:
        p.error("give --preflight, --queue, or --variant with --seed")
    return run_one(a.variant, a.seed, a.device)


if __name__ == "__main__":
    raise SystemExit(main())
