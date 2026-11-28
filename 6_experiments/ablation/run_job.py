"""One ablation run: from-scratch training (existing nominal trainer, unchanged) -> frozen-metric evaluation
-> complexity -> result.json.  Output goes only to runs/<name>/ of the run directory (default work/ablation, see ablation_common.py).

Training recipe (identical for every variant; only --model/--gate/--channels/--blocks/--seed change):
  paper_experiments.training (the trainer that produced the 14 nominal jobs and binary_pc_s1):
  from scratch, Adam, lr 5e-4, CosineAnnealingLR(T_max=80, eta_min=1e-5), batch 128, 80 epochs,
  loss = masked normalised MSE on the 52 active tones (rms-normalised noisy-mean units),
  best epoch = minimum validation sample-linear-mean NMSE, cudnn deterministic, TF32 off.
  Data: work/data/{train,val}/dataset.npz (release asset data_tgnb_v3; 54,000 / 6,912, TGn-B receiver domain).

Example (one queue entry; about 1.2-2.2 h on a shared Quadro RTX 8000 as recorded):
  python -B 6_experiments/ablation/run_job.py --name bin_pc_s1 --model binary --gate pc --seed 1
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import ablation_common as C  # noqa: E402

RUN_ROOT = C.RUNS


def utc():
    return datetime.now(timezone.utc).isoformat()


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--model", default="binary", choices=["binary", "fp32"])
    p.add_argument("--gate", default="pc", choices=["pc", "none", "l2", "fixed"])  # the gate types of this experiment
    p.add_argument("--channels", type=int, default=64)
    p.add_argument("--blocks", type=int, default=7)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--epochs", type=int, default=80)
    p.add_argument("--device", default="cuda", help="recorded runs: cuda")
    p.add_argument("--threads", type=int, default=3, help="recorded runs: 3")
    a = p.parse_args(argv)

    run = RUN_ROOT / a.name
    run.mkdir(parents=True, exist_ok=True)
    out = run / "train"
    meta_path = run / "job_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.setdefault("restarts", []).append(utc())
    else:
        meta = dict(name=a.name, args=vars(a), job_started_utc=utc(), restarts=[])
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    t0 = time.time()

    training = C.load_trainer()
    argv_train = ["--train", str(C.check_data("train")), "--val", str(C.check_data("val")),
                  "--out", str(out), "--model", a.model, "--gate", a.gate, "--channels", str(a.channels),
                  "--blocks", str(a.blocks), "--epochs", str(a.epochs), "--batch-size", "128",
                  "--lr", "0.0005", "--seed", str(a.seed), "--device", a.device, "--threads", str(a.threads)]
    resumed = out.exists() and not (out / "summary.json").exists()
    if resumed:
        argv_train.append("--resume")
    meta["train_argv"] = argv_train
    meta["train_started_utc"] = meta.get("train_started_utc") or utc()
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if not (out / "summary.json").exists():
        result = training.main(argv_train)
        if result.get("status") != "completed":
            raise SystemExit(f"training did not complete: {result}")
    meta["train_finished_utc"] = utc()
    gc.collect()

    best = out / "best.pt"
    from paper_experiments.complexity import checkpoint_complexity
    from paper_experiments.data import file_sha256
    import evaluate_ckpt
    ev_dir = run / "eval"
    if not (ev_dir / "eval_result.json").exists():
        evr = evaluate_ckpt.evaluate(best, ev_dir, device=a.device, threads=a.threads)
    else:
        evr = json.loads((ev_dir / "eval_result.json").read_text(encoding="utf-8"))
    comp = checkpoint_complexity(best)
    (run / "complexity.json").write_text(json.dumps(comp, indent=2), encoding="utf-8")
    hist = json.loads((out / "history.json").read_text(encoding="utf-8"))
    summ = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    secs = [r["epoch_seconds"] for r in hist]
    best_row = min(hist, key=lambda r: r["mean_linear_nmse"])
    final_row = hist[-1]
    result = dict(
        name=a.name, variant_args=vars(a), seed=a.seed,
        model_config=evr["model_config"],
        params_total=comp["parameters"]["total"], params_trainable=comp["parameters"]["trainable"],
        params_binary=comp["parameters"]["binary_weight_elements"],
        packed_bytes=comp["storage_bytes"]["theoretical_unfused_packed_inference"],
        logical_binary_products=comp["operations_per_estimate"]["logical_binary_products"],
        real_conv_macs=comp["operations_per_estimate"]["real_convolution_MACs"],
        epochs_done=len(hist), best_epoch=best_row["epoch"],
        best_val_nmse_db=best_row["linear_mean_nmse_db"], final_epoch_val_nmse_db=final_row["linear_mean_nmse_db"],
        epoch_seconds_mean=sum(secs) / len(secs), epoch_seconds_median=sorted(secs)[len(secs) // 2],
        train_elapsed_seconds_sum_epochs=summ["elapsed_seconds"],
        train_started_utc=summ["started_at"], train_finished_utc=summ["finished_at"],
        checkpoint=C.rel(best), checkpoint_sha256=file_sha256(best), checkpoint_bytes=best.stat().st_size,
        test_macro_nmse_db=evr["test_macro_nmse_db"], val_macro_nmse_db_frozen_eval=evr["val_macro_nmse_db"],
        test_high_snr_ge25_db=evr["test_high_snr_ge25_db"], per_snr_test_nmse_db=evr["per_snr_test"],
        resumed_after_interrupt=bool(meta.get("restarts")),
        job_wall_seconds_this_process=time.time() - t0, job_finished_utc=utc())
    (run / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    meta["job_finished_utc"] = utc()
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print("RESULT", json.dumps({k: result[k] for k in ("name", "test_macro_nmse_db", "best_epoch", "params_total", "packed_bytes")}), flush=True)


if __name__ == "__main__":
    main()
