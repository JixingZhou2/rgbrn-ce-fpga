"""Assemble the headline generalization figure (3 panels) from campaign evidence.

Panel (a): macro NMSE (dB) per TGn profile for LS, TGn-B-trained (zero-shot),
           same-recipe B-only control and mixed A-F model, with clustered CIs.
Panel (b): NMSE vs SNR for the long-delay-spread profiles C-F, TGn-B-trained
           (dashed) vs mixed A-F (solid), exposing the high-SNR failure mode.
Panel (c): binary sign-flip fraction per dilation branch learned by the mixed
           A-F model (weights-only adaptation of the fixed mixed-dilation graph).

Inputs are the raw per-sample evaluation CSV and the weight-adaptation JSON; no
analysis package is imported. This script only renders already-computed numbers.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np

LETTERS = tuple("ABCDEF")
DEFAULT_METHODS = ["ls", "RG-BRN-TGnB", "RG-BRN-Bonly", "RG-BRN-MixedAF"]
LABELS = {
    "ls": "LS (dual L-LTF)",
    "RG-BRN-TGnB": "TGn-B trained (zero-shot)",
    "RG-BRN-Bonly": "TGn-B only, same recipe",
    "RG-BRN-MixedAF": "Mixed A-F trained",
}
COLORS = {"ls": "#999999", "RG-BRN-TGnB": "#d55e00", "RG-BRN-Bonly": "#e69f00",
          "RG-BRN-MixedAF": "#0072b2"}
MARKERS = {"ls": "s", "RG-BRN-TGnB": "o", "RG-BRN-Bonly": "^", "RG-BRN-MixedAF": "D"}
PROFILE_COLORS = {"C": "#cc79a7", "D": "#009e73", "E": "#56b4e9", "F": "#332288"}


def load_run(run, methods):
    with (Path(run) / "per_sample_errors.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    available = [key[:-len(":linear_nmse")] for key in rows[0] if key.endswith(":linear_nmse")]
    missing = [m for m in methods if m not in available]
    if missing:
        raise SystemExit("run %s lacks methods %s (has %s)" % (run, missing, available))
    profile = np.array([row["profile"] for row in rows])
    snr = np.array([float(row["snr_db"]) for row in rows])
    channel = np.array([row["channel_id"] for row in rows])
    errors = {m: np.array([float(row[m + ":linear_nmse"]) for row in rows]) for m in methods}
    return profile, snr, channel, errors


def macro_and_ci(ratios, snr, channel, seed=20261002, repetitions=600):
    levels = sorted(set(float(v) for v in snr))
    per_snr = [ratios[snr == level].mean() for level in levels]
    macro = 10 * np.log10(np.mean(per_snr))
    groups, inverse = np.unique(channel, return_inverse=True)
    rng = np.random.default_rng(seed)
    sums = {level: np.bincount(inverse[snr == level], weights=ratios[snr == level], minlength=len(groups))
            for level in levels}
    counts = {level: np.bincount(inverse[snr == level], minlength=len(groups)) for level in levels}
    values = []
    for _ in range(repetitions):
        picks = rng.integers(0, len(groups), size=len(groups))
        current = [sums[level][picks].sum() / max(counts[level][picks].sum(), 1) for level in levels]
        values.append(10 * np.log10(np.mean(current)))
    lo, hi = np.quantile(values, [0.025, 0.975])
    return float(macro), float(lo), float(hi)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True)
    ap.add_argument("--profile-map", required=True)
    ap.add_argument("--weight-adaptation", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--methods", nargs="+", default=DEFAULT_METHODS)
    ap.add_argument("--curve-profiles", nargs="+", default=["C", "D", "E", "F"])
    ap.add_argument("--curve-methods", nargs=2, default=["RG-BRN-TGnB", "RG-BRN-MixedAF"])
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists():
        raise SystemExit("refusing to overwrite " + str(out))
    out.mkdir(parents=True)
    pm = json.loads(Path(a.profile_map).read_text(encoding="utf-8"))["profiles"]
    profile, snr, channel, errors = load_run(a.run, a.methods)
    letters = {row["letter"]: row for row in pm.values()}
    letter_of = {key: row["letter"] for key, row in pm.items()}

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(7.4, 2.35))
    ax = axes[0]
    xs = np.arange(len(LETTERS))
    for method in a.methods:
        macros, los, his = [], [], []
        for letter in LETTERS:
            key = next(k for k, v in letter_of.items() if v == letter)
            mask = profile == key
            macro, lo, hi = macro_and_ci(errors[method][mask], snr[mask], channel[mask])
            macros.append(macro)
            los.append(macro - lo)
            his.append(hi - macro)
        ax.errorbar(xs, macros, yerr=[los, his], marker=MARKERS.get(method, "o"),
                    markersize=2.8, linewidth=1.0, capsize=1.4, elinewidth=0.6,
                    color=COLORS.get(method), label=LABELS.get(method, method))
    ax.set_xticks(xs, [("%s\n%.0f ns" % (letter, letters[letter]["rms_delay_spread_ns"]))
                       for letter in LETTERS], fontsize=6)
    ax.set_ylabel("macro NMSE (dB, lower better)", fontsize=7)
    ax.set_xlabel("TGn profile / RMS delay spread", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=.22, axis="y", lw=.4)
    ax.legend(fontsize=4.3, frameon=False, loc="lower left")
    ax.set_title("(a) zero-shot vs mixed training", fontsize=7)

    ax = axes[1]
    levels = sorted(set(float(v) for v in snr))
    for letter in a.curve_profiles:
        key = next(k for k, v in letter_of.items() if v == letter)
        mask = profile == key
        for method in a.curve_methods:
            ys = [errors[method][mask & (snr == level)].mean() for level in levels]
            style = "-" if method == a.curve_methods[1] else "--"
            ax.plot(levels, 10 * np.log10(np.maximum(ys, 1e-12)), style, marker="o", markersize=2,
                    linewidth=0.9, color=PROFILE_COLORS.get(letter, None),
                    label=("%s %s" % (letter, "mixed" if method == a.curve_methods[1] else "B-trained")))
    ax.set_xlabel("SNR (dB)", fontsize=7)
    ax.set_ylabel("NMSE (dB)", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=.22, lw=.4)
    ax.legend(fontsize=4.2, frameon=False, ncol=2)
    ax.set_title("(b) long-delay profiles C-F", fontsize=7)

    ax = axes[2]
    adaptation = json.loads((Path(a.weight_adaptation) / "weight_adaptation.json").read_text(encoding="utf-8"))
    by_dilation = adaptation["conv_branch"]["flip_fraction_by_dilation"]
    conv1 = [(int(key.split("d=")[1]), value) for key, value in by_dilation.items() if key.startswith("conv1:")]
    conv2 = [(int(key.split("d=")[1]), value) for key, value in by_dilation.items() if key.startswith("conv2:")]
    conv1.sort()
    conv2.sort()
    dils = sorted({d for d, _ in conv1} | {d for d, _ in conv2})
    positions = {d: index for index, d in enumerate(dils)}
    ax.bar([positions[d] - 0.2 for d, _ in conv1], [100 * v for _, v in conv1], width=0.4,
           color="#0072b2", label="conv1 branches")
    ax.bar([positions[d] + 0.2 for d, _ in conv2], [100 * v for _, v in conv2], width=0.4,
           color="#56b4e9", label="conv2 branches")
    ax.set_xticks(list(positions.values()), [str(d) for d in dils], fontsize=6)
    ax.set_xlabel("dilation", fontsize=7)
    ax.set_ylabel("binary weights flipped (%)", fontsize=7)
    ax.set_ylim(0, 12.6)
    ax.tick_params(labelsize=6)
    ax.grid(alpha=.22, axis="y", lw=.4)
    ax.legend(fontsize=4.6, frameon=False, loc="upper center", ncol=2)
    total = adaptation["conv_branch"]["flip_fraction"]
    ax.set_title("(c) weights-only adaptation: %.1f%% signs" % (100 * total), fontsize=7)

    fig.tight_layout(pad=0.3, w_pad=0.6)
    fig.savefig(out / "fig_generalization_summary.png", dpi=320)
    fig.savefig(out / "fig_generalization_summary.pdf")
    plt.close(fig)
    print(json.dumps(dict(status="completed", out=str(out),
                          weight_adaptation=adaptation["conv_branch"]["flip_fraction"]), indent=2))


if __name__ == "__main__":
    main()
