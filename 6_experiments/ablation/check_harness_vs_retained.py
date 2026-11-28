"""Provenance check: the evaluation wrapper (evaluate_ckpt.py) re-scores the deployed V3 checkpoint and must reproduce the
retained frozen-evaluator outputs (results/receiver_tgnb_v3_20261008/evaluation/{macro_summary,summary}.csv) exactly.
Writes runs/_harness_check_v3/harness_vs_retained.json and ref_info.json in the run directory.  Read-only on the retained files.

The retained outputs are files of the research workspace and not a release asset: put a copy below
<frozen base>/results/receiver_tgnb_v3_20261008/evaluation (frozen base = $RGBRN_FROZEN, else work/frozen; ablation_common.py),
or pass --retained DIR.  The recorded outcome of the 2026-11-25 campaign (2,268 numbers, worst absolute difference 0) is
recorded/harness_check_v3/harness_vs_retained.json.  The second half writes the reference facts of the deployed V3 run
(training time, epoch seconds, validation values, packed bytes) from the portable files 2_training/checkpoints/paper_model/.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablation_common as C  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--retained", type=Path, default=C.RETAINED_EVAL, help="directory with the retained macro_summary.csv and summary.csv")
args = ap.parse_args()

ROOT = C.OUT
RET = args.retained
MINE = ROOT / "runs/_harness_check_v3/eval"


def rd(p):
    return list(csv.DictReader(p.open(encoding="utf-8")))


macro_ret = {(r["split"], r["metric"], r["method"]): float(r["equal_snr_mean_db"]) for r in rd(RET / "macro_summary.csv")}
macro_me = {(r["split"], r["metric"], r["method"]): float(r["equal_snr_mean_db"]) for r in rd(MINE / "macro_summary.csv")}
worst_macro = max(abs(macro_ret[k] - macro_me[k]) for k in macro_ret)
key = lambda r: (r["split"], r["metric"], r["method"], r["grouping"], r["profile"], r["snr_db"])
ret, me = {key(r): r for r in rd(RET / "summary.csv")}, {key(r): r for r in rd(MINE / "summary.csv")}
cols = ("mean_linear", "linear_mean_db", "p95_linear", "gain_vs_ls_db", "gain_vs_v2_db", "mean_ci_low_db", "mean_ci_high_db",
        "gain_vs_ls_ci_low_db", "gain_vs_ls_ci_high_db")
worst, n = 0.0, 0
for k, r in ret.items():
    for c in cols:
        worst = max(worst, abs(float(r[c]) - float(me[k][c])))
        n += 1
out = dict(retained_dir=C.rel(RET), compared_macro_rows=len(macro_ret), worst_abs_diff_macro_db=worst_macro,
           compared_summary_rows=len(ret), compared_numbers=n, worst_abs_diff_summary=worst,
           retained_test_macro_db=macro_ret[("test", "nmse", "tgnb_adapted")], rescored_test_macro_db=macro_me[("test", "nmse", "tgnb_adapted")],
           retained_ls_macro_db=macro_ret[("test", "nmse", "ls")], rescored_ls_macro_db=macro_me[("test", "nmse", "ls")],
           retained_v2_macro_db=macro_ret[("test", "nmse", "retained_receiver_v2")],
           rescored_v2_macro_db=macro_me[("test", "nmse", "retained_receiver_v2")])
(ROOT / "runs/_harness_check_v3/harness_vs_retained.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
print(json.dumps(out, indent=2))


# ---- reference facts of the deployed V3 run, read from its retained files (used for the run table of the README)
from paper_experiments.complexity import checkpoint_complexity  # noqa: E402

V3 = C.V3_CKPT.parent
summ = json.loads((V3 / "summary.json").read_text(encoding="utf-8"))
hist = json.loads((V3 / "history.json").read_text(encoding="utf-8"))
comp = checkpoint_complexity(C.V3_CKPT)
info = dict(checkpoint=C.rel(C.V3_CKPT), checkpoint_sha256=summ["checkpoint_sha256"], best_epoch=summ["best_epoch"],
            best_val_nmse_db=summ["best_validation"]["linear_mean_nmse_db"], final_val_nmse_db=hist[-1]["validation"]["linear_mean_nmse_db"],
            epochs=summ["epochs"], epoch_seconds_mean=sum(r["epoch_seconds"] for r in hist) / len(hist),
            epoch_seconds_median=sorted(r["epoch_seconds"] for r in hist)[len(hist) // 2],
            train_seconds=summ["elapsed_seconds"], params_total=comp["parameters"]["total"],
            packed_bytes=comp["storage_bytes"]["theoretical_unfused_packed_inference"])
(ROOT / "runs/_harness_check_v3/ref_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
print(json.dumps(info, indent=2))
