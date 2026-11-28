"""Collect runs/*/ into the CSV deliverables (ablation_summary.csv, ablation_per_snr_curves.csv, ablation_variant_aggregate.csv,
ablation_phase_stress.csv, ablation_training_curves.csv).

Reads only result files of finished runs (runs/<name>/result.json, eval/eval_result.json, phase_stress.csv)
and per-epoch histories; writes into the run directory (default work/ablation, see ablation_common.py).
Idempotent: safe to run after every finished job (hooks.py does this automatically).  With --sync-to DIR the files are also
copied there (the 2026-11-25 campaign synced them to a collection folder; the tracked results of this repository are
refreshed from the finished campaign directory by the maintainers, never by this script).
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablation_common as C  # noqa: E402

ROOT = C.OUT
RUNS = C.RUNS
SNRS = ["0", "5", "10", "15", "20", "25", "30", "35", "40"]
LABEL = {("binary", "pc", 64, 7): "binary_gated_pc", ("fp32", "pc", 64, 7): "fp32_gated_pc",
         ("binary", "none", 64, 7): "binary_nogate", ("binary", "l2", 64, 7): "binary_l2gate",
         ("int8", "pc", 64, 7): "w8a8_gated_pc"}
SYNC_FILES = ["README.md", "ablation_summary.csv", "ablation_per_snr_curves.csv", "ablation_variant_aggregate.csv",
              "ablation_phase_stress.csv", "ablation_training_curves.csv", "ablation_curves.png"]


def label(cfg):
    key = (cfg["model"], cfg["gate"], cfg["channels"], cfg["blocks"])
    if key in LABEL:
        return LABEL[key]
    return f"{cfg['model']}_{cfg['gate']}_ch{cfg['channels']}_blk{cfg['blocks']}"


def w(path, rows, fields=None):
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=fields or list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync-to", type=Path, default=None, help="also copy the deliverables to this directory")
    a = ap.parse_args(argv)
    rows, curves, epochs, stress = [], [], [], []
    for d in sorted(RUNS.iterdir()):
        if d.name.startswith("_") or not d.is_dir():
            continue
        f = d / "result.json"
        hist_f = d / "train/history.json"
        if hist_f.exists():
            try:
                hist = json.loads(hist_f.read_text(encoding="utf-8"))
                mc = json.loads((d / "train/model_config.json").read_text(encoding="utf-8"))
                seed = json.loads((d / "job_meta.json").read_text(encoding="utf-8"))["args"]["seed"]
                for h in hist:
                    epochs.append(dict(run=d.name, variant=label(mc), seed=seed, epoch=h["epoch"],
                                       train_loss=h["training_loss"], val_nmse_db=h["linear_mean_nmse_db"],
                                       epoch_seconds=round(h["epoch_seconds"], 2), run_complete=f.exists()))
            except Exception:  # a history file being rewritten while we read it
                pass
        if not f.exists():
            continue
        r = json.loads(f.read_text(encoding="utf-8"))
        ev = json.loads((d / "eval/eval_result.json").read_text(encoding="utf-8"))
        cfg = r["model_config"]
        v = label(cfg)
        row = dict(variant=v, seed=r["seed"], run=r["name"], model=cfg["model"], gate=cfg["gate"],
                   channels=cfg["channels"], blocks=cfg["blocks"],
                   macro_nmse_db=round(r["test_macro_nmse_db"], 4),
                   high_snr_ge25_nmse_db=round(r["test_high_snr_ge25_db"], 4),
                   eq_mismatch_proxy_macro_db=round(ev["test_equalization_proxy_macro"], 4),
                   final_val_nmse_db=round(r["final_epoch_val_nmse_db"], 4),
                   best_val_nmse_db=round(r["best_val_nmse_db"], 4), best_epoch=r["best_epoch"],
                   epochs=r["epochs_done"], params_total=r["params_total"], packed_bytes=r["packed_bytes"],
                   epoch_seconds_mean=round(r["epoch_seconds_mean"], 2),
                   epoch_seconds_median=round(r["epoch_seconds_median"], 2),
                   train_seconds=round(r["train_elapsed_seconds_sum_epochs"], 1),
                   train_started_utc=r["train_started_utc"], train_finished_utc=r["train_finished_utc"],
                   checkpoint_sha256=r["checkpoint_sha256"])
        for s in SNRS:
            row[f"nmse_db_{s}dB"] = round(r["per_snr_test_nmse_db"][s], 4)
            lo, hi = ev["per_snr_test_ci"][s]
            curves.append(dict(variant=v, seed=r["seed"], snr_db=int(s), nmse_db=round(r["per_snr_test_nmse_db"][s], 4),
                               ci_low_db=round(lo, 4), ci_high_db=round(hi, 4)))
        rows.append(row)
        sf = d / "phase_stress.csv"
        if sf.exists():
            stress += list(csv.DictReader(sf.open(encoding="utf-8")))
    # reference curves: deployed V3 (warm-started chain) and LS, scored by the same code path
    ref = RUNS / "_harness_check_v3/eval/eval_result.json"
    if ref.exists():
        e = json.loads(ref.read_text(encoding="utf-8"))
        for s in SNRS:
            lo, hi = e["per_snr_test_ci"][s]
            curves.append(dict(variant="reference_V3_deployed_warmstart_chain", seed=11, snr_db=int(s),
                               nmse_db=round(e["per_snr_test"][s], 4), ci_low_db=round(lo, 4), ci_high_db=round(hi, 4)))
        for m in csv.DictReader((RUNS / "_harness_check_v3/eval/summary.csv").open(encoding="utf-8")):
            if m["split"] == "test" and m["metric"] == "nmse" and m["method"] == "ls" and m["grouping"] == "snr":
                curves.append(dict(variant="reference_LS_dual_LLTF", seed="", snr_db=int(float(m["snr_db"])),
                                   nmse_db=round(float(m["linear_mean_db"]), 4),
                                   ci_low_db=round(float(m["mean_ci_low_db"]), 4), ci_high_db=round(float(m["mean_ci_high_db"]), 4)))
    sv = RUNS / "_harness_check_v3/phase_stress.csv"
    if sv.exists():
        stress += list(csv.DictReader(sv.open(encoding="utf-8")))
    rows.sort(key=lambda r: (r["variant"], r["seed"]))
    if rows:
        w(ROOT / "ablation_summary.csv", rows)
        w(ROOT / "ablation_per_snr_curves.csv", curves)
        agg = []
        for v in sorted({r["variant"] for r in rows}):
            rs = [r for r in rows if r["variant"] == v]
            m = [r["macro_nmse_db"] for r in rs]
            a_ = dict(variant=v, n_seeds=len(rs), seeds=" ".join(str(r["seed"]) for r in rs),
                      macro_nmse_db_mean=round(st.mean(m), 4),
                      macro_nmse_db_sd=round(st.stdev(m), 4) if len(m) > 1 else "",
                      macro_nmse_db_min=min(m), macro_nmse_db_max=max(m),
                      params_total=rs[0]["params_total"], packed_bytes=rs[0]["packed_bytes"],
                      epoch_seconds_mean=round(st.mean(r["epoch_seconds_mean"] for r in rs), 2))
            for s in SNRS:
                vals = [r[f"nmse_db_{s}dB"] for r in rs]
                a_[f"nmse_db_{s}dB_mean"] = round(st.mean(vals), 4)
            agg.append(a_)
        w(ROOT / "ablation_variant_aggregate.csv", agg)
    if epochs:
        w(ROOT / "ablation_training_curves.csv", epochs)
    if stress:
        stress.sort(key=lambda r: (r["variant"], str(r["seed"]), float(r["phase_deg"])))
        w(ROOT / "ablation_phase_stress.csv", stress)
    if a.sync_to is not None:
        a.sync_to.mkdir(parents=True, exist_ok=True)
        for name in SYNC_FILES:
            if (ROOT / name).exists():
                shutil.copy2(ROOT / name, a.sync_to / name)
    print(json.dumps([{k: r[k] for k in ("variant", "seed", "macro_nmse_db", "params_total", "packed_bytes", "best_epoch")} for r in rows], indent=1))


if __name__ == "__main__":
    main()
