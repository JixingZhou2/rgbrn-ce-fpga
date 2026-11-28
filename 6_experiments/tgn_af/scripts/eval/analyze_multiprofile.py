#!/usr/bin/env python3
"""Multi-profile NMSE analysis for RG-BRN channel-estimation evaluation runs.

Reads one or more frozen evaluation run directories (each produced by
'3_simulation/run_eval.py', i.e. containing 'per_sample_errors.csv' with
columns 'sample_id, channel_id, profile, snr_db, <method>:linear_nmse'),
groups the per-sample NMSE by TGn channel profile and SNR, and writes:

  table_model_snr.csv            per profile x method x SNR statistics plus a
                                 clustered 95% bootstrap CI over physical channel_id
  table_model_macro.csv          per profile x method equal-SNR macro NMSE in dB
                                 (+ delta/gain versus an optional reference method)
  fig_nmse_vs_profile.png/.pdf   NMSE(dB) versus TGn model letter A..F annotated
                                 with RMS delay spread (optionally split by SNR band)
  fig_nmse_vs_snr_panels.png/.pdf one panel per method, one curve per profile
  analysis_manifest.json         inputs, per-sample-file hashes, profile mapping,
                                 output hashes and the metric-convention statement

This tool is STANDALONE: it needs only numpy + matplotlib and never imports the
evaluation package. The bootstrap convention is the one implemented in
'3_simulation/paper_experiments/metrics.py' (percentile interval from a clustered
resample of physical channel IDs; ratio-of-sums means in the linear domain),
re-implemented here so the analysis can run without the evaluator.

Example
-------
  python analyze_multiprofile.py --runs eval/repro_b/paper_model__existing_b_test
      eval/repro_b/warm_start__existing_b_test --methods ls RG-BRN warm_start
      --reference-method ls --out eval/repro_b/analysis_combined

Profile labels may be mapped explicitly with --profile-map JSON of the form
  {"tgn_a": {"letter": "A", "rms_delay_spread_ns": 0.0},
   "tgn_b": {"letter": "B", "rms_delay_spread_ns": 15.6}}
Unlisted profiles fall back to a label heuristic ('tgn_a' -> 'A') and the default
RMS-delay-spread table; a profile with no recognisable letter is reported as '?'
with an 'n/a' RMS delay spread instead of aborting.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

TOOL_NAME = "analyze_multiprofile"
TOOL_VERSION = "1.0.0"
SCHEMA_VERSION = 1
NMSE_SUFFIX = ":linear_nmse"
DB_FLOOR = -300.0
CONFIDENCE = 0.95

# RMS delay spreads (ns) of the TGn channel models used by the campaign brief.
DEFAULT_RMS_DELAY_SPREAD_NS = {"A": 0.0, "B": 15.6, "C": 33.4, "D": 50.0, "E": 99.0, "F": 148.9}
LETTER_ORDER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Okabe-Ito colour-blind-friendly palette.
METHOD_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#F0E442", "#000000"]
PROFILE_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000", "#666666", "#8C564B"]
PROFILE_MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*", "<"]
BAND_STYLES = [("-", "o"), ("--", "s"), (":", "^"), ("-.", "D")]

METRIC_CONVENTION = (
    "NMSE per sample is measured on the 52 active legacy L-LTF tones in natural FFT order: "
    "sum(|Hhat-Href|^2 over active tones) / sum(|Href|^2 over active tones), linear and dimensionless. "
    "A per-(profile, method, SNR) row reports the LINEAR MEAN of the per-sample NMSE converted to dB "
    "(10*log10); mean_sample_nmse_db is the mean of per-sample dB values; median_nmse_db and p95_nmse_db "
    "are 10*log10 of the linear median / 95th percentile. MACRO NMSE (dB) = 10*log10(mean over SNR levels "
    "of the per-SNR linear-mean NMSE), i.e. equal SNR weighting independent of sample count. Uncertainty "
    "is a percentile 95% confidence interval from a clustered bootstrap over physical channel_id with N "
    "repetitions: each resample averages channel-cluster error-ratio sums over the resampled counts, so "
    "the sample-mean NMSE and the channel grouping are preserved. This interval measures test-channel "
    "sampling uncertainty only; it is not a training-seed variance and not a cross-validation interval. "
    "Exact-zero ratios are floored at -300 dB for reporting only (the linear value stays zero)."
)


class AnalysisError(ValueError):
    """Raised for user/input problems that should stop the analysis."""


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def db(value):
    """10*log10 with the frozen reporting floor of the reference metric code."""
    values = np.asarray(value, dtype=np.float64)
    return 10.0 * np.log10(np.maximum(values, 10.0 ** (DB_FLOOR / 10.0)))


def sha256_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _fmt(value):
    """CSV float formatting: empty for None/NaN, shortest round-trip repr otherwise."""
    if value is None:
        return ""
    number = float(value)
    if not math.isfinite(number):
        return ""
    if number == 0.0:
        number = 0.0  # normalise -0.0 so CSV gains deltas read as 0.0
    return repr(number)


def normalize_key(text):
    """Profile-map key normalisation: lower case, non-alphanumeric runs collapsed to '_'."""
    return re.sub("[^a-z0-9]+", "_", str(text).strip().lower()).strip("_")


def infer_letter(profile):
    """Best-effort TGn model letter from a profile label (e.g. tgn_a_nlos -> A)."""
    text = str(profile).strip()
    lowered = text.lower()
    match = re.search("tgn[^a-z]*(?:model[^a-z]*)?([a-z])(?![a-z])", lowered)
    if match and match.group(1).upper() in LETTER_ORDER:
        return match.group(1).upper()
    match = re.search("(?:^|[^a-z])model[^a-z]*([a-z])(?![a-z])", lowered)
    if match and match.group(1).upper() in LETTER_ORDER:
        return match.group(1).upper()
    stripped = lowered.strip()
    if len(stripped) == 1 and stripped.upper() in LETTER_ORDER:
        return stripped.upper()
    return None


def load_profile_map(path):
    """Load an optional JSON profile map.

    Accepted shapes (one level of a 'profiles' wrapper is allowed):
      {"tgn_a": {"letter": "A", "rms_delay_spread_ns": 0.0, "name": "TGn-A"},
       "tgn_b": "B",
       "tgn_c": {"model_letter": "C", "rms_delay_spread": 33.4}}
    Unlisted profiles are resolved by the built-in label heuristic and the
    default RMS-delay-spread table; an unresolvable profile is reported with
    model letter '?' instead of failing the analysis.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AnalysisError("cannot read profile map " + str(path) + ": " + str(error)) from error
    if isinstance(raw, dict) and isinstance(raw.get("profiles"), dict):
        raw = raw["profiles"]
    if not isinstance(raw, dict) or not raw:
        raise AnalysisError("profile map " + str(path) + " must be a non-empty JSON object")
    entries = {}
    for key, value in raw.items():
        norm = normalize_key(key)
        if not norm:
            raise AnalysisError("profile map " + str(path) + ": invalid empty profile key " + repr(key))
        letter, rms, name = None, None, None
        if isinstance(value, str):
            letter = value.strip().upper()
        elif isinstance(value, dict):
            for field in ("letter", "model_letter", "model"):
                if value.get(field) is not None:
                    letter = str(value[field]).strip().upper()
                    break
            for field in ("rms_delay_spread_ns", "rms_delay_spread", "rms_ns"):
                if value.get(field) is not None:
                    try:
                        rms = float(value[field])
                    except (TypeError, ValueError) as error:
                        raise AnalysisError("profile map " + str(path) + ": non-numeric RMS spread for "
                                            + repr(key)) from error
                    break
            for field in ("name", "display_name", "label"):
                if value.get(field) is not None:
                    name = str(value[field])
                    break
        else:
            raise AnalysisError("profile map " + str(path) + ": entry for " + repr(key)
                                + " must be a letter string or an object")
        if letter is not None and (len(letter) != 1 or letter not in LETTER_ORDER):
            raise AnalysisError("profile map " + str(path) + ": invalid model letter " + repr(letter)
                                + " for " + repr(key))
        entries[norm] = dict(letter=letter, rms_delay_spread_ns=rms, name=name, map_key=key)
    return entries


