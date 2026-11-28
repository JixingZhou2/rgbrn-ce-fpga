"""Second, independent code path (added after eval_mlp.py in the campaign; changes no model, setting or reported number).

NumPy-only forward pass from each saved state dict (own normalisation, own NMSE and macro formulas, float64
arithmetic) for TGn-B test and A-F, compared with recorded/mlp_baseline_results.csv; and a key-by-key comparison of
each recorded training configuration with that of the single-stage run bin_pc_s<seed> (../ablation/recorded).
CPU only, seconds; PyTorch is used only to read the checkpoint files.

usage (repository root; assets data_tgnb_v3 and tgn_af_data_mixed extracted):
  python -B 6_experiments/lsdnn_baseline/check_independent.py                              # shipped checkpoints
  python -B 6_experiments/lsdnn_baseline/check_independent.py --tgnb PATH --af PATH        # other copies of the two test files
Output: work/lsdnn_baseline/check/independent_check.csv, recipe_diff.json, af_per_snr.csv (A-F NMSE of LS and of each
dense network at each SNR; the tracked copy recorded/af_per_snr.csv backs the A-F sentence of Sec. VI-B and was added after
the campaign).  Exit 0 if every value agrees within 1e-3 dB.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import lsdnn_common as L  # noqa: E402

import numpy as np  # noqa: E402
import torch  # noqa: E402  (only to read the checkpoint files)

ACTIVE = np.r_[1:27, 38:64]


def load(path):
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in ("h1", "h2", "href", "snr_db", "profile")}


def forward(state, ds):
    mean = (ds["h1"][:, ACTIVE].astype(np.complex128) + ds["h2"][:, ACTIVE]) / 2
    rms = np.maximum(np.sqrt(np.mean(np.abs(mean) ** 2, axis=1)), 1e-6)[:, None]
    value = np.concatenate([mean.real / rms, mean.imag / rms], axis=1)
    layers = sorted({int(k.split(".")[1]) for k in state})
    for position, index in enumerate(layers):
        value = value @ state[f"mlp.{index}.weight"].T + state[f"mlp.{index}.bias"]
        if position < len(layers) - 1:
            value = np.maximum(value, 0)
    return (value[:, :52] + 1j * value[:, 52:]) * rms


def nmse(pred, ds):
    ref = ds["href"][:, ACTIVE].astype(np.complex128)
    return np.sum(np.abs(pred - ref) ** 2, axis=1) / np.sum(np.abs(ref) ** 2, axis=1)


def af_per_snr(err, ds):
    """A-F NMSE (dB) at each SNR: mean over the six profiles of the mean linear error of each profile x SNR cell."""
    prof = ds["profile"].astype(str)
    names = sorted(set(prof))
    assert len(names) == 6
    return {int(s): float(10 * np.log10(np.mean([err[(prof == p) & (ds["snr_db"] == s)].mean() for p in names])))
            for s in np.unique(ds["snr_db"])}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tgnb", type=Path, default=None, help="TGn-B test dataset.npz (default work/data/test)")
    ap.add_argument("--af", type=Path, default=None, help="A-F test dataset.npz (default work/tgn_af/data/mixed/test)")
    ap.add_argument("--out", type=Path, default=L.OUT / "check")
    a = ap.parse_args(argv)
    if L.RECORDED in (a.out.resolve(), *a.out.resolve().parents):
        raise SystemExit("refusing to write into the tracked recorded/ folder")
    override = {k: v for k, v in (("test", a.tgnb), ("af", a.af)) if v is not None}
    copies = L.check_data_files(("test", "af"), override)
    data = {"tgnb": load(override.get("test") or L.data_path("test")), "af": load(override.get("af") or L.data_path("af"))}
    with (L.RECORDED / "mlp_baseline_results.csv").open(encoding="utf-8-sig") as f:
        reported = {r["run"]: r for r in csv.DictReader(f)}
    prov = json.loads((L.RECORDED / "checkpoints/provenance.json").read_text(encoding="utf-8"))["checkpoints"]
    from paper_experiments.data import file_sha256
    rows, recipe = [], {}
    ls_mean = (data["af"]["h1"][:, ACTIVE].astype(np.complex128) + data["af"]["h2"][:, ACTIVE]) / 2
    snr_rows = [dict(run="LS", snr_db=s, af_nmse_db=v) for s, v in af_per_snr(nmse(ls_mean, data["af"]), data["af"]).items()]
    for name, rep in reported.items():
        path = L.RECORDED / "checkpoints" / prov[name]["file"]
        if file_sha256(path) != prov[name]["portable_checkpoint_sha256"] or prov[name]["source_checkpoint_sha256"] != rep["checkpoint_sha256"]:
            raise SystemExit(f"{name}: checkpoint identity differs from provenance.json / the recorded results")
        saved = torch.load(path, map_location="cpu", weights_only=True)
        state = {k: v.numpy().astype(np.float64) for k, v in saved["sd"].items()}
        values = {}
        ds = data["tgnb"]
        err = nmse(forward(state, ds), ds)
        levels = np.unique(ds["snr_db"])
        per = [err[ds["snr_db"] == s].mean() for s in levels]
        values["tgnb_test_macro_db"] = 10 * np.log10(np.mean(per))
        for s, v in zip(levels, per):
            values[f"tgnb_test_snr{int(s)}_db"] = 10 * np.log10(v)
        ds = data["af"]
        err = nmse(forward(state, ds), ds)
        prof = ds["profile"].astype(str)
        per_profile = [np.mean([err[(prof == p) & (ds["snr_db"] == s)].mean() for s in np.unique(ds["snr_db"])])
                       for p in sorted(set(prof))]
        assert len(per_profile) == 6
        values["af_macro_db"] = 10 * np.log10(np.mean(per_profile))
        snr_rows.extend(dict(run=name, snr_db=s, af_nmse_db=v) for s, v in af_per_snr(err, ds).items())
        for metric, v in values.items():
            rows.append(dict(run=name, metric=metric, reported_db=float(rep[metric]), independent_db=float(v),
                             abs_diff_db=abs(float(rep[metric]) - float(v))))
        own = json.loads((L.RECORDED / "runs" / name / "train/run_config.json").read_text(encoding="utf-8"))
        ref = json.loads((L.ABL_RECORDED / "runs" / f"bin_pc_s{rep['seed']}" / "train/run_config.json").read_text(encoding="utf-8"))
        x, y = own["training_config"], ref["training_config"]
        recipe[name] = dict(
            training_config_differences={k: [x.get(k), y.get(k)] for k in sorted(set(x) | set(y)) if x.get(k) != y.get(k)},
            same_train_sha=own["data"]["train"]["sha256"] == ref["data"]["train"]["sha256"],
            same_val_sha=own["data"]["validation"]["sha256"] == ref["data"]["validation"]["sha256"],
            same_source_sha=own["source_sha256"] == ref["source_sha256"],
            same_environment={k: own[k] == ref[k] for k in ("torch", "numpy", "cuda_runtime", "loss", "optimizer", "scheduler")})
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "independent_check.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (a.out / "recipe_diff.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
    with (a.out / "af_per_snr.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(snr_rows[0]))
        w.writeheader()
        w.writerows(snr_rows)
    worst = max(r["abs_diff_db"] for r in rows)
    print("data copies:", {k: v["copy"] for k, v in copies.items()})
    print(f"{len(rows)} values, max |diff| = {worst:.3e} dB")
    bad = []
    for name, r in recipe.items():
        same = r["same_train_sha"] and r["same_val_sha"] and r["same_source_sha"] and all(r["same_environment"].values())
        keys = sorted(r["training_config_differences"])
        print(name, "training_config differs from bin_pc_s%s in %s; data / source / environment same: %s" % (name[-1], keys, same))
        if not same or set(keys) - {"model", "gate", "out"}:
            bad.append(name)
    if worst > 1e-3 or bad:
        raise SystemExit("independent check disagrees: %s" % bad)
    print("PASS")


if __name__ == "__main__":
    main()
