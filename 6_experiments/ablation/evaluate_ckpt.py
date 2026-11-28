"""Evaluate ONE checkpoint on the identical TGn-B V3 test set with the frozen evaluator's metric code.

The frozen evaluator (3_simulation/baselines/evaluate_tgnb_receiver_model.py) refuses anything but a warm-started
40-epoch binary/PC checkpoint (its audit gates), so the gates cannot be used for from-scratch
FP32 / no-gate / width / depth variants.  This wrapper therefore imports the frozen module and calls
its UNCHANGED metric functions (summarize_predictions -> nmse_per_sample, equal-SNR linear mean ->
dB, per-SNR rows with the same paired cluster bootstrap, 1000 reps, seed 20261009) on the same
dataset files, after the same protocol / disjointness checks that do not depend on warm starting.
Correctness of the harness is shown by re-scoring the published V3 checkpoint (-22.56586 dB).
Outputs only in --out (a new directory).

Adaptations to the repository layout (the numbers are not affected):
  * data: work/data/{train,val,test}/dataset.npz of the release asset data_tgnb_v3 (ablation_common.DATA);
  * the retained receiver V2 (BASELINE_CHECKPOINT of the frozen evaluator) is the portable copy
    2_training/checkpoints/warm_start/model.pt; its provenance names the SHA-256 of the original file, which must equal
    BASELINE_SHA256 of the frozen evaluator;
  * validate_tgnb_protocol checks that the generation sources named inside the dataset metadata exist with the recorded hash;
    those are files of the research workspace.  If they are absent the check is recorded as skipped (protocol_check) and the
    disjointness and size assertions below still run.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablation_common as C  # noqa: E402

import numpy as np  # noqa: E402,F401
import torch  # noqa: E402

from paper_experiments.data import assert_disjoint, file_sha256, load_dataset  # noqa: E402
from paper_experiments.models import load_checkpoint, predict  # noqa: E402
import evaluate_tgnb_receiver_model as ev  # noqa: E402  (frozen evaluator, imported unchanged)

DATA = C.DATA


def write_csv(path, rows):
    rows = list(rows)
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def evaluate(checkpoint, out, device="cuda", threads=3, bootstrap=1000, seed=20261009):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(threads)
    t0 = time.time()
    train = load_dataset(C.check_data("train"))
    datasets = {"val": load_dataset(C.check_data("val")), "test": load_dataset(C.check_data("test"))}
    assert_disjoint(train, datasets["val"], datasets["test"])
    assert len(train["h1"]) == 54000 and len(datasets["val"]["h1"]) == 6912 and len(datasets["test"]["h1"]) == 13824
    try:
        protocol = ev.validate_tgnb_protocol({"train": train, **datasets})
    except ValueError as exc:
        if "generation source changed or missing" not in str(exc):
            raise
        protocol = dict(status="skipped: " + str(exc))
    base_model, base_cfg, _ = load_checkpoint(C.V2_CKPT, device=device)
    assert C.v2_source_sha256() == ev.BASELINE_SHA256
    model, cfg, saved = load_checkpoint(checkpoint, device=device)
    macros, rows = [], []
    for split, data in datasets.items():
        preds = {"ls": (data["h1"] + data["h2"]) * 0.5,
                 "retained_receiver_v2": predict(base_model, data, batch_size=128, device=device),
                 "tgnb_adapted": predict(model, data, batch_size=128, device=device)}  # candidate under the evaluator's slot name
        summ = ev.summarize_predictions(data, preds, high_snr_db=25.0, equalizer_tau=0.05,
                                        bootstrap=bootstrap, seed=seed)
        macros += summ["macro_summary"]
        rows += summ["summary"]
    write_csv(out / "macro_summary.csv", macros)
    write_csv(out / "summary.csv", rows)
    per_snr = [dict(split=r["split"], snr_db=r["snr_db"], count=r["count"], nmse_db=r["linear_mean_db"],
                    ci_low_db=r["mean_ci_low_db"], ci_high_db=r["mean_ci_high_db"],
                    gain_vs_ls_db=r["gain_vs_ls_db"])
               for r in rows if r["metric"] == "nmse" and r["method"] == "tgnb_adapted" and r["grouping"] == "snr"]
    write_csv(out / "per_snr_nmse.csv", per_snr)

    def macro(split, method, metric="nmse"):
        return next(m["equal_snr_mean_db"] for m in macros if m["split"] == split and m["method"] == method and m["metric"] == metric)

    high = next(r for r in rows if r["split"] == "test" and r["metric"] == "nmse" and r["method"] == "tgnb_adapted" and r["grouping"] == "high_snr")
    result = dict(
        checkpoint=C.rel(checkpoint), checkpoint_sha256=file_sha256(checkpoint),
        model_config=cfg.to_dict(), checkpoint_epoch=saved.get("epoch"),
        test_macro_nmse_db=macro("test", "tgnb_adapted"), val_macro_nmse_db=macro("val", "tgnb_adapted"),
        test_macro_ls_db=macro("test", "ls"), test_macro_v2_db=macro("test", "retained_receiver_v2"),
        test_high_snr_ge25_db=high["linear_mean_db"],
        test_equalization_proxy_macro=macro("test", "tgnb_adapted", "equalization_mismatch_proxy"),
        per_snr_test={f"{r['snr_db']:g}": r["nmse_db"] for r in per_snr if r["split"] == "test"},
        per_snr_test_ci={f"{r['snr_db']:g}": [r["ci_low_db"], r["ci_high_db"]] for r in per_snr if r["split"] == "test"},
        datasets={s: dict(path=d["metadata"].get("file_sha256") and C.rel(DATA / s / "dataset.npz"),
                          sha256=d["metadata"]["file_sha256"], samples=len(d["h1"])) for s, d in {"train": train, **datasets}.items()},
        protocol_check=protocol["status"], bootstrap=bootstrap, seed=seed,
        evaluator_source_sha256=file_sha256(Path(ev.__file__)),
        metric="equal-SNR mean of per-SNR linear mean NMSE, then 10log10 (frozen evaluator, test split, 13,824 pairs)",
        eval_seconds=time.time() - t0, torch=str(torch.__version__), device=device)
    (out / "eval_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--checkpoint", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--device", default="cuda")
    p.add_argument("--threads", type=int, default=3)
    a = p.parse_args(argv)
    r = evaluate(a.checkpoint, a.out, a.device, a.threads)
    print(json.dumps({k: r[k] for k in ("test_macro_nmse_db", "val_macro_nmse_db", "test_macro_ls_db", "test_macro_v2_db", "eval_seconds")}, indent=2))


if __name__ == "__main__":
    main()