def resolve_profile(profile, profile_map):
    """Resolve a data profile label to letter/RMS spread/name with graceful fallbacks."""
    norm = normalize_key(profile)
    entry = profile_map.get(norm)
    source = "profile_map"
    if entry is None and profile_map:
        # tolerate a map key that is a prefix of the dataset label (tgn_b vs tgn_b_nlos)
        for key in sorted(profile_map, key=len, reverse=True):
            if norm.startswith(key + "_"):
                entry = profile_map[key]
                source = "profile_map_prefix"
                break
    if entry is None:
        entry = {}
        source = "label_heuristic"
    letter = entry.get("letter") or infer_letter(profile)
    rms = entry.get("rms_delay_spread_ns")
    if rms is None and letter is not None:
        rms = DEFAULT_RMS_DELAY_SPREAD_NS.get(letter)
    name = entry.get("name") or str(profile)
    if letter is None:
        source = "unmapped"
    elif entry.get("letter") is None:
        source = "label_heuristic"
    return dict(profile=str(profile), letter=letter, rms_delay_spread_ns=rms,
                display_name=name, source=source)


def parse_method_specs(specs):
    """Parse --methods values, each either 'column' or 'column=Display label'."""
    parsed, seen = [], set()
    for spec in specs:
        if "=" in spec:
            column, label = spec.split("=", 1)
            column, label = column.strip(), label.strip()
        else:
            column, label = spec.strip(), spec.strip()
        if not column:
            raise AnalysisError("invalid method specification " + repr(spec))
        if not label:
            label = column
        if column in seen:
            raise AnalysisError("duplicate method column " + repr(column) + " in --methods")
        seen.add(column)
        parsed.append((column, label))
    return parsed


