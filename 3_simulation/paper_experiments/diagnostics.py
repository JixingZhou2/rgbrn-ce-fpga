"""Phase diagnostics and explicit distribution-shift datasets, without tuning."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .baselines import estimate_noise_features
from .data import load_dataset, phase_transform, save_dataset
from .evaluate import evaluate, write_csv


def phase_aligned_predictions(dataset, state=None):
    """Observation-only alignment, mapped back to the pair-average target.

    For the controlled constant rotation h2=exp(j phi) h1, estimate phi from
    cross correlation, align to h1, then multiply by (1+exp(j phi_hat))/2.
    No clean observation or injected phase is used by the estimator.
    """
    if dataset["metadata"].get("phase_test") != "controlled_frequency_domain_rotation_not_full_CFO":
        raise ValueError("Aligned comparison is restricted to the controlled constant-phase experiment")
    from .baselines import predict_baseline
    rotation = np.exp(1j * estimate_noise_features(dataset)["phase_h2_to_h1_rad"])
    aligned = {**dataset, "h2": dataset["h2"] * rotation[:, None]}
    to_pair = (1 + rotation.conj())[:, None] / 2
    predictions = {"phase_aligned_ls": (aligned["h1"] + aligned["h2"]) / 2 * to_pair}
    if state is not None:
        for name in ("smooth", "dft"):
            predictions[f"phase_aligned_{name}"] = predict_baseline(name, aligned, state, allow_domain_shift=True) * to_pair
    return predictions


def phase_sweep(data_path, out_dir, *, angles=(0, 5, 15, 30, 60), baseline_path=None,
                checkpoints=(), bootstrap=100, device="cpu"):
    if not angles or len(set(angles)) != len(angles) or not np.isfinite(angles).all():
        raise ValueError("Finite, nonempty, unique phase angles required")
    out = Path(out_dir)
    original = load_dataset(data_path)
    if original["metadata"].get("split") not in ("test", "historical_test"):
        raise ValueError("Phase diagnostics require test data")
    out.mkdir(parents=True, exist_ok=False)
    reference_features = estimate_noise_features(original)
    records, reports = [], []
    for angle in angles:
        shifted = phase_transform(original, angle)
        features = estimate_noise_features(shifted)
        for i in range(len(original["h1"])):
            records.append(dict(sample_id=str(original["sample_id"][i]), channel_id=str(original["channel_id"][i]),
                snr_db=float(original["snr_db"][i]), phase_deg=float(angle),
                pc_feature_db=float(features["snr_phasepc_db"][i]),
                pc_change_db=float(features["snr_phasepc_db"][i] - reference_features["snr_phasepc_db"][i]),
                l2_feature_db=float(features["snr_l2_db"][i]),
                l2_change_db=float(features["snr_l2_db"][i] - reference_features["snr_l2_db"][i])))
        path = out / f"phase_{angle:g}.npz"
        save_dataset(shifted, path)
        reports.append(evaluate(path, out / f"performance_{angle:g}", baseline_path=baseline_path,
            checkpoints=checkpoints, bootstrap=bootstrap, device=device, allow_domain_shift=True, phase_alignment=True))
    write_csv(out / "phase_features.csv", records)
    summary = dict(scope="feature invariance plus optional frozen-estimator diagnostics",
        reference_plane="recomputed noiseless pair average for each phase; aligned classical predictions mapped back using estimated phase only",
        not_claimed="Full CFO robustness, fixed physical-H target accuracy, or retrained ablation",
        max_absolute_pc_feature_change_db=float(max(abs(row["pc_change_db"]) for row in records)),
        angles=list(angles), performance=reports)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--angles", nargs="+", type=float, default=[0, 5, 15, 30, 60])
    p.add_argument("--baselines")
    p.add_argument("--checkpoint", action="append", default=[])
    p.add_argument("--bootstrap", type=int, default=100)
    p.add_argument("--device", default="cpu")
    args = p.parse_args()
    if len(set(args.angles)) != len(args.angles):
        p.error("Angles must be unique")
    print(json.dumps(phase_sweep(args.data, args.out, angles=args.angles, baseline_path=args.baselines,
                     checkpoints=args.checkpoint, bootstrap=args.bootstrap, device=args.device), indent=2))


if __name__ == "__main__":
    main()
