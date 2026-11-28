"""Explicit NMSE conventions and paired channel-cluster uncertainty estimates."""
from __future__ import annotations

import numpy as np
import json

DB_FLOOR = -300.0  # Reporting only: exact zeros remain zero in linear space.


def db(value):
    return 10 * np.log10(np.maximum(np.asarray(value, dtype=np.float64), 10 ** (DB_FLOOR / 10)))


def nmse_per_sample(prediction, reference, mask):
    pred = np.asarray(prediction, np.complex128)
    ref = np.asarray(reference, np.complex128)
    if pred.shape != ref.shape or pred.ndim != 2 or not np.isfinite(pred).all() or not np.isfinite(ref).all():
        raise ValueError("Predictions and references must have matching finite (N,K) arrays")
    power = np.sum(np.abs(ref[:, mask]) ** 2, axis=1)
    if np.any(power <= 1e-20):
        raise ValueError("Zero reference energy: NMSE is undefined")
    return np.sum(np.abs(pred[:, mask] - ref[:, mask]) ** 2, axis=1) / power


def paired_cluster_interval(ratios, baseline_ratios, channel_id, *, repetitions=1000, seed=20261002):
    """Percentile CI for means and LS gain, sampling CHANNELS with replacement.

    Channels may contribute multiple observations; each resample uses the ratio
    of total error-ratios to total observations, preserving sample-mean NMSE.
    Training randomness is not measured by this interval.
    """
    ratios = np.asarray(ratios, np.float64)
    baseline = np.asarray(baseline_ratios, np.float64)
    groups, inverse = np.unique(channel_id, return_inverse=True)
    if ratios.shape != baseline.shape or ratios.shape != inverse.shape or not len(ratios):
        raise ValueError("Invalid paired bootstrap input")
    if not np.isfinite(ratios).all() or not np.isfinite(baseline).all() or np.any(ratios < 0) or np.any(baseline < 0):
        raise ValueError("NMSE must be finite and nonnegative")
    if repetitions < 0:
        raise ValueError("Bootstrap repetitions cannot be negative")
    result = dict(bootstrap_unit="physical_channel_id", independent_clusters=len(groups),
                  bootstrap_repetitions=int(repetitions), confidence_level=.95,
                  nmse_ci_low_db=None, nmse_ci_high_db=None, gain_ci_low_db=None, gain_ci_high_db=None)
    if repetitions == 0 or len(groups) < 2:
        return result
    sums = np.bincount(inverse, weights=ratios, minlength=len(groups))
    base_sums = np.bincount(inverse, weights=baseline, minlength=len(groups))
    counts = np.bincount(inverse, minlength=len(groups))
    rng = np.random.default_rng(seed)
    means, gains = [], []
    for start in range(0, repetitions, 32):
        ids = rng.integers(0, len(groups), size=(min(32, repetitions - start), len(groups)))
        denominator = counts[ids].sum(axis=1)
        current = sums[ids].sum(axis=1) / denominator
        control = base_sums[ids].sum(axis=1) / denominator
        means.extend(db(current).tolist())
        gains.extend((db(control) - db(current)).tolist())
    lo, hi = np.quantile(means, [.025, .975])
    glo, ghi = np.quantile(gains, [.025, .975])
    result.update(nmse_ci_low_db=float(lo), nmse_ci_high_db=float(hi),
                  gain_ci_low_db=float(glo), gain_ci_high_db=float(ghi))
    return result


def summarize(ratios, baseline_ratios, dataset, *, method="", bootstrap=1000, seed=20261002):
    ratios, baseline = np.asarray(ratios), np.asarray(baseline_ratios)
    if ratios.shape != (len(dataset["h1"]),) or ratios.shape != baseline.shape:
        raise ValueError("One ratio required per dataset record")
    rows = []
    levels = np.unique(dataset["snr_db"])
    selections = [("snr", "ALL", float(s), dataset["snr_db"] == s) for s in levels]
    selections += [("profile_snr", str(p), float(s), (dataset["profile"] == p) & (dataset["snr_db"] == s))
                   for p in np.unique(dataset["profile"]) for s in levels]
    for grouping, profile, snr, keep in selections:
        if not keep.any():
            continue
        r, b = ratios[keep], baseline[keep]
        row = dict(method=method, grouping=grouping, profile=profile, snr_db=snr, count=len(r),
                   linear_mean_nmse_db=float(db(r.mean())), mean_sample_nmse_db=float(db(r).mean()),
                   median_nmse_db=float(db(np.median(r))), p95_nmse_db=float(db(np.quantile(r, .95))),
                   gain_vs_ls_db=float(db(b.mean()) - db(r.mean())), fraction_worse_than_ls=float(np.mean(r > b)),
                   exact_zero_errors=int(np.sum(r == 0)), reporting_db_floor=DB_FLOOR)
        row.update(paired_cluster_interval(r, b, dataset["channel_id"][keep], repetitions=bootstrap, seed=seed))
        rows.append(row)
    macro = float(db(np.mean([ratios[dataset["snr_db"] == s].mean() for s in levels])))
    return rows, dict(method=method, macro_linear_nmse_db=macro, macro_weighting="equal_SNR_linear_means_then_dB",
                      sample_count=len(ratios), unique_channels=len(np.unique(dataset["channel_id"])))


def binomial_interval(errors, attempts, confidence=.95):
    """Exact Clopper-Pearson two-sided interval for FIXED-size independent trials."""
    from scipy.stats import beta
    if not isinstance(errors, (int, np.integer)) or not isinstance(attempts, (int, np.integer)) or not 0 <= errors <= attempts or attempts == 0:
        raise ValueError("Require 0 <= integer errors <= positive integer attempts")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between zero and one")
    alpha = 1 - confidence
    lo = 0. if errors == 0 else float(beta.ppf(alpha / 2, errors, attempts - errors + 1))
    hi = 1. if errors == attempts else float(beta.ppf(1 - alpha / 2, errors + 1, attempts - errors))
    return dict(rate=errors / attempts, lower=lo, upper=hi,
                zero_error_one_sided_upper=float(1 - alpha ** (1 / attempts)) if errors == 0 else None,
                errors=int(errors), attempts=int(attempts), confidence=confidence, method="exact_fixed_N")


def summarize_training_seeds(macros, checkpoint_provenance):
    """Descriptive between-seed variation, kept separate from test bootstrap."""
    grouped = {}
    scores = {row["method"]: row["macro_linear_nmse_db"] for row in macros}
    for name, info in checkpoint_provenance.items():
        if name not in scores or info.get("training_seed") is None or "training_recipe" not in info:
            continue
        key = json.dumps([info["model_config"], info["training_recipe"]], sort_keys=True)
        grouped.setdefault(key, []).append((name, info["training_seed"], scores[name]))
    rows = []
    for key, values in grouped.items():
        seeds = [value[1] for value in values]
        if len(values) < 2 or len(set(seeds)) != len(seeds):
            continue
        scores_db = np.asarray([value[2] for value in values])
        config, recipe = json.loads(key)
        rows.append(dict(methods=";".join(value[0] for value in values), training_seeds=";".join(map(str, seeds)),
                         seed_count=len(values), model_config=json.dumps(config, sort_keys=True),
                         mean_across_seeds_linear_nmse_db=float(db(np.mean(10 ** (scores_db / 10)))),
                         std_of_seed_nmse_db=float(np.std(scores_db, ddof=1)),
                         min_seed_nmse_db=float(scores_db.min()), max_seed_nmse_db=float(scores_db.max()),
                         uncertainty="descriptive training-seed variation on the same test set; not a confidence interval"))
    return rows