def parse_snr_bands(text):
    """Parse '0-15,20-40' into inclusive [(0.0, 15.0), (20.0, 40.0)] bands."""
    if text is None:
        return []
    bands = []
    for chunk in str(text).split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            low, high = (float(part) for part in chunk.split("-", 1))
        except ValueError as error:
            raise AnalysisError("invalid SNR band " + repr(chunk) + "; expected e.g. 0-15") from error
        if not (math.isfinite(low) and math.isfinite(high) and low <= high):
            raise AnalysisError("invalid SNR band " + repr(chunk))
        bands.append((low, high))
    return bands


def band_label(band):
    low, high = band
    return (str(low) if float(low).is_integer() else str(low)) + "-" + (
        str(high) if float(high).is_integer() else str(high)) + " dB"


# --------------------------------------------------------------------------- #
# input discovery / reading
# --------------------------------------------------------------------------- #
def read_run(run_dir, wanted_columns, warnings):
    """Read one evaluation run directory; return provenance and flat records.

    Record tuple: (method_column, sample_id, channel_id, profile, snr_db, linear_nmse).
    """
    run_dir = Path(run_dir).resolve()
    csv_path = run_dir / "per_sample_errors.csv"
    if not run_dir.is_dir():
        raise AnalysisError("run directory does not exist: " + str(run_dir))
    if not csv_path.is_file():
        raise AnalysisError("missing per_sample_errors.csv in " + str(run_dir))
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        required = ("sample_id", "channel_id", "profile", "snr_db")
        missing = [name for name in required if name not in fields]
        if missing:
            raise AnalysisError(str(csv_path) + ": missing required columns " + str(missing))
        available = [name[: -len(NMSE_SUFFIX)] for name in fields if name.endswith(NMSE_SUFFIX)]
        if not available:
            raise AnalysisError(str(csv_path) + ": no '<method>" + NMSE_SUFFIX
                                + "' columns found; columns were " + str(fields))
        absent = [column for column in wanted_columns if column not in available]
        chosen = [column for column in wanted_columns if column in available]
        if absent:
            warnings.append(run_dir.name + ": method column(s) " + str(absent)
                            + " not present; available " + str(available))
        records = []
        data_rows = 0
        for line_number, row in enumerate(reader, start=2):
            data_rows += 1
            try:
                snr = float(row["snr_db"])
            except (TypeError, ValueError) as error:
                raise AnalysisError(str(csv_path) + ":" + str(line_number)
                                    + ": non-numeric snr_db") from error
            if not math.isfinite(snr):
                raise AnalysisError(str(csv_path) + ":" + str(line_number) + ": non-finite snr_db")
            for column in chosen:
                raw = row.get(column + NMSE_SUFFIX, "")
                if raw is None or raw == "":
                    raise AnalysisError(str(csv_path) + ":" + str(line_number) + ": empty "
                                        + column + NMSE_SUFFIX)
                try:
                    value = float(raw)
                except (TypeError, ValueError) as error:
                    raise AnalysisError(str(csv_path) + ":" + str(line_number) + ": non-numeric "
                                        + column + NMSE_SUFFIX) from error
                if not math.isfinite(value) or value < 0.0:
                    raise AnalysisError(str(csv_path) + ":" + str(line_number) + ": invalid "
                                        + column + NMSE_SUFFIX + "=" + repr(raw)
                                        + " (must be finite and non-negative)")
                records.append((column, row["sample_id"], row["channel_id"], row["profile"], snr, value))
    return dict(
        run_dir=str(run_dir),
        csv_path=str(csv_path),
        csv_sha256=sha256_file(csv_path),
        csv_bytes=csv_path.stat().st_size,
        row_count=data_rows,
        methods_available=available,
        methods_used=chosen,
        methods_absent=absent,
    ), records


def dedupe_records(per_run_records, warnings):
    """Drop duplicated (sample_id, profile, method) rows across runs (e.g. a shared LS).

    The first run wins. Exactly equal duplicates (shared deterministic baselines)
    are counted; conflicting values are kept-first and reported.
    """
    kept, seen = [], {}
    duplicates_ignored, conflicts = 0, []
    for run_index, (info, records) in enumerate(per_run_records):
        for method, sample_id, channel_id, profile, snr, value in records:
            key = (sample_id, profile, method)
            previous = seen.get(key)
            if previous is not None:
                previous_value = previous[0]
                same = abs(previous_value - value) <= 1e-12 * max(1.0, abs(previous_value))
                duplicates_ignored += 1
                if not same:
                    conflicts.append(dict(
                        method=method, sample_id=sample_id, profile=profile,
                        kept_run=per_run_records[previous[1]][0]["run_dir"],
                        kept_value=previous_value,
                        dropped_run=info["run_dir"], dropped_value=value))
                continue
            seen[key] = (value, run_index)
            kept.append((method, sample_id, channel_id, profile, snr, value))
    if duplicates_ignored:
        warnings.append("ignored " + str(duplicates_ignored)
                        + " duplicate (sample_id, profile, method) row(s) across runs "
                          "(first run wins); this keeps a shared baseline from being counted twice")
    if conflicts:
        warnings.append(str(len(conflicts)) + " duplicate row(s) had DIFFERENT values across runs; "
                        "first run kept. Examples: " + json.dumps(conflicts[:3]))
    return kept, dict(duplicates_ignored=duplicates_ignored, conflicts=conflicts)


