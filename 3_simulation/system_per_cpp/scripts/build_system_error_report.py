"""Build an immutable progress report from completed full-receiver job counts.

Only config.json, cases.json and job_results/*.json are campaign inputs. A
pending simulation is never counted as a failed packet. Completed simulations
include every transmitted slot in PER, including slots with no receiver output.
Payload BER is conditional on indexed observable bits; coverage is always shown.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from paper_experiments.system_error_metrics import _bootstrap, wilson_interval, zero_error_upper

LABELS = {"ls": "LS", "original_openwifi": "Original openwifi CE",
          "ls_smooth": "LS + 3-tap smoothing", "binary_cpp": "BNN C++"}
METHOD_MODES = {"ls": 0, "original_openwifi": -1, "ls_smooth": 3, "binary_cpp": 1}
COLORS = {"ls": "#444444", "original_openwifi": "#B66A15", "ls_smooth": "#24916A", "binary_cpp": "#2468B4"}
MARKERS = {"ls": "o", "original_openwifi": "s", "ls_smooth": "^", "binary_cpp": "D"}
NATIVE_COMPARISON_NOTE = "System comparison: Original uses HT-LTF + smoothing; LS/BNN use paired L-LTF."
GROUP_KEYS = ("scenario", "mcs", "snr_db", "method")
COUNT_KEYS = ("packet_error", "payload_bit_errors", "payload_observed_bits", "payload_transmitted_bits")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    data = Path(path).read_bytes()
    return json.loads(data.decode("utf-8-sig")), data


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def write_csv(path, rows, preferred=()):
    fields = list(preferred) + sorted(set().union(*(r.keys() for r in rows)) - set(preferred)) if rows else list(preferred)
    with Path(path).open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value
                             for key, value in row.items()})


def _int_count(value, name):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def collect_counts(run_dir):
    """Snapshot source bytes once and validate every completed packet identity."""
    run = Path(run_dir).resolve()
    config, config_bytes = read_json(run / "config.json")
    cases, cases_bytes = read_json(run / "cases.json")
    declared = config["methods"]
    if not isinstance(declared, dict) or not declared or set(declared) - set(LABELS):
        raise ValueError("Expected a declared method-to-mode map for LS, original_openwifi, binary_cpp or historical ls_smooth")
    for method, mode in declared.items():
        if not isinstance(mode, int) or isinstance(mode, bool) or mode != METHOD_MODES[method]:
            raise ValueError(f"Method/mode identity mismatch: {method} requires {METHOD_MODES[method]}, got {mode!r}")
    methods = list(declared)
    case_map = {c["case_id"]: c for c in cases}
    if not cases or len(case_map) != len(cases):
        raise ValueError("Expected a nonempty cases list with distinct case_id values")
    for case in cases:
        if _int_count(case["packet_count"], "case packet_count") <= 0 or not np.isfinite(case["snr_db"]):
            raise ValueError("Cases require positive packet counts and finite SNR")
        if not re.fullmatch(r"[0-9a-f]{64}", str(case.get("manifest_sha256", ""))):
            raise ValueError("Each case requires its recorded packet-manifest SHA256")
    source_bytes = {"config.json": config_bytes, "cases.json": cases_bytes}
    expected = {f"{method}__{c['case_id']}": (method, c) for method in methods for c in cases}
    records, completed = [], {}
    statuses = {}
    identities = set()
    for path in sorted((run / "job_results").glob("*.json")):
        job, raw = read_json(path)
        source_bytes[f"job_results/{path.name}"] = raw
        if path.stem not in expected:
            raise ValueError(f"Unexpected job result outside config/cases: {path.name}")
        method, case = expected[path.stem]
        statuses[path.stem] = job.get("status", "unknown")
        if job.get("status") != "completed":
            continue
        for field, value in (("method", method), ("mode", declared[method]), ("case_id", case["case_id"]),
                             ("scenario", case["scenario"]), ("mcs", case["mcs"]), ("snr_db", case["snr_db"])):
            if job.get(field) != value or (field == "mode" and (not isinstance(job.get(field), int) or isinstance(job.get(field), bool))):
                raise ValueError(f"Job/case metadata mismatch: {path.name}: {field}")
        if job.get("packet_manifest_sha256") != case.get("manifest_sha256"):
            raise ValueError(f"Packet-manifest binding mismatch: {path.name}")
        packet_rows = job["metrics"]["per_packet"]
        if len(packet_rows) != case["packet_count"] or job["packet_count"] != case["packet_count"]:
            raise ValueError(f"Completed job does not account for every transmitted slot: {path.name}")
        for row in packet_rows:
            for field, value in (("method", method), ("mode", declared[method])):
                if field in row and (row[field] != value or (field == "mode" and (not isinstance(row[field], int) or isinstance(row[field], bool)))):
                    raise ValueError(f"Per-packet method identity mismatch: {path.name}: {field}")
            for key in COUNT_KEYS:
                _int_count(row[key], key)
            if row["packet_error"] not in (0, 1):
                raise ValueError("packet_error must be 0 or 1")
            if "packet_success" in row and bool(row["packet_success"]) == bool(row["packet_error"]):
                raise ValueError("packet_success and packet_error disagree")
            if row["payload_bit_errors"] > row["payload_observed_bits"] or row["payload_observed_bits"] > row["payload_transmitted_bits"]:
                raise ValueError("Require bit_errors <= observed_bits <= transmitted_bits")
            if row["payload_transmitted_bits"] <= 0 or row["payload_transmitted_bits"] % 8 or row["payload_observed_bits"] % 8:
                raise ValueError("Payload counts must describe positive transmitted bytes and observed bytes")
            if row["packet_error"] == 0 and (row["payload_bit_errors"] or row["payload_observed_bits"] != row["payload_transmitted_bits"]):
                raise ValueError("A successful packet requires all payload bits to match")
            if int(row["mcs"]) != int(case["mcs"]):
                raise ValueError("Per-packet MCS differs from case")
            if not row.get("packet_id") or not row.get("cluster_id"):
                raise ValueError("Packet and cluster identity are required for aggregation")
            identity = (case["scenario"], case["mcs"], case["snr_db"], method, str(row["packet_id"]))
            if identity in identities:
                raise ValueError("Duplicate packet identity within a scenario/MCS/SNR/method")
            identities.add(identity)
            record = dict(row, scenario=case["scenario"], snr_db=case["snr_db"], method=method, mode=declared[method],
                          case_id=case["case_id"], job_id=path.stem, source_result_file=f"job_results/{path.name}",
                          source_result_sha256=digest(raw))
            # Authoritative ratios are reconstructed from counts, never trusted
            # from a stale per-job or per-packet rate field.
            observed, sent = record["payload_observed_bits"], record["payload_transmitted_bits"]
            record.update(payload_ber=record["payload_bit_errors"] / observed if observed else None,
                          payload_coverage=observed / sent)
            records.append(record)
        completed[path.stem] = job
    jobs = []
    for job_id, (method, case) in sorted(expected.items()):
        done = job_id in completed
        jobs.append(dict(job_id=job_id, method=method, mode=declared[method], case_id=case["case_id"],
                         scenario=case["scenario"], mcs=case["mcs"], snr_db=case["snr_db"],
                         status="completed" if done else statuses.get(job_id, "pending"),
                         planned_packets=case["packet_count"], completed_packets=case["packet_count"] if done else 0,
                         wall_seconds=completed[job_id].get("wall_seconds") if done else None))
    return config, cases, records, jobs, source_bytes


def summarize_counts(records, jobs, *, bootstrap_replicates=2000, seed=1, group_keys=GROUP_KEYS):
    if not isinstance(bootstrap_replicates, int) or bootstrap_replicates < 0:
        raise ValueError("bootstrap_replicates must be a nonnegative integer")
    grouped, planned = {}, {}
    for job in jobs:
        key = tuple(job[name] for name in group_keys)
        plan = planned.setdefault(key, {"planned_packets": 0, "planned_jobs": 0, "completed_jobs": 0})
        plan["planned_packets"] += job["planned_packets"]
        plan["planned_jobs"] += 1
        plan["completed_jobs"] += job["status"] == "completed"
    for row in records:
        grouped.setdefault(tuple(row[name] for name in group_keys), []).append(row)
    summary = []
    for key, plan in sorted(planned.items()):
        rows = grouped.get(key, [])
        n, errors = len(rows), sum(r["packet_error"] for r in rows)
        bits = sum(r["payload_observed_bits"] for r in rows)
        sent = sum(r["payload_transmitted_bits"] for r in rows)
        bit_errors = sum(r["payload_bit_errors"] for r in rows)
        ci = wilson_interval(errors, n) if n else {"lower": None, "upper": None}
        ber_ci = _bootstrap(rows, "payload_bit_errors", "payload_observed_bits", bootstrap_replicates, seed)
        result = dict(zip(group_keys, key))
        result.update(plan, status="complete" if n == plan["planned_packets"] else "partial" if n else "pending",
                      transmitted_packets=n, packet_errors=errors, packet_successes=n-errors,
                      completion_fraction=n / plan["planned_packets"], per=errors / n if n else None,
                      per_wilson95_lower=ci["lower"], per_wilson95_upper=ci["upper"],
                      per_zero_error_upper95_one_sided=zero_error_upper(n) if n and errors == 0 else None,
                      payload_bit_errors=bit_errors, payload_observed_bits=bits, payload_transmitted_bits=sent,
                      payload_missing_bits=sent-bits, payload_ber=bit_errors / bits if bits else None,
                      payload_coverage=bits / sent if sent else None,
                      payload_zero_errors_observed=bool(bits and bit_errors == 0),
                      payload_ber_ci95_lower=ber_ci["lower"], payload_ber_ci95_upper=ber_ci["upper"],
                      payload_ber_ci_method=ber_ci["method"],
                      payload_ber_ci_unavailable_reason=ber_ci.get("unavailable_reason"),
                      payload_ber_ci_valid_replicates=ber_ci["valid_replicates"],
                      independent_clusters=ber_ci["clusters"],
                      payload_lengths_bytes=sorted({r["payload_transmitted_bits"] // 8 for r in rows}),
                      psdu_lengths_bytes=sorted({r["payload_transmitted_bits"] // 8 + 4 for r in rows}),
                      per_denominator="all transmitted slots of completed simulations; pending simulations excluded",
                      ber_denominator="observed indexed payload bits only; missing bits not imputed")
        for field in ("detected", "preamble_detected", "header_ok", "psdu_complete", "psdu_matches_tx", "fcs_pass"):
            result[field + "_packets"] = sum(bool(row.get(field, False)) for row in rows)
        summary.append(result)
    return summary


def summarize_profiles(records, jobs, config, *, bootstrap_replicates=2000, seed=1):
    """Stratify the declared balanced six-profile experiment, never AWGN.

    Planned profile denominators follow the runner's balanced-batch contract.
    Completed batches are checked against this contract before any rate is used.
    """
    mixed_jobs = [job for job in jobs if job["scenario"] == "six_profile_mix"]
    if not mixed_jobs:
        return []
    profiles = list(config.get("profiles", []))
    if len(profiles) != 6 or len(set(profiles)) != 6:
        raise ValueError("Six-profile reporting requires six distinct configured profiles")
    mixed_records = [row for row in records if row["scenario"] == "six_profile_mix"]
    by_job = {}
    for row in mixed_records:
        if row.get("profile") not in profiles:
            raise ValueError("Mixed-scenario packet profile is missing or outside config")
        counts = by_job.setdefault(row["job_id"], {profile: 0 for profile in profiles})
        counts[row["profile"]] += 1
    profile_jobs = []
    for job in mixed_jobs:
        if job["planned_packets"] % 6:
            raise ValueError("Profile denominators require declared balanced six-profile batches")
        planned = job["planned_packets"] // 6
        if job["status"] == "completed" and any(by_job.get(job["job_id"], {}).get(profile, 0) != planned for profile in profiles):
            raise ValueError("Completed batch does not contain its balanced per-profile packet counts")
        for profile in profiles:
            profile_jobs.append(dict(job, profile=profile, planned_packets=planned,
                                     completed_packets=planned if job["status"] == "completed" else 0))
    result = summarize_counts(mixed_records, profile_jobs, bootstrap_replicates=bootstrap_replicates,
                              seed=seed, group_keys=("scenario", "profile", "mcs", "snr_db", "method"))
    for row in result:
        row.update(small_sample=row["transmitted_packets"] < 30,
                   profile_weight_in_balanced_mixture=1 / 6,
                   multiple_testing_adjusted=False,
                   interval_limitation="Small profile strata; descriptive intervals; no familywise multiplicity adjustment. Zero errors do not prove zero risk.")
    return result


def failure_reason_counts(records, summary):
    """Overlapping receiver-observation categories, never a partition of PER."""
    grouped = {}
    for row in records:
        grouped.setdefault(tuple(row[key] for key in GROUP_KEYS), []).append(row)
    result = []
    for group in summary:
        rows = grouped.get(tuple(group[key] for key in GROUP_KEYS), [])
        tags = {}
        for row in rows:
            for reason in row.get("failure_reasons", []):
                tags[reason] = tags.get(reason, 0) + 1
        item = {key: group[key] for key in GROUP_KEYS}
        item.update(status=group["status"], transmitted_packets=len(rows), packet_errors=group["packet_errors"],
                    no_receiver_activity=sum(not bool(r.get("detected", False)) for r in rows),
                    header_not_ok=sum(not bool(r.get("header_ok", False)) for r in rows),
                    psdu_incomplete_or_ambiguous=sum(not bool(r.get("psdu_complete", False)) for r in rows),
                    complete_psdu_mismatch=sum(bool(r.get("psdu_complete", False)) and not bool(r.get("psdu_matches_tx", False)) for r in rows),
                    fcs_not_verified=sum(not bool(r.get("fcs_pass", False)) for r in rows),
                    raw_failure_reason_counts=tags, multiple_labels_not_additive=True,
                    detection_note="no_receiver_activity is a log proxy, not a separate proof of failed acquisition",
                    fcs_note="includes missing, failed or ambiguous FCS; not exclusively a decoded CRC mismatch")
        result.append(item)
    return result


def _plot(summary, config, out, *, fixture=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "pdf.fonttype": 42,
                         "ps.fonttype": 42, "svg.fonttype": "none", "axes.spines.top": False,
                         "axes.spines.right": False, "savefig.facecolor": "white"})
    paths = []
    for scenario, mcs in sorted({(r["scenario"], r["mcs"]) for r in summary}):
        subset = [r for r in summary if r["scenario"] == scenario and r["mcs"] == mcs]
        complete = all(r["status"] == "complete" for r in subset)
        fig, axes = plt.subplots(1, 3, figsize=(13.5, 5.15), sharex=True)
        fig.subplots_adjust(left=.065, right=.985, top=.77, bottom=.24, wspace=.29)
        name = {"awgn": "AWGN", "six_profile_mix": "Synthetic six-profile mixture"}.get(scenario, scenario)
        title = f"{name} | HT MCS {mcs} | {'COMPLETE' if complete else 'PARTIAL: completed simulations only'}"
        if fixture:
            title = "ARTIFICIAL COUNT TEST ONLY | " + title
        fig.suptitle(title, fontsize=13, x=.065, ha="left", y=.985)
        psdu = sorted({length for row in subset for length in row["psdu_lengths_bytes"]})
        lengths = "/".join(map(str, psdu)) if psdu else "not yet observed"
        total = sum(r["planned_packets"] for r in subset)
        done = sum(r["transmitted_packets"] for r in subset)
        fig.text(.065, .914, f"PHY receive chain: detection, synchronization, equalization, decoding, CRC | {done}/{total} packet-method trials", fontsize=9)
        fig.text(.065, .877, f"Synthetic PSDU: {lengths} bytes including 4-byte FCS; no complete MAC frame. BNN: one frozen training checkpoint.", fontsize=9)
        handles = []
        for method in config["methods"]:
            rows = sorted((r for r in subset if r["method"] == method), key=lambda r:r["snr_db"])
            x = np.asarray([r["snr_db"] for r in rows])
            color, marker = COLORS[method], MARKERS[method]
            for panel, field in zip(axes, ("per", "payload_ber", "payload_coverage")):
                y = np.asarray([np.nan if r[field] is None else r[field] for r in rows])
                line, = panel.plot(x, y, color=color, marker=marker, ms=4, lw=1.5, label=LABELS[method])
                if panel is axes[0]:
                    handles.append(line)
                for xx, yy, row in zip(x, y, rows):
                    if not np.isfinite(yy):
                        continue
                    if row["status"] != "complete":
                        panel.scatter([xx], [yy], marker=marker, s=46, facecolors="white", edgecolors=color, zorder=5)
                    if field == "per":
                        lo, hi = row["per_wilson95_lower"], row["per_wilson95_upper"]
                        panel.vlines(xx, lo, hi, color=color, lw=.9, alpha=.7)
                        if row["per_zero_error_upper95_one_sided"] is not None:
                            panel.scatter([xx], [row["per_zero_error_upper95_one_sided"]], marker="v", s=26, facecolors="none", edgecolors=color)
                    elif field == "payload_ber" and row["payload_ber_ci95_lower"] is not None:
                        panel.vlines(xx, row["payload_ber_ci95_lower"], row["payload_ber_ci95_upper"], color=color, lw=.9, alpha=.7)
        for axis, label in zip(axes, ("Packet error rate", "Payload BER (observed bits only)", "Payload-bit coverage")):
            axis.set_xlabel("Received time-domain SNR (dB)")
            axis.set_ylabel(label)
            axis.grid(True, which="major", color="#E2E5E9", linewidth=.7)
            axis.set_axisbelow(True)
            if not any(r["transmitted_packets"] for r in subset):
                axis.text(.5, .5, "No completed simulations", transform=axis.transAxes, ha="center", fontsize=10)
        snrs = sorted({row["snr_db"] for row in subset})
        margin = max((snrs[-1] - snrs[0]) * .04, .5)
        axes[0].set_xlim(snrs[0] - margin, snrs[-1] + margin)
        for axis in axes[:2]:
            axis.set_yscale("symlog", linthresh=1e-4, linscale=.8)
            axis.set_ylim(-1e-5, 1.15)
            axis.set_yticks([0, 1e-4, 1e-3, 1e-2, 1e-1, 1])
            axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _: "0" if value == 0 else f"{value:g}"))
        axes[2].set_ylim(-.025, 1.04)
        axes[2].yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{100*value:g}%"))
        fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(.53, .837), ncol=len(handles), frameon=False, fontsize=10)
        fig.text(.065, .129, "PER denominator: every transmitted slot in completed jobs, including missing outputs. Open markers denote incomplete SNR groups.", fontsize=8.4)
        fig.text(.065, .095, "Bars: Wilson 95% for PER; channel-cluster bootstrap 95% for BER. Inverted triangles: exact one-sided PER upper bound after zero errors.", fontsize=8.4)
        fig.text(.065, .061, "Error-rate axes are symlog to show actual zero. Zero-error BER has no inferred tail interval; absent payload output has no BER point.", fontsize=8.4)
        if "original_openwifi" in config["methods"]:
            fig.text(.065, .027, NATIVE_COMPARISON_NOTE, fontsize=8.4)
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(scenario))
        for suffix in ("pdf", "svg", "png"):
            path = out / f"errors_{safe}_mcs{mcs}.{suffix}"
            fig.savefig(path, dpi=300)
            paths.append(path.name)
        plt.close(fig)
    return paths


def _plot_profiles(summary, config, out, *, fixture=False):
    """Supplementary profile PER panels; main scenario plots are unchanged."""
    if not summary:
        return []
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    paths = []
    for mcs in sorted({row["mcs"] for row in summary}):
        subset = [row for row in summary if row["mcs"] == mcs]
        complete = all(row["status"] == "complete" for row in subset)
        fig, axes = plt.subplots(2, 3, figsize=(13.5, 8.8), sharex=True, sharey=True)
        fig.subplots_adjust(left=.07, right=.985, top=.82, bottom=.14, wspace=.20, hspace=.27)
        title = f"Synthetic channel profiles | HT MCS {mcs} | {'COMPLETE' if complete else 'PARTIAL'}"
        if fixture:
            title = "ARTIFICIAL COUNT TEST ONLY | " + title
        fig.suptitle(title, x=.07, ha="left", fontsize=14, y=.985)
        planned = sorted({row["planned_packets"] for row in subset})
        count_text = "/".join(map(str, planned))
        fig.text(.07, .938, f"Planned N={count_text} packets per profile / SNR / method. Small-sample intervals are descriptive; no multiplicity adjustment.", fontsize=9.5)
        handles = []
        for axis, profile in zip(axes.flat, config["profiles"]):
            rows = [row for row in subset if row["profile"] == profile]
            counts = [row["transmitted_packets"] for row in rows]
            title_profile = {"flat": "Flat", "exponential": "Exponential", "two_cluster": "Two cluster", "sparse": "Sparse", "deepfade": "Deep fade", "uniform": "Uniform"}.get(profile, profile)
            axis.set_title(f"{title_profile} | completed N={min(counts)}-{max(counts)}", fontsize=11)
            for method in config["methods"]:
                curve = sorted((row for row in rows if row["method"] == method), key=lambda row: row["snr_db"])
                x = [row["snr_db"] for row in curve]
                y = [np.nan if row["per"] is None else row["per"] for row in curve]
                line, = axis.plot(x, y, color=COLORS[method], marker=MARKERS[method], ms=4, lw=1.4, label=LABELS[method])
                if axis is axes.flat[0]:
                    handles.append(line)
                for row in curve:
                    if row["per"] is None:
                        continue
                    xx, yy = row["snr_db"], row["per"]
                    axis.vlines(xx, row["per_wilson95_lower"], row["per_wilson95_upper"], color=COLORS[method], lw=.8, alpha=.7)
                    if row["status"] != "complete":
                        axis.scatter([xx], [yy], marker=MARKERS[method], s=43, facecolors="white", edgecolors=COLORS[method], zorder=5)
                    if row["per_zero_error_upper95_one_sided"] is not None:
                        axis.scatter([xx], [row["per_zero_error_upper95_one_sided"]], marker="v", s=24, facecolors="none", edgecolors=COLORS[method])
            if not any(counts):
                axis.text(.5, .5, "No completed simulations", ha="center", transform=axis.transAxes, fontsize=9)
            axis.grid(True, color="#E2E5E9", linewidth=.7)
            axis.set_axisbelow(True)
            axis.xaxis.set_major_locator(MaxNLocator(nbins=5))
        snrs = sorted({row["snr_db"] for row in subset})
        margin = max((snrs[-1] - snrs[0]) * .04, .5)
        axes[0, 0].set_xlim(snrs[0] - margin, snrs[-1] + margin)
        axes[0, 0].set_yscale("symlog", linthresh=1e-4, linscale=.8)
        axes[0, 0].set_ylim(-1e-5, 1.15)
        axes[0, 0].set_yticks([0, 1e-4, 1e-3, 1e-2, 1e-1, 1])
        axes[0, 0].yaxis.set_major_formatter(FuncFormatter(lambda value, _: "0" if value == 0 else f"{value:g}"))
        for axis in axes[:, 0]:
            axis.set_ylabel("Packet error rate")
        for axis in axes[-1, :]:
            axis.set_xlabel("Received time-domain SNR (dB)")
        fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(.52, .911), ncol=len(handles), frameon=False)
        fig.text(.07, .077, "PER includes all transmitted slots of completed simulations. Bars: Wilson 95%; inverted triangles: exact one-sided upper bounds after zero errors.", fontsize=8.5)
        fig.text(.07, .049, "Actual zero shown on symlog axes; open markers indicate incomplete groups. Payload BER, bit coverage and bootstrap intervals are in profile_summary.csv.", fontsize=8.5)
        if "original_openwifi" in config["methods"]:
            fig.text(.07, .022, NATIVE_COMPARISON_NOTE, fontsize=8.5)
        for suffix in ("pdf", "svg", "png"):
            path = out / f"per_by_profile_mcs{mcs}.{suffix}"
            fig.savefig(path, dpi=300)
            paths.append(path.name)
        plt.close(fig)
    return paths


def _plot_paper_per(summary, config, out, *, fixture=False):
    """Two-column-width main PER figure; full-size diagnostics remain separate."""
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    scenarios = ("awgn", "six_profile_mix")
    mcs_values = sorted(set.intersection(*({row["mcs"] for row in summary if row["scenario"] == scenario} for scenario in scenarios)))
    paths = []
    style = {"font.size": 8.5, "axes.labelsize": 8.5, "axes.titlesize": 9,
             "xtick.labelsize": 8, "ytick.labelsize": 8, "legend.fontsize": 8.5,
             "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none"}
    with plt.rc_context(style):
        for mcs in mcs_values:
            native = "original_openwifi" in config["methods"]
            fig, axes = plt.subplots(1, 2, figsize=(7.1, 3.25), sharex=True, sharey=True)
            fig.subplots_adjust(left=.095, right=.99, bottom=.29 if native else .25, top=.75, wspace=.16)
            handles = []
            plotted = []
            for axis, scenario, title in zip(axes, scenarios, ("(a) AWGN", "(b) Six-profile mix")):
                rows = [row for row in summary if row["scenario"] == scenario and row["mcs"] == mcs]
                plotted.extend(rows)
                planned = sorted({row["planned_packets"] for row in rows})
                observed = sorted({row["transmitted_packets"] for row in rows})
                plan_text = "/".join(map(str, planned))
                if all(row["status"] == "complete" for row in rows):
                    sample_text = f"N={plan_text} per SNR and method"
                else:
                    actual = str(observed[0]) if len(observed) == 1 else f"{observed[0]}-{observed[-1]}"
                    sample_text = f"N={actual} completed (planned {plan_text})"
                axis.set_title(f"{title}\n{sample_text}", pad=5)
                for method in config["methods"]:
                    curve = sorted((row for row in rows if row["method"] == method), key=lambda row: row["snr_db"])
                    x = [row["snr_db"] for row in curve]
                    y = [np.nan if row["per"] is None else row["per"] for row in curve]
                    line, = axis.plot(x, y, color=COLORS[method], marker=MARKERS[method], ms=3.5, lw=1.15, label=LABELS[method])
                    if axis is axes[0]:
                        handles.append(line)
                    for row in curve:
                        if row["per"] is None:
                            continue
                        xx, yy = row["snr_db"], row["per"]
                        axis.vlines(xx, row["per_wilson95_lower"], row["per_wilson95_upper"], color=COLORS[method], lw=.6, alpha=.65)
                        if row["status"] != "complete":
                            axis.scatter([xx], [yy], marker=MARKERS[method], s=24, facecolors="white", edgecolors=COLORS[method], linewidths=.75, zorder=5)
                        if row["per_zero_error_upper95_one_sided"] is not None:
                            axis.scatter([xx], [row["per_zero_error_upper95_one_sided"]], marker="v", s=18, facecolors="none", edgecolors=COLORS[method], linewidths=.7)
                axis.set_xlabel("Received time-domain SNR (dB)")
                axis.grid(True, color="#E2E5E9", linewidth=.5)
                axis.set_axisbelow(True)
                axis.xaxis.set_major_locator(MaxNLocator(nbins=5))
                if not any(row["transmitted_packets"] for row in rows):
                    axis.text(.5, .5, "No completed simulations", transform=axis.transAxes, ha="center", fontsize=8)
            snrs = sorted({row["snr_db"] for row in plotted})
            margin = max((snrs[-1] - snrs[0]) * .04, .5)
            axes[0].set_xlim(snrs[0] - margin, snrs[-1] + margin)
            axes[0].set_yscale("symlog", linthresh=1e-3, linscale=.8)
            axes[0].set_ylim(-1e-4, 1.2)
            axes[0].set_yticks([0, .001, .01, .1, 1])
            axes[0].yaxis.set_major_formatter(FuncFormatter(lambda value, _: "0" if value == 0 else f"{value:g}"))
            axes[0].set_ylabel("Packet error rate")
            fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(.535, .965), ncol=len(handles),
                       frameon=False, columnspacing=1.4, handlelength=2)
            if fixture:
                fig.text(.5, .995, "ARTIFICIAL COUNT TEST ONLY", ha="center", va="top", color="#A52626", fontsize=8)
            fig.text(.095, .145 if native else .105, f"HT MCS {mcs}; BNN: one checkpoint. Bars: 95% Wilson; triangles: one-sided 95% zero-error bounds.", fontsize=8)
            fig.text(.095, .095 if native else .055, "PER includes all sent slots of completed jobs. Symlog shows actual zero; open markers: partial groups.", fontsize=8)
            if native:
                fig.text(.095, .045, NATIVE_COMPARISON_NOTE, fontsize=8)
            prefix = "paper_per_snr" if len(mcs_values) == 1 else f"paper_per_snr_mcs{mcs}"
            for suffix in ("pdf", "svg", "png"):
                path = out / f"{prefix}.{suffix}"
                fig.savefig(path, dpi=300)
                paths.append(path.name)
            plt.close(fig)
    return paths


def _text_report(config, summary, jobs, *, fixture=False, profile_summary=()):
    completed = sum(j["status"] == "completed" for j in jobs)
    observed = sum(j["completed_packets"] for j in jobs)
    planned = sum(j["planned_packets"] for j in jobs)
    lines = ["全接收链 BER/PER 进度报告", "人工计数测试，仅用于验证报告程序。" if fixture else "由已完成仿真的逐包原始计数生成。",
             f"进度：{completed}/{len(jobs)} 个仿真任务，{observed}/{planned} 个 packet-method 试验。",
             "状态：" + ("全部完成。" if completed == len(jobs) else "部分完成；缺失、失败或仍在运行的任务不计作丢包，不补造结果。"),
             "范围：PHY端到端检测、同步、均衡、解码及CRC；信道为AWGN与synthetic六profile混合，并非标准化WLAN信道模型。",
             "SNR：接收端有效包时域功率/所加复噪声功率；与论文独立信道估计NMSE的每LTF频域SNR不同。",
             "正式计划为128字节PSDU（124字节实验payload+4字节FCS），不包含完整MAC帧头；实际长度见下述分组和CSV。",
             "对照：" + "、".join(LABELS[method] for method in config["methods"]) + "，均与完整PHY接收工程联合仿真；没有物理硬件性能结论。",
             ("原生系统对照：Original openwifi CE保留原生HT-LTF信道重估与自身平滑；LS/BNN使用双L-LTF信道估计。观测与处理链不同，不能解释为相同训练观测下的纯算法消融。"
              if "original_openwifi" in config["methods"] else
              "历史对照配置：LS、三点LS平滑（若配置）及BNN使用双L-LTF观测；ls_smooth保持历史方法身份，不重标为Original openwifi CE。"),
             f"BNN只使用一个冻结checkpoint，不是三训练种子平均：{config.get('checkpoint', '测试配置未提供')}。",
             f"checkpoint SHA256：{config.get('checkpoint_sha256', '测试配置未提供')}。",
             "本实验仅考虑卷积信道及AWGN，不施加CFO、相噪或IQ失衡；不提供这些损伤下的鲁棒性结论。", "",
             "计数与区间：PER母数是已完成仿真的全部发送slot，包含未检测/未解码/无FCS输出的包。",
             "payload BER仅统计已输出且索引可对齐的payload位；PHY头与FCS不进入BER，缺失位不补为正确或错误；同时报告coverage。",
             "PER使用95% Wilson区间，零错包额外给固定样本独立包假设下的精确单侧95%上界。重复信道可能违反独立二项假设。",
             "BER使用system_error_metrics按channel_id（缺失则packet_id）聚类的ratio-of-sums percentile bootstrap；没有把比特假设为相互独立。",
             "零误码或全错时，非参数bootstrap不能给出可靠尾部区间，因此保留真实0/1并明确CI不可用；不以1/N伪造误码率。",
             "图中空心点表示该SNR分组尚未收齐预定试验；不同方法的未完成子集不能用于正式胜负判断。", ""]
    for row in summary:
        tag = f"{row['scenario']} / MCS{row['mcs']} / {row['snr_db']:g}dB / {LABELS[row['method']]}"
        if not row["transmitted_packets"]:
            lines.append(f"{tag}: 待完成（0/{row['planned_packets']}包），无PER/BER。")
            continue
        ber = "无可用payload位" if row["payload_ber"] is None else f"{row['payload_bit_errors']}/{row['payload_observed_bits']}={row['payload_ber']:.6g}"
        lines.append(f"{tag}: {row['status']} {row['transmitted_packets']}/{row['planned_packets']}包; "
                     f"PER={row['packet_errors']}/{row['transmitted_packets']}={row['per']:.6g}; "
                     f"payload BER={ber}; coverage={row['payload_coverage']:.2%}; "
                     f"缺失payload位={row['payload_missing_bits']}; PSDU字节={row['psdu_lengths_bytes']}。")
        if row["per_zero_error_upper95_one_sided"] is not None:
            lines.append(f"  零错包不等于PER为零：单侧95%上界={row['per_zero_error_upper95_one_sided']:.6g}。")
        if row["payload_ber_ci_unavailable_reason"]:
            lines.append(f"  BER区间不可用：{row['payload_ber_ci_unavailable_reason']}。")
    if profile_summary:
        planned = sorted({row["planned_packets"] for row in profile_summary})
        actual = [row["transmitted_packets"] for row in profile_summary]
        lines += ["", f"六profile分层结果：见profile_summary.csv及六面板PER附图。每profile/SNR/方法计划包数={planned}，实际完成范围={min(actual)}至{max(actual)}。",
                  "各profile均由逐包计数单独重算PER、payload BER、coverage及区间；混合平均不能代表每一种信道。",
                  f"每profile计划样本数为{planned}包；这是小样本分层检查。区间仅作描述，没有多重比较校正，不据单个profile曲线宣称统计显著优势。"]
    lines += ["", "failure_reasons_counts.csv为可重叠多标签计数，不可相加当作PER；无接收活动只是日志代理，FCS未验证包含缺失、错误或歧义，并非全是已解码CRC错误。",
              "此报告未推断未完成任务结果、未拟合瀑布门限、未宣称统计显著的跨方法优势。逐包计数与来源哈希见per_packet.csv和report_manifest.json。"]
    return "\n".join(lines) + "\n"


def build_system_error_report(run_dir, out_dir, *, bootstrap_replicates=2000, seed=1):
    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError("Choose a new report directory; reports are never overwritten")
    config, cases, records, jobs, sources = collect_counts(run_dir)
    summary = summarize_counts(records, jobs, bootstrap_replicates=bootstrap_replicates, seed=seed)
    profile_summary = summarize_profiles(records, jobs, config, bootstrap_replicates=bootstrap_replicates, seed=seed)
    fixture = config.get("test_fixture") is True
    out.mkdir(parents=True)
    for relative, data in sources.items():
        destination = out / "input_snapshots" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    write_csv(out / "per_packet.csv", records, (*GROUP_KEYS, "case_id", "packet_id", "cluster_id", *COUNT_KEYS))
    write_csv(out / "summary.csv", summary, (*GROUP_KEYS, "status", "planned_packets", "transmitted_packets", "packet_errors", "per", "payload_bit_errors", "payload_observed_bits", "payload_transmitted_bits", "payload_ber", "payload_coverage"))
    write_csv(out / "jobs.csv", jobs, ("job_id", "status", *GROUP_KEYS, "planned_packets", "completed_packets"))
    write_csv(out / "failure_reasons_counts.csv", failure_reason_counts(records, summary), (*GROUP_KEYS, "status", "transmitted_packets", "packet_errors"))
    write_csv(out / "profile_summary.csv", profile_summary, ("scenario", "profile", "mcs", "snr_db", "method", "status", "planned_packets", "transmitted_packets", "packet_errors", "per", "payload_bit_errors", "payload_observed_bits", "payload_transmitted_bits", "payload_ber", "payload_coverage"))
    write_json(out / "summary.json", summary)
    (out / "report.txt").write_text(_text_report(config, summary, jobs, fixture=fixture, profile_summary=profile_summary), encoding="utf-8")
    figures = _plot(summary, config, out, fixture=fixture)
    profile_figures = _plot_profiles(profile_summary, config, out, fixture=fixture)
    figures.extend(profile_figures)
    paper_figures = _plot_paper_per(summary, config, out, fixture=fixture)
    figures.extend(paper_figures)
    done = sum(job["status"] == "completed" for job in jobs)
    manifest = {
        "schema_version": 1, "created_utc": datetime.now(timezone.utc).isoformat(),
        "run_dir": str(Path(run_dir).resolve()), "report_dir": str(out), "test_fixture": fixture,
        "status": "complete" if done == len(jobs) else "partial",
        "completed_jobs": done, "planned_jobs": len(jobs), "per_packet_rows": len(records),
        "summary_rows": len(summary), "profile_summary_rows": len(profile_summary), "figures": figures,
        "profile_figures": profile_figures,
        "paper_figures": paper_figures,
        "paper_figure_width_inches": 7.1,
        "bootstrap_replicates": bootstrap_replicates, "bootstrap_seed": seed,
        "source_sha256": {str(Path(__file__).resolve()): digest(Path(__file__).read_bytes()),
                          str(ROOT / "paper_experiments/system_error_metrics.py"): digest((ROOT / "paper_experiments/system_error_metrics.py").read_bytes())},
        "input_sha256": {key: digest(value) for key, value in sources.items()},
        "input_snapshot_note": "Immutable snapshots of files read for this report; later campaign progress may differ.",
        "method_modes": dict(config["methods"]),
        "method_labels": {method: LABELS[method] for method in config["methods"]},
        "method_observations": {method: ("Native HT-LTF channel re-estimation and native smoothing" if method == "original_openwifi" else "Paired L-LTF observations") for method in config["methods"]},
        "comparison_scope": ("Native system comparison with different observations; not a same-observation algorithm ablation" if "original_openwifi" in config["methods"] else "Historical paired-L-LTF comparison; ls_smooth is not original_openwifi"),
        "scope": "Complete PHY receiver simulation; no physical hardware performance claim; observed-payload BER and all-transmission-slot PER",
        "validation_scope": "Fixed method-to-mode identities, job/case identities, declared packet-manifest binding, slot counts, unique packet identities and integer count bounds; raw simulation files are not reread.",
        "artifacts_sha256": {str(p.relative_to(out)): digest(p.read_bytes()) for p in sorted(out.rglob("*")) if p.is_file()},
    }
    write_json(out / "report_manifest.json", manifest)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--bootstrap-replicates", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)
    result = build_system_error_report(args.run_dir, args.out, bootstrap_replicates=args.bootstrap_replicates, seed=args.seed)
    print(json.dumps({key: result[key] for key in ("status", "completed_jobs", "planned_jobs", "per_packet_rows", "summary_rows", "report_dir")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
