"""Zero-shot evaluation of the single-stage TGn-B retrained variants (6_experiments/ablation) on the TGn A-F
receiver-domain test set (release asset tgn_af_data_mixed, test split, 6 x 2,304 pairs).

Metric definitions are those of the paper: per-sample NMSE on the 52 active tones (paper_experiments.metrics),
per profile and SNR linear means, profile macro = 10log10(mean over the nine SNR linear means), A-F macro =
10log10(mean of the six per-profile linear macros), B-F likewise without A.  The deployed V3 checkpoint and LS are
scored in the same run and compared with the tracked per-sample errors
6_experiments/tgn_af/eval/af_test/per_sample_errors.csv.

usage (repository root):
  python -B 6_experiments/ablation_af/eval_af_zero_shot.py                       # every finished run below work/ablation/runs
  python -B 6_experiments/ablation_af/eval_af_zero_shot.py --runs none --device cpu   # LS and deployed V3 only (no retraining needed)
Output (default work/ablation_af/results, never the tracked recorded/): af_zero_shot_per_profile.csv,
af_zero_shot_summary.csv, check.json (dataset and checkpoint hashes, maximum differences to the tracked errors).

Differences to the script of the campaign (no computation changed): repository locations instead of workstation paths,
options --data / --runs-root / --out, "--runs none", and the deployed V3 checkpoint is the portable tensor copy
2_training/checkpoints/paper_model/model.pt (its provenance.json names the SHA-256 of the original file).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "ablation"))
import ablation_common as C  # noqa: E402  (repository root, run directory, paper_experiments on sys.path)

import numpy as np  # noqa: E402

from paper_experiments.metrics import db, nmse_per_sample  # noqa: E402

PROFILES = ["tgn_a", "tgn_b", "tgn_c", "tgn_d", "tgn_e", "tgn_f"]
AF_TEST = C.REPO / "work" / "tgn_af" / "data" / "mixed" / "test" / "dataset.npz"
RETAINED_CSV = C.REPO / "6_experiments" / "tgn_af" / "eval" / "af_test" / "per_sample_errors.csv"
DEFAULT_OUT = C.REPO / "work" / "ablation_af" / "results"


def macros(err, prof, snr):
    levels = np.unique(snr)
    out = {}
    for p in PROFILES:
        sel = prof == p
        out[p] = float(np.mean([err[sel & (snr == l)].mean() for l in levels]))
    return out


def summary_rows(label, seed, run, err, prof, snr):
    m = macros(err, prof, snr)
    levels = np.unique(snr)
    hi = {p: float(np.mean([err[(prof == p) & (snr == l)].mean() for l in levels if l >= 25])) for p in PROFILES}
    low = {p: float(np.mean([err[(prof == p) & (snr == l)].mean() for l in levels if l <= 15])) for p in PROFILES}
    per = [dict(run=run, variant=label, seed=seed, profile=p, macro_nmse_db=float(db(m[p])),
                highsnr_ge25_db=float(db(hi[p])), band_0_15_db=float(db(low[p]))) for p in PROFILES]
    s = dict(run=run, variant=label, seed=seed,
             af_macro_db=float(db(np.mean([m[p] for p in PROFILES]))),
             bf_macro_db=float(db(np.mean([m[p] for p in PROFILES[1:]]))),
             af_highsnr_ge25_db=float(db(np.mean([hi[p] for p in PROFILES]))),
             af_band_0_15_db=float(db(np.mean([low[p] for p in PROFILES]))),
             tgnb_subset_macro_db=float(db(m["tgn_b"])))
    return per, s


def retained_errors(path, ids):
    """Columns of the tracked per-sample table, ordered like the sample ids of the dataset (standard csv module)."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = {r["sample_id"]: r for r in csv.DictReader(fh)}
    return {key: np.array([float(rows[i][key]) for i in ids])
            for key in ("ls:linear_nmse", "RG-BRN-TGnB:linear_nmse")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="*", help="run names of 6_experiments/ablation/queue.json; 'none' scores LS and V3 only")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--data", type=Path, default=AF_TEST, help="A-F test dataset.npz (asset tgn_af_data_mixed)")
    ap.add_argument("--runs-root", type=Path, default=C.RUNS, help="directory with <run>/result.json and <run>/train/best.pt")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    if HERE / "recorded" in (a.out.resolve(), *a.out.resolve().parents):
        raise SystemExit("refusing to write into the tracked recorded/ folder")
    if (a.out / "check.json").exists():
        raise SystemExit("output directory already holds results: %s (choose a new --out)" % a.out)
    if not a.data.is_file():
        raise SystemExit("dataset missing: %s\nextract the release asset: python -B tools/fetch_assets.py --extract --only tgn_af_data_mixed" % a.data)

    import torch
    from paper_experiments.data import file_sha256, load_dataset
    from paper_experiments.models import load_checkpoint, predict

    torch.set_num_threads(3)
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    t0 = time.time()
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    ds = load_dataset(a.data)
    mask = np.asarray(ds["mask"], bool)
    snr = np.asarray(ds["snr_db"], float)
    prof = np.asarray([str(x) for x in ds["profile"]])
    ids = [str(x) for x in ds["sample_id"]]
    assert len(prof) == 13824 and all((prof == p).sum() == 2304 for p in PROFILES)

    ref = retained_errors(RETAINED_CSV, ids)
    per_rows, sum_rows, check = [], [], {"dataset": C.rel(a.data), "dataset_sha256": file_sha256(a.data)}

    ls_err = nmse_per_sample((ds["h1"] + ds["h2"]) * 0.5, ds["href"], mask)
    check["ls_max_abs_diff_linear"] = float(np.max(np.abs(ls_err - ref["ls:linear_nmse"])))
    p, s = summary_rows("LS", "", "_ls", ls_err, prof, snr)
    per_rows += p
    sum_rows.append(s)

    model, cfg, _ = load_checkpoint(C.V3_CKPT, device=a.device)
    err = nmse_per_sample(predict(model, ds, batch_size=128, device=a.device), ds["href"], mask)
    check["v3_max_abs_diff_linear_vs_retained"] = float(np.max(np.abs(err - ref["RG-BRN-TGnB:linear_nmse"])))
    check["v3_checkpoint_sha256"] = file_sha256(C.V3_CKPT)
    check["device"] = a.device
    p, s = summary_rows("deployed_V3", 11, "_v3", err, prof, snr)
    per_rows += p
    sum_rows.append(s)
    print("LS A-F macro %.4f dB (max |diff| to the tracked errors %.2e)" % (sum_rows[0]["af_macro_db"], check["ls_max_abs_diff_linear"]))
    print("V3 A-F macro %.4f dB (max |diff| to the tracked errors %.2e)" % (s["af_macro_db"], check["v3_max_abs_diff_linear_vs_retained"]), flush=True)

    if a.runs == ["none"]:
        names = []
    else:
        queue = json.loads((C.HERE / "queue.json").read_text(encoding="utf-8-sig"))
        names = a.runs or [j["name"] for j in queue if (a.runs_root / j["name"] / "result.json").exists()]
    check["runs"] = {}
    for name in names:
        run = a.runs_root / name
        res = json.loads((run / "result.json").read_text(encoding="utf-8"))
        model, cfg, _ = load_checkpoint(run / "train/best.pt", device=a.device)
        assert file_sha256(run / "train/best.pt") == res["checkpoint_sha256"]
        err = nmse_per_sample(predict(model, ds, batch_size=128, device=a.device), ds["href"], mask)
        label = "%s_%s" % (res["variant_args"]["model"], res["variant_args"]["gate"])
        p, s = summary_rows(label, res["seed"], name, err, prof, snr)
        s["tgnb_v3_test_macro_db"] = res["test_macro_nmse_db"]
        per_rows += p
        sum_rows.append(s)
        check["runs"][name] = res["checkpoint_sha256"]
        print("%-14s A-F %.4f  B-F %.4f  A-F>=25dB %.4f  A-F 0-15 %.4f" %
              (name, s["af_macro_db"], s["bf_macro_db"], s["af_highsnr_ge25_db"], s["af_band_0_15_db"]), flush=True)

    for fn, rows in (("af_zero_shot_per_profile.csv", per_rows), ("af_zero_shot_summary.csv", sum_rows)):
        keys = []
        for r in rows:
            keys += [k for k in r if k not in keys]
        with open(out / fn, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
    check["seconds"] = time.time() - t0
    (out / "check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
    print("done in %.1f s; wrote %s" % (time.time() - t0, C.rel(out)), flush=True)


if __name__ == "__main__":
    main()