# --------------------------------------------------------------------------- #
# aggregation
# --------------------------------------------------------------------------- #
def cluster_interval(ratios, channel_ids, repetitions, seed):
    """Percentile 95% CI for the linear mean, resampling physical channels.

    Mirrors the paired-bootstrap convention of paper_experiments.metrics: ratios
    are aggregated per channel cluster, a resample draws channels with
    replacement, and the statistic is the ratio of resampled error sums to
    resampled counts (so the sample-mean NMSE and channel grouping are kept).
    """
    ratios = np.asarray(ratios, dtype=np.float64)
    groups, inverse = np.unique(np.asarray(channel_ids), return_inverse=True)
    result = dict(bootstrap_unit="physical_channel_id", independent_clusters=int(len(groups)),
                  bootstrap_repetitions=int(repetitions), confidence_level=CONFIDENCE,
                  nmse_ci_low_db=None, nmse_ci_high_db=None)
    if repetitions < 1 or len(groups) < 2:
        return result
    sums = np.bincount(inverse, weights=ratios, minlength=len(groups))
    counts = np.bincount(inverse, minlength=len(groups))
    rng = np.random.default_rng(seed)
    means = []
    for start in range(0, repetitions, 32):
        size = min(32, repetitions - start)
        ids = rng.integers(0, len(groups), size=(size, len(groups)))
        denominator = counts[ids].sum(axis=1)
        means.extend(db(sums[ids].sum(axis=1) / denominator).tolist())
    alpha = (1.0 - CONFIDENCE) / 2.0
    low, high = np.quantile(np.asarray(means, dtype=np.float64), [alpha, 1.0 - alpha])
    result.update(nmse_ci_low_db=float(low), nmse_ci_high_db=float(high))
    return result


def aggregate_by_snr(records, profile_lookup, method_labels, method_order, repetitions, seed):
    """Group per-sample errors by (method, profile, SNR) and summarise."""
    groups = {}
    for method, sample_id, channel_id, profile, snr, value in records:
        groups.setdefault((method, profile, snr), []).append((value, channel_id))
    rank = {profile: index for index, profile in enumerate(profile_lookup)}
    method_rank = {column: index for index, column in enumerate(method_order)}
    rows = []
    for key in sorted(groups, key=lambda item: (method_rank[item[0]], rank[item[1]], item[2])):
        method, profile, snr = key
        values = np.asarray([item[0] for item in groups[key]], dtype=np.float64)
        channels = np.asarray([item[1] for item in groups[key]])
        interval = cluster_interval(values, channels, repetitions, seed)
        rows.append(dict(
            profile=profile,
            model_letter=profile_lookup[profile]["letter"] or "?",
            rms_delay_spread_ns=_fmt(profile_lookup[profile]["rms_delay_spread_ns"]),
            method=method_labels[method],
            snr_db=float(snr),
            count=int(values.size),
            linear_mean_nmse_db=float(db(values.mean())),
            mean_sample_nmse_db=float(db(values).mean()),
            median_nmse_db=float(db(np.median(values))),
            p95_nmse_db=float(db(np.quantile(values, 0.95))),
            nmse_ci_low_db=_fmt(interval["nmse_ci_low_db"]),
            nmse_ci_high_db=_fmt(interval["nmse_ci_high_db"]),
            unique_channels=int(interval["independent_clusters"]),
            bootstrap_repetitions=int(repetitions),
            method_column=method,
            profile_name=profile_lookup[profile]["display_name"],
        ))
    return rows


