"""Build paper-ready tables and headline figures from one multi-method eval run.

Input: an evaluation run directory produced by scripts/eval/run_eval_campaign.py
(contains per_sample_errors.csv with one '<method>:linear_nmse' column per method).

Outputs (new --out directory):
  table1_macro_nmse.{csv,md,tex}   equal-SNR macro NMSE (dB) per TGn profile x method,
                                   with a channel-clustered 95 % bootstrap CI
  table2_gains.{csv,md,tex}        gains/deltas between methods per profile
  regression.json                  macro NMSE vs RMS delay spread fits and B->F deltas
  fig_headline_nmse_vs_delay.png/pdf
  fig_profile_delta.png/pdf
  analysis_notes.md                conventions and exact input hashes

Only numpy, matplotlib and the standard library are used; the evaluator is not
imported. All resampling is over physical channel IDs (one channel per test
sample), matching the frozen evaluator convention.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

LETTERS = tuple("ABCDEF")
LABELS = {
    "ls": "LS (dual L-LTF)",
    "RG-BRN-TGnB": "TGn-B trained (zero-shot)",
    "RG-BRN-Bonly": "TGn-B only, same recipe",
    "RG-BRN-MixedAF": "Mixed A-F trained",
}
SHORT = {
    "ls": "LS",
    "RG-BRN-TGnB": "B-trained",
    "RG-BRN-Bonly": "B-only ctrl",
    "RG-BRN-MixedAF": "Mixed A-F",
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_rows(run):
    with (Path(run) / "per_sample_errors.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    methods = [key[:-len(":linear_nmse")] for key in rows[0] if key.endswith(":linear_nmse")]
    profiles = sorted({row["profile"] for row in rows})
    data = {}
    for method in methods:
        key = method + ":linear_nmse"
        data[method] = np.array([float(row[key]) for row in rows], np.float64)
    snr = np.array([float(row["snr_db"]) for row in rows], np.float64)
    channel = np.array([row["channel_id"] for row in rows])
    profile = np.array([row["profile"] for row in rows])
    return dict(methods=methods, profiles=profiles, snr=snr, channel=channel, profile=profile,
                rows=rows, errors=data)


def macro_db(ratios, snr, snr_levels):
    per_snr = [ratios[snr == level].mean() for level in snr_levels if np.any(snr == level)]
    return 10 * np.log10(float(np.mean(per_snr)))


def cluster_macro_ci(ratios, snr, channel, snr_levels, repetitions=1000, seed=20261002):
    groups, inverse = np.unique(channel, return_inverse=True)
    if repetitions <= 0 or len(groups) < 2:
        return None, None
    sums = {}
    counts = {}
    for level in snr_levels:
        mask = snr == level
        sums[level] = np.bincount(inverse[mask], weights=ratios[mask], minlength=len(groups))
        counts[level] = np.bincount(inverse[mask], minlength=len(groups))
    rng = np.random.default_rng(seed)
    values = []
    for start in range(0, repetitions, 100):
        size = min(100, repetitions - start)
        picks = rng.integers(0, len(groups), size=(size, len(groups)))
        current = []
        for level in snr_levels:
            if counts[level].sum() == 0:
                continue
            numerator = sums[level][picks].sum(axis=1)
            denominator = counts[level][picks].sum(axis=1)
            current.append(np.where(denominator > 0, numerator / np.maximum(denominator, 1), np.nan))
        current = np.stack(current, axis=0)
        values.extend((10 * np.log10(np.nanmean(current, axis=0))).tolist())
    lo, hi = np.nanquantile(values, [0.025, 0.975])
    return float(lo), float(hi)


def fit_linear(x, y):
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    design = np.stack([x, np.ones_like(x)], axis=1)
    slope, intercept = np.linalg.lstsq(design, y, rcond=None)[0]
    prediction = design @ np.array([slope, intercept])
    ss_res = float(np.sum((y - prediction) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    return dict(slope_db_per_ns=float(slope), intercept_db=float(intercept),
                r_squared=float(1 - ss_res / ss_tot) if ss_tot > 0 else None)


def write_csv(path, rows):
    with Path(path).open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def markdown_table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def latex_table(header, rows):
    lines = ["\\begin{tabular}{" + "l" + "c" * (len(header) - 1) + "}", "\\toprule",
             " & ".join(header) + " \\\\", "\\midrule"]
    lines += [" & ".join(str(cell) for cell in row) + " \\\\" for row in rows]
    lines += ["\\bottomrule", "\\end{tabular}"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True, help="eval run dir with per_sample_errors.csv")
    ap.add_argument("--out", required=True)
    ap.add_argument("--profile-map", required=True)
    ap.add_argument("--methods", nargs="+", default=None)
    ap.add_argument("--reference", default="RG-BRN-TGnB")
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--bootstrap-seed", type=int, default=20261002)
    a = ap.parse_args()
    run = Path(a.run).resolve()
    out = Path(a.out)
    if out.exists():
        raise SystemExit("refusing to overwrite " + str(out))
    out.mkdir(parents=True)
    pm = json.loads(Path(a.profile_map).read_text(encoding="utf-8")).get("profiles", {})
    bundle = read_rows(run)
    methods = a.methods or bundle["methods"]
    for method in methods:
        if method not in bundle["errors"]:
            raise SystemExit("missing method column: " + method)
    snr_levels = sorted(set(float(v) for v in bundle["snr"]))
    profile_order = sorted(bundle["profiles"], key=lambda p: LETTERS.index(pm.get(p, {}).get("letter", "?")))
    table1 = []
    for profile in profile_order:
        mask_p = bundle["profile"] == profile
        letter = pm.get(profile, {}).get("letter", profile)
        rms = pm.get(profile, {}).get("rms_delay_spread_ns", float("nan"))
        for method in methods:
            ratios = bundle["errors"][method][mask_p]
            snr = bundle["snr"][mask_p]
            channel = bundle["channel"][mask_p]
            macro = macro_db(ratios, snr, snr_levels)
            ci_lo, ci_hi = cluster_macro_ci(ratios, snr, channel, snr_levels,
                                            a.bootstrap, a.bootstrap_seed)
            high = ratios[snr >= 25]
            table1.append(dict(profile=profile, letter=letter, rms_delay_spread_ns=rms,
                               method=method, method_label=LABELS.get(method, method),
                               samples=int(mask_p.sum()),
                               macro_linear_nmse_db=macro, ci_low_db=ci_lo, ci_high_db=ci_hi,
                               high_snr_linear_mean_nmse_db=float(10 * np.log10(high.mean())) if high.size else None))
    # Equal-weight macro across the six profiles (all profiles have equal sample counts).
    table1_all = []
    for method in methods:
        values = [next(row for row in table1 if row["profile"] == profile and row["method"] == method)
                  for profile in profile_order]
        macro_linear = float(np.mean([10 ** (row["macro_linear_nmse_db"] / 10) for row in values]))
        high_values = [row["high_snr_linear_mean_nmse_db"] for row in values]
        table1_all.append(dict(profile="ALL", letter="A-F", rms_delay_spread_ns=None,
                               method=method, method_label=LABELS.get(method, method),
                               samples=int(sum(row["samples"] for row in values)),
                               macro_linear_nmse_db=float(10 * np.log10(macro_linear)),
                               ci_low_db=None, ci_high_db=None,
                               high_snr_linear_mean_nmse_db=float(10 * np.log10(np.mean(
                                   [10 ** (v / 10) for v in high_values]))) if all(v is not None for v in high_values) else None))
    rows_out = table1 + table1_all
    write_csv(out / "table1_macro_nmse.csv", rows_out)
    header = ["TGn", "RMS delay (ns)"] + [SHORT.get(m, m) for m in methods]
    body = []
    for profile in list(profile_order) + ["ALL"]:
        entry = {row["method"]: row for row in rows_out if row["profile"] == profile}
        letter = entry[methods[0]]["letter"]
        rms = entry[methods[0]]["rms_delay_spread_ns"]
        cells = []
        for method in methods:
            row = entry[method]
            if row["ci_low_db"] is not None:
                cells.append("%.2f [%.2f, %.2f]" % (row["macro_linear_nmse_db"], row["ci_low_db"], row["ci_high_db"]))
            else:
                cells.append("%.2f" % row["macro_linear_nmse_db"])
        body.append([letter, ("%.1f" % rms) if rms is not None else "mixed"] + cells)
    (out / "table1_macro_nmse.md").write_text(markdown_table(header, body) + "\n", encoding="utf-8")
    header_tex = ["TGn", "RMS delay (ns)"] + [SHORT.get(m, m) for m in methods]
    body_tex = [[row[0], row[1]] + [cell.split(" [")[0] for cell in row[2:]] for row in body]
    (out / "table1_macro_nmse.tex").write_text(latex_table(header_tex, body_tex) + "\n", encoding="utf-8")
    # Gains table.
    gains = []
    for profile in profile_order + ["ALL"]:
        entry = {row["method"]: row for row in rows_out if row["profile"] == profile}
        ref = entry[a.reference]["macro_linear_nmse_db"] if a.reference in entry else None
        for method in methods:
            row = entry[method]
            gains.append(dict(profile=profile, letter=row["letter"], method=method,
                              macro_linear_nmse_db=row["macro_linear_nmse_db"],
                              delta_vs_reference_db=None if ref is None else row["macro_linear_nmse_db"] - ref,
                              plus_db_vs_reference=None if ref is None else ref - row["macro_linear_nmse_db"]))
    write_csv(out / "table2_gains.csv", gains)
    # Delay-spread regression and B->F deltas.
    regression = {}
    for method in methods:
        xs = [pm.get(p, {}).get("rms_delay_spread_ns") for p in profile_order]
        ys = [next(row for row in table1 if row["profile"] == p and row["method"] == method)["macro_linear_nmse_db"]
              for p in profile_order]
        pair = [(x, y) for x, y in zip(xs, ys) if x is not None]
        x = np.asarray([v[0] for v in pair], float)
        y = np.asarray([v[1] for v in pair], float)
        entry = dict(fit_linear_rms=x.tolist(), fit_nmse_db=y.tolist(), fit=fit_linear(x, y))
        if np.all(x > 0):
            entry["fit_log1p_rms"] = fit_linear(np.log1p(x), y)
        first = next((row for row in table1 if row["profile"] == profile_order[0] and row["method"] == method), None)
        last = next((row for row in table1 if row["profile"] == profile_order[-1] and row["method"] == method), None)
        entry["delta_first_to_last_db"] = None if not (first and last) else last["macro_linear_nmse_db"] - first["macro_linear_nmse_db"]
        regression[method] = entry
    (out / "regression.json").write_text(json.dumps(regression, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    notes = dict(schema_version=1, run=str(run), per_sample_errors_sha256=sha256(run / "per_sample_errors.csv"),
                 methods=methods, method_labels={m: LABELS.get(m, m) for m in methods},
                 profiles=profile_order, profile_map=str(Path(a.profile_map).resolve()),
                 snr_levels=snr_levels, bootstrap=a.bootstrap, bootstrap_seed=a.bootstrap_seed,
                 metric=("equal-SNR macro of per-sample linear NMSE (52 active tones) in dB; "
                         "equal-profile weighting for the A-F row; 95 % percentile CI from a "
                         "channel-clustered bootstrap (channels resampled with replacement)."),
                 outputs={})
    for path in sorted(out.glob("*")):
        if path.is_file() and path.name != "analysis_notes.json":
            notes["outputs"][path.name] = sha256(path)
    (out / "analysis_notes.json").write_text(json.dumps(notes, indent=2) + "\n", encoding="utf-8")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    colors = {"ls": "#999999", "RG-BRN-TGnB": "#d55e00", "RG-BRN-Bonly": "#e69f00",
              "RG-BRN-MixedAF": "#0072b2"}
    fig, ax = plt.subplots(figsize=(3.5, 2.6))
    xs = np.arange(len(profile_order))
    for method in methods:
        ys = []
        los = []
        his = []
        for profile in profile_order:
            row = next(row for row in table1 if row["profile"] == profile and row["method"] == method)
            ys.append(row["macro_linear_nmse_db"])
            err = None if row["ci_low_db"] is None else [row["macro_linear_nmse_db"] - row["ci_low_db"],
                                                         row["ci_high_db"] - row["macro_linear_nmse_db"]]
            if err is None:
                los.append(np.nan)
                his.append(np.nan)
            else:
                los.append(err[0])
                his.append(err[1])
        ax.errorbar(xs, ys, yerr=[los, his], marker="o", markersize=3.2, linewidth=1.2,
                    capsize=2, label=LABELS.get(method, method), color=colors.get(method, None))
    labels = []
    for profile in profile_order:
        entry = pm.get(profile, {})
        labels.append("%s\n%.1f ns" % (entry.get("letter", profile), entry.get("rms_delay_spread_ns", float("nan"))))
    ax.set_xticks(xs, labels)
    ax.set_xlabel("TGn profile / RMS delay spread")
    ax.set_ylabel("macro NMSE (dB, lower is better)")
    ax.grid(alpha=.25, axis="y")
    ax.legend(fontsize=5.4, ncol=1, frameon=False, loc="upper left")
    fig.tight_layout()
    fig.savefig(out / "fig_headline_nmse_vs_delay.png", dpi=300)
    fig.savefig(out / "fig_headline_nmse_vs_delay.pdf")
    plt.close(fig)
    # Delta figure versus the reference method.
    if a.reference in methods:
        fig, ax = plt.subplots(figsize=(3.5, 2.2))
        for method in methods:
            if method == a.reference:
                continue
            deltas = [next(row for row in gains if row["profile"] == p and row["method"] == method)["plus_db_vs_reference"]
                      for p in profile_order]
            ax.plot(xs, deltas, marker="o", markersize=3, linewidth=1.2,
                    label=("%s vs %s" % (SHORT.get(method, method), SHORT.get(a.reference, a.reference))),
                    color=colors.get(method, None))
        ax.axhline(0, color="black", linewidth=.6)
        ax.set_xticks(xs, [pm.get(p, {}).get("letter", p) for p in profile_order])
        ax.set_xlabel("TGn profile")
        ax.set_ylabel("NMSE improvement (dB)")
        ax.grid(alpha=.25, axis="y")
        ax.legend(fontsize=5.4, frameon=False)
        fig.tight_layout()
        fig.savefig(out / "fig_profile_delta.png", dpi=300)
        fig.savefig(out / "fig_profile_delta.pdf")
        plt.close(fig)
    print(json.dumps(dict(status="completed", out=str(out), methods=methods,
                          table1_all=table1_all, regression=regression), indent=2))


if __name__ == "__main__":
    main()