def aggregate_macro(snr_rows, profile_lookup, method_labels, method_order, reference_column):
    """Equal-SNR macro NMSE per (profile, method), plus deltas versus a reference."""
    grouped = {}
    for row in snr_rows:
        grouped.setdefault((row["method_column"], row["profile"]), []).append(row)
    rank = {profile: index for index, profile in enumerate(profile_lookup)}
    method_rank = {column: index for index, column in enumerate(method_order)}
    macros = {}
    for key, rows in grouped.items():
        linear_means = np.asarray([10.0 ** (row["linear_mean_nmse_db"] / 10.0) for row in rows],
                                  dtype=np.float64)
        macro_linear = float(linear_means.mean())
        macros[key] = dict(macro_linear=macro_linear, macro_db=float(db(macro_linear)),
                           snr_count=len(rows),
                           sample_count=int(sum(row["count"] for row in rows)),
                           unique_channels=int(sum(row["unique_channels"] for row in rows)),
                           snr_levels=";".join(str(row["snr_db"]) for row in
                                               sorted(rows, key=lambda item: item["snr_db"])))
    output = []
    for key in sorted(macros, key=lambda item: (method_rank[item[0]], rank[item[1]])):
        method, profile = key
        info = dict(
            profile=profile,
            model_letter=profile_lookup[profile]["letter"] or "?",
            rms_delay_spread_ns=_fmt(profile_lookup[profile]["rms_delay_spread_ns"]),
            method=method_labels[method],
            snr_count=macros[key]["snr_count"],
            snr_levels=macros[key]["snr_levels"],
            sample_count=macros[key]["sample_count"],
            unique_channels=macros[key]["unique_channels"],
            macro_linear_nmse=macros[key]["macro_linear"],
            macro_linear_nmse_db=macros[key]["macro_db"],
            method_column=method,
            profile_name=profile_lookup[profile]["display_name"],
        )
        reference = macros.get((reference_column, profile)) if reference_column else None
        if reference is None:
            info.update(reference_method="", delta_vs_ref_db="", gain_vs_ref_db="")
        else:
            delta = macros[key]["macro_db"] - reference["macro_db"]
            info.update(reference_method=method_labels.get(reference_column, reference_column),
                        delta_vs_ref_db=_fmt(delta), gain_vs_ref_db=_fmt(-delta))
        output.append(info)
    return output


def aggregate_band_macro(snr_rows, bands, profile_lookup, method_labels, method_order):
    """Macro per (method, band, profile): equal-SNR mean of the per-SNR linear means in the band."""
    output = {}
    for band_index, band in enumerate(bands):
        low, high = band
        grouped = {}
        for row in snr_rows:
            if low <= row["snr_db"] <= high:
                grouped.setdefault((row["method_column"], row["profile"]), []).append(row)
        for (method, profile), rows in grouped.items():
            linear_means = np.asarray([10.0 ** (row["linear_mean_nmse_db"] / 10.0) for row in rows],
                                      dtype=np.float64)
            output[(method, profile, band_index)] = float(db(linear_means.mean()))
    return output


# --------------------------------------------------------------------------- #
# output helpers
# --------------------------------------------------------------------------- #
def write_csv(path, rows, fieldnames):
    path = Path(path)
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _matplotlib():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.size": 7.0,
        "axes.labelsize": 7.0,
        "axes.titlesize": 7.0,
        "xtick.labelsize": 6.3,
        "ytick.labelsize": 6.3,
        "legend.fontsize": 6.0,
        "axes.linewidth": 0.6,
        "grid.linewidth": 0.4,
        "lines.linewidth": 1.0,
        "lines.markersize": 3.0,
        "savefig.dpi": 220,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.02,
        "pdf.fonttype": 42,
    })
    return plt


def _profile_axis_labels(profile_lookup):
    labels = []
    for profile in profile_lookup:
        info = profile_lookup[profile]
        letter = info["letter"] or "?"
        rms = info["rms_delay_spread_ns"]
        spread = "n/a" if rms is None else (str(float(rms)) + " ns")
        labels.append(letter + chr(10) + spread)
    return labels


def figure_nmse_vs_profile(path_stem, macro_rows, band_macros, bands, profile_lookup,
                           method_order, method_labels, dpi, title=None):
    plt = _matplotlib()
    positions = np.arange(1, len(profile_lookup) + 1, dtype=np.float64)
    method_index = {column: index for index, column in enumerate(method_order)}
    profile_index = {profile: index for index, profile in enumerate(profile_lookup)}
    fig, ax = plt.subplots(figsize=(3.45, 2.75))
    if bands:
        plotted = 0
        for band_index, band in enumerate(bands):
            linestyle, marker = BAND_STYLES[band_index % len(BAND_STYLES)]
            for method in method_order:
                xs, ys = [], []
                for profile in profile_lookup:
                    value = band_macros.get((method, profile, band_index))
                    xs.append(positions[profile_index[profile]])
                    ys.append(np.nan if value is None else value)
                color = METHOD_COLORS[method_index[method] % len(METHOD_COLORS)]
                ax.plot(xs, ys, linestyle=linestyle, marker=marker, color=color, markersize=3.0,
                        label=method_labels[method] + ", " + band_label(band))
                plotted += 1
        if plotted == 0:
            raise AnalysisError("no SNR samples fall inside the requested --snr-bands")
    else:
        for method in method_order:
            xs, ys = [], []
            for profile in profile_lookup:
                row = next((item for item in macro_rows
                            if item["method_column"] == method and item["profile"] == profile), None)
                xs.append(positions[profile_index[profile]])
                ys.append(np.nan if row is None else float(row["macro_linear_nmse_db"]))
            color = METHOD_COLORS[method_index[method] % len(METHOD_COLORS)]
            marker = PROFILE_MARKERS[method_index[method] % len(PROFILE_MARKERS)]
            ax.plot(xs, ys, marker=marker, color=color, label=method_labels[method])
    ax.set_xticks(positions)
    ax.set_xticklabels(_profile_axis_labels(profile_lookup))
    ax.set_xlabel("TGn channel model / RMS delay spread")
    ax.set_ylabel("NMSE (dB, linear mean)")
    ax.grid(alpha=0.25)
    ax.legend(fontsize=5.9, ncol=2 if bands else 1, frameon=True, framealpha=0.9, loc="best")
    if title:
        ax.set_title(title, fontsize=6.8)
    for suffix in ("png", "pdf"):
        fig.savefig(path_stem + "." + suffix, dpi=dpi)
    plt.close(fig)
    return [path_stem + ".png", path_stem + ".pdf"]


def figure_nmse_vs_snr_panels(path_stem, snr_rows, profile_lookup, method_order, method_labels,
                              dpi, title=None):
    plt = _matplotlib()
    methods = list(method_order)
    columns = 1 if len(methods) <= 3 else 2
    rows = int(math.ceil(len(methods) / columns))
    fig, axes = plt.subplots(rows, columns, figsize=(3.45 if columns == 1 else 7.0, 2.05 * rows),
                             sharex=True, sharey=True, squeeze=False)
    profile_index = {profile: index for index, profile in enumerate(profile_lookup)}
    by_key = {}
    for row in snr_rows:
        by_key.setdefault((row["method_column"], row["profile"]), []).append(row)
    for index, method in enumerate(methods):
        ax = axes[index // columns][index % columns]
        for profile in profile_lookup:
            entries = sorted(by_key.get((method, profile), []), key=lambda item: item["snr_db"])
            if not entries:
                continue
            x = [row["snr_db"] for row in entries]
            y = [row["linear_mean_nmse_db"] for row in entries]
            slot = profile_index[profile]
            ax.plot(x, y, color=PROFILE_COLORS[slot % len(PROFILE_COLORS)],
                    marker=PROFILE_MARKERS[slot % len(PROFILE_MARKERS)],
                    label=profile_lookup[profile]["letter"] or profile_lookup[profile]["display_name"])
        ax.set_title(method_labels[method])
        ax.grid(alpha=0.25)
        if index // columns == rows - 1:
            ax.set_xlabel("SNR (dB)")
        if index % columns == 0:
            ax.set_ylabel("NMSE (dB)")
        if index == 0:
            ax.legend(fontsize=5.6, ncol=2, frameon=True, framealpha=0.9, loc="best",
                      title="TGn model", title_fontsize=5.6)
    for index in range(len(methods), rows * columns):
        axes[index // columns][index % columns].set_visible(False)
    if title:
        fig.suptitle(title, fontsize=6.8)
    fig.tight_layout()
    for suffix in ("png", "pdf"):
        fig.savefig(path_stem + "." + suffix, dpi=dpi)
    plt.close(fig)
    return [path_stem + ".png", path_stem + ".pdf"]


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def build_parser():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", nargs="+", required=True, type=Path, metavar="DIR",
                        help="one or more evaluation run directories containing per_sample_errors.csv")
    parser.add_argument("--out", required=True, type=Path,
                        help="new output directory (must not exist)")
    parser.add_argument("--methods", "--method-labels", nargs="+", default=None,
                        metavar="COL[=LABEL]",
                        help="method column(s) to analyse, optionally renamed with column=Label; "
                             "default: every '<method>:linear_nmse' column found, in run order")
    parser.add_argument("--reference-method", default=None, metavar="COL",
                        help="method column (or display label) used as the reference for delta/gain")
    parser.add_argument("--profile-map", type=Path, default=None,
                        help="optional JSON mapping profile label -> "
                             "{letter, rms_delay_spread_ns, name}")
    parser.add_argument("--snr-bands", default=None, metavar="LOW-HIGH[,LOW-HIGH]",
                        help="optional SNR bands for fig_nmse_vs_profile, e.g. 0-15,20-40")
    parser.add_argument("--bootstrap", type=int, default=1000,
                        help="clustered bootstrap repetitions over channel_id (default 1000)")
    parser.add_argument("--bootstrap-seed", type=int, default=20261002,
                        help="bootstrap RNG seed (default 20261002, the frozen metric seed)")
    parser.add_argument("--dpi", type=int, default=220,
                        help="figure DPI (>=200 enforced; default 220)")
    parser.add_argument("--title", default=None, help="optional figure title")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    warnings = []
    try:
        if args.out.exists():
            parser.error("refusing to overwrite an existing output directory: " + str(args.out))
        if args.dpi < 200:
            parser.error("--dpi must be >= 200 for publication figures")
        if args.bootstrap < 0:
            parser.error("--bootstrap must be >= 0")
        dpi = max(200, args.dpi)
        bands = parse_snr_bands(args.snr_bands)

        # ---- discover method columns --------------------------------------
        candidate_columns = []
        for run_dir in args.runs:
            run_dir = Path(run_dir)
            csv_path = run_dir.resolve() / "per_sample_errors.csv" if run_dir.is_dir() else None
            if csv_path is None or not csv_path.is_file():
                raise AnalysisError("missing per_sample_errors.csv in " + str(run_dir))
            with csv_path.open(newline="", encoding="utf-8") as handle:
                header = next(csv.reader(handle), [])
            for name in header:
                if name.endswith(NMSE_SUFFIX):
                    column = name[: -len(NMSE_SUFFIX)]
                    if column not in candidate_columns:
                        candidate_columns.append(column)
        if args.methods:
            method_specs = parse_method_specs(args.methods)
        else:
            method_specs = [(column, column) for column in candidate_columns]
        wanted = [column for column, label in method_specs]
        missing_everywhere = [column for column in wanted if column not in candidate_columns]
        if missing_everywhere:
            raise AnalysisError("method column(s) " + str(missing_everywhere)
                                + " not found in any run; available: " + str(candidate_columns))
        if len(wanted) < 1:
            raise AnalysisError("no method columns selected")

        run_infos, per_run_records = [], []
        for run_dir in args.runs:
            info, records = read_run(run_dir, wanted, warnings)
            run_infos.append(info)
            per_run_records.append((info, records))

        records, dedupe_info = dedupe_records(per_run_records, warnings)
        if not records:
            raise AnalysisError("no per-sample NMSE records were read")

        method_labels = {column: label for column, label in method_specs}
        present_columns = [column for column in wanted if any(row[0] == column for row in records)]
        if not present_columns:
            raise AnalysisError("none of the selected method columns contains data")
        for column in wanted:
            if column not in present_columns:
                warnings.append("method column " + repr(column) + " has no rows in any run")
        method_order = present_columns

        # ---- profile resolution -------------------------------------------
        profile_map = load_profile_map(args.profile_map) if args.profile_map else {}
        profiles_seen = []
        for row in records:
            if row[3] not in profiles_seen:
                profiles_seen.append(row[3])
        profile_lookup = {profile: resolve_profile(profile, profile_map) for profile in profiles_seen}

        def profile_sort_key(profile):
            info = profile_lookup[profile]
            letter = info["letter"]
            known = isinstance(letter, str) and letter in LETTER_ORDER
            rank = LETTER_ORDER.index(letter) if known else len(LETTER_ORDER)
            return (rank, profiles_seen.index(profile))

        profile_lookup = {profile: profile_lookup[profile]
                          for profile in sorted(profile_lookup, key=profile_sort_key)}
        for profile, info in profile_lookup.items():
            if info["source"] == "unmapped":
                warnings.append("profile " + repr(profile) + " has no map entry and no recognisable "
                                "model letter; plotted as '?' with RMS delay spread 'n/a'")
        for key in profile_map:
            matched = False
            for profile in profiles_seen:
                norm = normalize_key(profile)
                if norm == key or norm.startswith(key + "_"):
                    matched = True
                    break
            if not matched:
                warnings.append("profile-map entry " + repr(key) + " matched no profile in the input runs")

        # ---- reference method ----------------------------------------------
        reference_column = None
        if args.reference_method:
            by_label = {label: column for column, label in method_labels.items()}
            reference_column = (args.reference_method if args.reference_method in method_order
                                else by_label.get(args.reference_method))
            if reference_column is None or reference_column not in method_order:
                raise AnalysisError("--reference-method " + repr(args.reference_method)
                                    + " does not name a selected method; selected columns: "
                                    + str(method_order))
        reference_label = method_labels.get(reference_column, "") if reference_column else ""

        # ---- aggregation ----------------------------------------------------
        snr_rows = aggregate_by_snr(records, profile_lookup, method_labels, method_order,
                                    args.bootstrap, args.bootstrap_seed)
        macro_rows = aggregate_macro(snr_rows, profile_lookup, method_labels, method_order,
                                     reference_column)
        band_macros = aggregate_band_macro(snr_rows, bands, profile_lookup, method_labels, method_order)

        snr_fieldnames = ["profile", "model_letter", "rms_delay_spread_ns", "method", "snr_db",
                          "count", "linear_mean_nmse_db", "mean_sample_nmse_db", "median_nmse_db",
                          "p95_nmse_db", "nmse_ci_low_db", "nmse_ci_high_db", "unique_channels",
                          "bootstrap_repetitions", "method_column", "profile_name"]
        macro_fieldnames = ["profile", "model_letter", "rms_delay_spread_ns", "method", "snr_count",
                            "snr_levels", "sample_count", "unique_channels", "macro_linear_nmse",
                            "macro_linear_nmse_db", "reference_method", "delta_vs_ref_db",
                            "gain_vs_ref_db", "method_column", "profile_name"]

        # ---- write ----------------------------------------------------------
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=False)
        outputs = {}

        def register(path):
            path = Path(path)
            outputs[path.name] = dict(sha256=sha256_file(path), bytes=path.stat().st_size)
            return path

        register(write_csv(out / "table_model_snr.csv", snr_rows, snr_fieldnames))
        register(write_csv(out / "table_model_macro.csv", macro_rows, macro_fieldnames))
        figure_paths = figure_nmse_vs_profile(
            str(out / "fig_nmse_vs_profile"), macro_rows, band_macros, bands, profile_lookup,
            method_order, method_labels, dpi, title=args.title)
        figure_paths += figure_nmse_vs_snr_panels(
            str(out / "fig_nmse_vs_snr_panels"), snr_rows, profile_lookup, method_order,
            method_labels, dpi, title=args.title)
        for figure_path in figure_paths:
            register(figure_path)

        # ---- manifest -------------------------------------------------------
        import matplotlib
        profile_mapping_used = {}
        for profile in profile_lookup:
            info = profile_lookup[profile]
            profile_mapping_used[profile] = {
                "model_letter": info["letter"] or "?",
                "rms_delay_spread_ns": info["rms_delay_spread_ns"],
                "display_name": info["display_name"],
                "source": info["source"],
            }
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "tool_sha256": sha256_file(Path(__file__).resolve()),
            "generated_utc": datetime.now(timezone.utc).isoformat(),
            "command_line": [sys.executable] + list(sys.argv),
            "metric_convention": METRIC_CONVENTION,
            "environment": dict(python=sys.version.split()[0], numpy=np.__version__,
                                matplotlib=matplotlib.__version__),
            "inputs": run_infos,
            "methods": [dict(column=column, label=method_labels[column]) for column in method_order],
            "reference_method": (dict(column=reference_column, label=reference_label)
                                 if reference_column else None),
            "profile_order": list(profile_lookup),
            "profile_mapping_used": profile_mapping_used,
            "profile_map": ({"path": str(Path(args.profile_map).resolve()),
                             "sha256": sha256_file(args.profile_map),
                             "entries": len(profile_map)}
                            if args.profile_map else {"path": None, "entries": 0}),
            "default_rms_delay_spread_ns": DEFAULT_RMS_DELAY_SPREAD_NS,
            "snr_levels": sorted({row["snr_db"] for row in snr_rows}),
            "snr_bands": [dict(low=low, high=high, label=band_label((low, high)))
                          for low, high in bands],
            "bootstrap": dict(unit="physical_channel_id", repetitions=args.bootstrap,
                              seed=args.bootstrap_seed, confidence_level=CONFIDENCE,
                              reporting_db_floor=DB_FLOOR),
            "counts": dict(records_used=len(records),
                           samples=len({row[1] for row in records}),
                           profiles=len(profile_lookup), methods=len(method_order),
                           snr_rows=len(snr_rows), macro_rows=len(macro_rows),
                           duplicates_ignored=dedupe_info["duplicates_ignored"],
                           duplicate_conflicts=len(dedupe_info["conflicts"])),
            "duplicate_conflicts": dedupe_info["conflicts"],
            "warnings": warnings,
            "outputs": outputs,
            "manifest_written_last": True,
            "output_hashes_exclude_manifest": True,
        }
        (out / "analysis_manifest.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
    except AnalysisError as error:
        print("analyze_multiprofile: error: " + str(error), file=sys.stderr)
        return 2

    # ---- console summary ----------------------------------------------------
    print("wrote " + str(out.resolve()))
    print("  methods : " + str([method_labels[column] for column in method_order]))
    print("  profiles: " + str([(profile_lookup[profile]["letter"] or "?", profile)
                               for profile in profile_lookup]))
    print("  reference method: " + (reference_label if reference_column else "(none)"))
    print("  macro NMSE (dB, equal-SNR):")
    header = "    " + "profile".ljust(16) + " " + "letter".ljust(6) + " "
    header += " ".join(method_labels[column].rjust(14) for column in method_order)
    print(header)
    for profile in profile_lookup:
        cells = []
        for column in method_order:
            row = next((item for item in macro_rows
                        if item["method_column"] == column and item["profile"] == profile), None)
            cells.append("" if row is None else format(row["macro_linear_nmse_db"], ".4f"))
        line = "    " + profile.ljust(16) + " " + (profile_lookup[profile]["letter"] or "?").ljust(6) + " "
        line += " ".join(cell.rjust(14) for cell in cells)
        print(line)
    print("  warnings: " + str(len(warnings)) + " (see analysis_manifest.json)")
    for warning in warnings[:8]:
        print("    - " + warning)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
