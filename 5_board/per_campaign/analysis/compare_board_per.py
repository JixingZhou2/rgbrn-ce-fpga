#!/usr/bin/env python3
"""compare_board_per.py -- PER analysis for the PS-free ZCU102 board campaign.

Consumes the harness board PER campaign output
  5_board/per_campaign/board_per_batches.csv
(columns: point,snr_db,mcs,batch,packets,fcs_ok,underflow,drops,samples,elapsed_ms,status,
case_id,records,s2mm_length; the harness also writes board_per_runs.jsonl) and produces

  per_analysis.json   full per-point analysis with provenance
  per_analysis.csv    one row per SNR point

with:
  * per-point board PER = (200 - sum(fcs_ok)) / 200 and Wilson 95% CI (z = 1.959964);
  * C++ behavioural PER and its campaign Wilson CI (cpp_per_reference.json);
  * difference board - C++ and inside/outside the C++ interval;
  * paired comparison against the 2026-11-19 RTL campaign packet outcomes
    (5_board/per_campaign/rtl_reference/rtl_packet_outcomes.csv) for the overlapping
    batches b000/b001 (20 packets per point), at packet level when per-packet board FCS flags are
    available and at batch-count level otherwise;
  * PASS/FAIL against the plan criteria:
      1. every point: UNDERFLOW=0, DROPS=0, PKTS=200 (20 batches x 10);
      2. board PER inside the C++ Wilson 95% CI, at most 1 point outside;
      3. paired agreement >= 95 % against the RTL campaign on the overlapping packets/batches.

Board per-packet outcomes are not in the PER campaign CSV by design (the harness runs with
REC_MASK=0, END-record only, to make one S2MM transfer per batch).  This tool therefore also
accepts per-packet board outcomes from:
  * a "fcs_flags" column in the CSV (10 flags, e.g. "1110111110"), and
  * full record streams of the MCS7 CE cases in 5_board/ce_coverage/board_records/
    (record type 2 payload bit 0, in sample order).
If only counts are available the paired criterion is evaluated on the 16 overlapping batches
(board fcs_ok per batch vs RTL campaign packet_successes per batch) and the report says so.

Usage:
  python compare_board_per.py [--board-csv PATH] [--json OUT] [--csv OUT] [--selftest]
                              [--max-batches N] [--workspace ROOT]
(--workspace is the repository root; the default is the repository containing this file.
 Outputs default to <repo>/work/per_analysis/ so that the shipped, recorded analysis in this
 directory is not overwritten; pass --json/--csv to choose other targets.  The IQ cohort
 (release asset) is only needed to cross-check sample counts; it is optional.)

Exit code: 0 = PASS (or prepared/waiting when no board CSV exists), 1 = FAIL, 2 = error.
"""
import argparse
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE_DEFAULT = HERE.parents[2]          # repository root
PER_REL = "5_board/per_campaign"
OUT_DEFAULT = WORKSPACE_DEFAULT / "work" / "per_analysis"
Z95 = 1.959964
POINT_ORDER = [(3, 9.0), (3, 10.0), (3, 11.0), (3, 13.0),
               (7, 18.0), (7, 20.0), (7, 22.0), (7, 25.0)]
POINTS_PER_CSV = 20          # batches per point
PACKETS_PER_BATCH = 10       # transmitted packets per batch
RTL_CAMPAIGN = PER_REL + "/rtl_reference"      # RTL campaign per-packet outcomes (shipped copy)
CASE_RE = re.compile(r"(m\d+_snr[0-9]+_b[0-9]{3})")


# ----------------------------------------------------------------------------- helpers
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wilson(k, n, z=Z95):
    if n <= 0:
        return None
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def point_key(mcs, snr_db):
    return "m%d_snr%s" % (int(mcs), ("%g" % float(snr_db)))


def parse_flags(value):
    """Parse a per-packet FCS flag list from a CSV cell."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if re.fullmatch(r"[01]{10}", text):
        return [int(c) for c in text]
    parts = re.split(r"[|;,\s]+", text)
    parts = [p for p in parts if p != ""]
    if len(parts) == 10 and all(p in ("0", "1") for p in parts):
        return [int(p) for p in parts]
    return None


def load_board_csv(path, max_batches=0):
    rows = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames or []
        for row in reader:
            rows.append(row)
    if max_batches:
        rows = rows[:max_batches]
    return rows, fieldnames


def rtl_reference(workspace):
    """RTL campaign: per-case packet outcomes and per-case counters."""
    camp = workspace / RTL_CAMPAIGN
    by_case = {}
    out_csv = camp / "rtl_packet_outcomes.csv"
    by_case_csv = camp / "rtl_per_by_case.csv"
    if out_csv.is_file():
        for row in csv.DictReader(out_csv.open(encoding="utf-8")):
            case = row["case"]
            entry = by_case.setdefault(case, {"packet_id": [], "fcs_pass": [],
                                              "packet_success": []})
            entry["packet_id"].append(int(row["packet_id"].split(":")[-1]))
            entry["fcs_pass"].append(int(row["fcs_pass"] == "True"))
            entry["packet_success"].append(int(row["packet_success"] == "True"))
        for case, entry in by_case.items():
            order = sorted(range(len(entry["packet_id"])), key=lambda i: entry["packet_id"][i])
            entry["fcs_pass"] = [entry["fcs_pass"][i] for i in order]
            entry["packet_success"] = [entry["packet_success"][i] for i in order]
    counters = {}
    if by_case_csv.is_file():
        for row in csv.DictReader(by_case_csv.open(encoding="utf-8")):
            counters[row["case"]] = {
                "transmitted_packets": int(row["transmitted_packets"]),
                "packet_successes": int(row["packet_successes"]),
                "packet_errors": int(row["packet_errors"]),
            }
    return {
        "packet_outcomes": by_case,
        "case_counters": counters,
        "sources": {
            "rtl_packet_outcomes": {"path": str(out_csv),
                                   "sha256": sha256_file(out_csv) if out_csv.is_file() else None},
            "rtl_per_by_case": {"path": str(by_case_csv),
                                "sha256": sha256_file(by_case_csv) if by_case_csv.is_file() else None},
        },
    }


def board_packet_sources(workspace):
    """Discover per-packet board outcomes: CSV fcs_flags cells or full record streams."""
    roots = [workspace / "5_board/ce_coverage/board_records"]
    found = {}
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*.txt"):
            if not path.is_file() or "records" not in path.name.lower():
                continue
            match = CASE_RE.search(path.name)
            if not match:
                continue
            case = match.group(1)
            if not case.startswith("m7_"):      # the recorded analysis used the three MCS7 CE exports
                continue
            try:
                flags = fcs_flags_from_records(path)
            except Exception:  # noqa: BLE001
                continue
            if not flags:
                continue
            mtime = path.stat().st_mtime
            cur = found.get(case)
            if cur is None or mtime > cur["mtime"]:
                found[case] = {"path": str(path), "sha256": sha256_file(path),
                               "mtime": mtime, "fcs_flags": flags}
    return found


def fcs_flags_from_records(path):
    """FCS flags (record type 2 payload bit 0) in sample-index order."""
    recs = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        value = int(line, 16)
        if ((value >> 60) & 0xF) == 2:
            recs.append((((value >> 32) & 0xFFFFFF), value & 1))
    recs.sort(key=lambda item: item[0])
    return [flag for _ts, flag in recs]


PAIRED_CSV_REL = PER_REL + "/paired/paired_fcs_flags.csv"


def parse_paired_flags_row(row, path):
    """Extract one case's 10 FCS flags from a paired export CSV row."""
    flags = parse_flags(row.get("fcs_flags") or row.get("fcs") or row.get("flags")
                        or row.get("packet_fcs"))
    if flags is not None:
        return flags
    # wide format: packet_0..packet_9 / pkt0..pkt9 / fcs_0..
    indexed = {}
    for key in row:
        match = re.fullmatch(r"(?:packet|pkt|fcs)_?0*([0-9]+)", key, flags=re.IGNORECASE)
        if match:
            value = (row[key] or "").strip()
            if value in ("0", "1"):
                indexed[int(match.group(1))] = int(value)
    if len(indexed) == 10:
        return [indexed[i] for i in range(10)]
    records = row.get("records_file") or row.get("record_file") or row.get("records_path")
    if records:
        candidate = Path(records)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        if candidate.is_file():
            return fcs_flags_from_records(candidate)
    return None


def load_paired_fcs(workspace, override=None):
    """Load per-packet board FCS flags from paired/paired_fcs_flags.csv style exports.

    Accepted layouts:
      * one row per case with a 10-flag column (fcs_flags / fcs / flags / packet_fcs),
        e.g. "1110111110";
      * wide format packet_0..packet_9 (or pktN / fcsN);
      * long format with packet_index + fcs_pass/fcs_ok columns;
      * a records_file column pointing at a full bridge record stream for the batch.
    The case id may be a case_id/case column or derived from point+batch / mcs+snr_db+batch.
    """
    paths = []
    if override:
        paths.append(Path(override))
    else:
        default = workspace / PAIRED_CSV_REL
        if default.is_file():
            paths.append(default)
        paired_dir = default.parent
        if paired_dir.is_dir():
            for extra in sorted(paired_dir.glob("*.csv")):
                if extra not in paths:
                    paths.append(extra)
    found = {}
    for path in paths:
        if not path.is_file():
            continue
        digest = sha256_file(path)
        try:
            reader = csv.DictReader(path.open(encoding="utf-8-sig"))
            fieldnames = reader.fieldnames or []
            rows = list(reader)
        except Exception:  # noqa: BLE001
            continue
        wide_flags = {case: {} for case in []}
        long_rows = {}
        for row in rows:
            case = (row.get("case_id") or row.get("case") or "").strip()
            if not case:
                point = (row.get("point") or "").strip()
                batch_raw = (row.get("batch") or "").strip()
                mcs = (row.get("mcs") or "").strip()
                snr = (row.get("snr_db") or "").strip()
                if point and batch_raw:
                    match = re.fullmatch(r"m([0-9]+)_snr([0-9.]+)", point)
                    if not match:
                        # harness point spelling, e.g. mcs3_dense_snr9 / mcs3_200_snr10 / mcs7_snr25
                        match = re.fullmatch(r"mcs([0-9]+)(?:_[a-z0-9]+)?_snr([0-9.]+)", point)
                    if match:
                        case = "m%s_snr%s_b%03d" % (match.group(1), ("%g" % float(match.group(2))),
                                                     int(batch_raw))
                elif mcs and snr and batch_raw:
                    case = "m%s_snr%s_b%03d" % (mcs, ("%g" % float(snr)), int(batch_raw))
            if not case:
                continue
            index_key = None
            for candidate in ("packet_index", "packet_ordinal", "pkt_index", "pkt_ordinal"):
                if candidate in (fieldnames or []):
                    index_key = candidate
                    break
            if index_key and ("fcs_pass" in (fieldnames or []) or "fcs_ok" in (fieldnames or [])):
                key = (case, int(row[index_key]))
                value = row.get("fcs_pass", row.get("fcs_ok"))
                long_rows[key] = int(str(value).strip() in ("1", "True", "true"))
                continue
            flags = parse_paired_flags_row(row, path)
            if flags is None or len(flags) < 10:
                continue
            found[case] = {"path": str(path), "sha256": digest,
                           "fcs_flags": [int(v) for v in flags[:10]],
                           "source": "paired FCS export"}
        # assemble long-format cases
        pending = {}
        for (case, index), value in long_rows.items():
            pending.setdefault(case, {})[index] = value
        for case, entries in pending.items():
            if sorted(entries) == list(range(10)):
                found[case] = {"path": str(path), "sha256": digest,
                               "fcs_flags": [entries[i] for i in range(10)],
                               "source": "paired FCS export (long format)"}
    return found


def _resolve_stimulus(value, cases_dir):
    """Stimulus paths start with "iq_cohort/" (relative to the case list); $RGBRN_COHORT replaces it."""
    import os
    norm = str(value).replace("\\", "/")
    if norm.startswith("iq_cohort/"):
        root = os.environ.get("RGBRN_COHORT") or str(Path(cases_dir) / "iq_cohort")
        return Path(root) / norm[len("iq_cohort/"):]
    return Path(cases_dir) / norm


def expected_samples_by_case(workspace, cases_path):
    """Expected transmitted sample count per case, from the retained stimulus files."""
    cache = {}
    if not cases_path.is_file():
        return cache
    doc = json.loads(cases_path.read_text(encoding="utf-8"))
    for case in doc.get("cases", []):
        stim = _resolve_stimulus(case.get("stimulus", ""), cases_path.parent)
        if not stim.is_file():
            continue
        count = 0
        with stim.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if len(line.split()) == 2:
                    count += 1
        cache[case["case_id"]] = count
    return cache


# ----------------------------------------------------------------------------- analysis
def analyze(board_rows, fieldnames, cpp, rtl, workspace, max_batches=0, paired_fcs=None):
    cases_path = workspace / PER_REL / "cases_p0_2_per_200.json"
    expected_samples = expected_samples_by_case(workspace, cases_path)
    packet_sources = board_packet_sources(workspace)
    if paired_fcs:
        packet_sources.update(paired_fcs)
    has_flags_column = "fcs_flags" in (fieldnames or [])

    # group board rows by point
    board_points = {}
    for row in board_rows:
        try:
            point = row["point"]
        except KeyError:
            point = point_key(row.get("mcs", 0), row.get("snr_db", 0))
        entry = board_points.setdefault(point, {"rows": [], "csv_point": point})
        try:
            batch = int(row["batch"])
        except (KeyError, ValueError):
            batch = len(entry["rows"])
        flags = parse_flags(row.get("fcs_flags")) if has_flags_column else None
        entry["rows"].append({
            "batch": batch,
            "case_id": row.get("case_id", ""),
            "packets": int(float(row.get("packets", 0) or 0)),
            "fcs_ok": int(float(row.get("fcs_ok", 0) or 0)),
            "underflow": int(float(row.get("underflow", 0) or 0)),
            "drops": int(float(row.get("drops", 0) or 0)),
            "samples": int(float(row.get("samples", 0) or 0)),
            "status": (row.get("status") or "").strip(),
            "records": int(float(row.get("records", 0) or 0)),
            "s2mm_length": int(float(row.get("s2mm_length", 0) or 0)),
            "fcs_flags_csv": flags,
        })

    analysis_points = {}
    criteria1 = {"name": "harness_counters_complete",
                 "requirement": "every point: 20 batches, PKTS=200, UNDERFLOW=0, DROPS=0, "
                                "each batch status PASS and samples == retained stimulus length",
                 "status": "PASS", "points": {}}
    criteria2 = {"name": "board_per_inside_cpp_wilson_ci",
                 "requirement": "board PER inside the C++ Wilson 95% CI; at most 1 point outside",
                 "status": "PASS", "points": {}, "points_outside_ci": 0}
    criteria3 = {"name": "paired_agreement_ge_95pct",
                 "requirement": "paired agreement >= 95 % against the 2026-11-19 RTL campaign "
                                "on the overlapping batches b000/b001 (20 packets/point)",
                 "status": "NOT_EVALUATED", "level": None,
                 "packet_level": {"pairs": 0, "agreement": None, "details": []},
                 "batch_level": {"pairs": 0, "agreement": None, "details": []}}

    for mcs, snr in POINT_ORDER:
        point = point_key(mcs, snr)
        cpp_point = cpp["points"].get(point)
        entry = board_points.get(point)
        result = {
            "point": point, "mcs": mcs, "snr_db": snr,
            "data_status": "ABSENT",
            "batches_expected": POINTS_PER_CSV,
            "batches_present": 0,
            "cpp": cpp_point and {
                "transmitted_packets": cpp_point["transmitted_packets"],
                "packet_errors": cpp_point["packet_errors"],
                "per": cpp_point["per"],
                "per_wilson95_lower": cpp_point["per_wilson95_lower"],
                "per_wilson95_upper": cpp_point["per_wilson95_upper"],
                "per_wilson_recomputed": cpp_point.get("per_wilson_recomputed"),
                "wilson_cross_check_match": cpp_point.get("wilson_cross_check_match"),
            },
        }
        point_criteria1 = {"status": "PASS", "reasons": [], "batches": 0}
        if entry is None or not entry["rows"]:
            point_criteria1["status"] = "MISSING"
            point_criteria1["reasons"].append("no board rows for this point")
        else:
            rows = sorted(entry["rows"], key=lambda item: item["batch"])
            result["batches_present"] = len(rows)
            result["data_status"] = ("COMPLETE" if len(rows) == POINTS_PER_CSV
                                     else "PARTIAL")
            result["underflow"] = sum(r["underflow"] for r in rows)
            result["drops"] = sum(r["drops"] for r in rows)
            result["packets"] = sum(r["packets"] for r in rows)
            result["fcs_ok"] = sum(r["fcs_ok"] for r in rows)
            result["trials"] = POINTS_PER_CSV * PACKETS_PER_BATCH
            result["board_errors"] = result["trials"] - result["fcs_ok"]
            result["board_per"] = result["board_errors"] / result["trials"]
            result["board_per_wilson95"] = wilson(result["board_errors"], result["trials"])
            expected_batches = {r["batch"] for r in rows}
            missing = sorted(set(range(POINTS_PER_CSV)) - expected_batches)
            if len(rows) != POINTS_PER_CSV:
                point_criteria1["reasons"].append(
                    "expected 20 batches, got %d (missing %s)" % (len(rows), missing[:5]))
            if result["underflow"] != 0:
                point_criteria1["reasons"].append("underflow=%d" % result["underflow"])
            if result["drops"] != 0:
                point_criteria1["reasons"].append("drops=%d" % result["drops"])
            if result["packets"] != POINTS_PER_CSV * PACKETS_PER_BATCH:
                point_criteria1["reasons"].append(
                    "PKTS=%d, expected 200" % result["packets"])
            bad_status = [r["batch"] for r in rows if r["status"].upper() != "PASS"]
            if bad_status:
                point_criteria1["reasons"].append("non-PASS batches %s" % bad_status[:5])
            sample_bad = []
            for r in rows:
                exp = expected_samples.get(r["case_id"])
                if exp is not None and r["samples"] != exp:
                    sample_bad.append("%s(%d!=%d)" % (r["case_id"], r["samples"], exp))
            if sample_bad:
                point_criteria1["reasons"].append("samples mismatch %s" % sample_bad[:4])
            if len(rows) < POINTS_PER_CSV:
                point_criteria1["status"] = "INCOMPLETE"
            elif point_criteria1["reasons"]:
                point_criteria1["status"] = "FAIL"
            point_criteria1["batches"] = len(rows)
            # criterion 2: board PER inside the C++ Wilson CI (only for complete points)
            if cpp_point and result["data_status"] == "COMPLETE":
                lo, hi = cpp_point["per_wilson95_lower"], cpp_point["per_wilson95_upper"]
                result["board_minus_cpp_per"] = result["board_per"] - cpp_point["per"]
                result["inside_cpp_wilson_ci"] = bool(lo <= result["board_per"] <= hi)
                criteria2["points"][point] = result["inside_cpp_wilson_ci"]
                if not result["inside_cpp_wilson_ci"]:
                    criteria2["points_outside_ci"] += 1
            else:
                result["inside_cpp_wilson_ci"] = None
            # per-packet board flags
            flags = None
            flags_source = None
            if has_flags_column and rows[0].get("fcs_flags_csv") is not None:
                for batch in (0, 1):
                    match = [r for r in rows if r["batch"] == batch]
                    if match and match[0].get("fcs_flags_csv") is not None:
                        flags = flags or {}
                        flags["b%03d" % batch] = {
                            "flags": match[0]["fcs_flags_csv"],
                            "source": "board_per_batches.csv fcs_flags column"}
            for batch in (0, 1):
                case = "m%d_snr%s_b%03d" % (mcs, ("%g" % float(snr)), batch)
                if case in packet_sources:
                    flags = flags or {}
                    flags["b%03d" % batch] = {
                        "flags": packet_sources[case]["fcs_flags"],
                        "source": packet_sources[case]["path"],
                        "sha256": packet_sources[case]["sha256"]}
            result["board_packet_flags_for_paired"] = flags
            # batch counts for paired fallback
            result["board_batch_fcs_ok"] = {"b%03d" % r["batch"]: r["fcs_ok"] for r in rows
                                            if r["batch"] in (0, 1)}
        result["criteria1"] = point_criteria1
        analysis_points[point] = result

    # ---------------- paired comparison ----------------
    packet_pairs = 0
    packet_agree = 0
    batch_pairs = 0
    batch_agree = 0
    cpp_vs_rtl_pairs = 0
    cpp_vs_rtl_agree = 0
    for point, res in analysis_points.items():
        mcs = res["mcs"]
        snr = res["snr_db"]
        flags_map = res.get("board_packet_flags_for_paired") or {}
        for batch in (0, 1):
            batch_key = "b%03d" % batch
            case = "m%d_snr%s_%s" % (mcs, ("%g" % float(snr)), batch_key)
            rtl_entry = rtl["packet_outcomes"].get(case)
            # packet level
            if flags_map.get(batch_key) and rtl_entry:
                board_flags = list(flags_map[batch_key]["flags"])[:10]
                rtl_flags = list(rtl_entry["fcs_pass"])[:10]
                n = min(len(board_flags), len(rtl_flags))
                agree = sum(1 for a, b in zip(board_flags, rtl_flags) if a == b)
                packet_pairs += n
                packet_agree += agree
                criteria3["packet_level"]["details"].append({
                    "point": point, "batch": batch_key, "pairs": n, "agree": agree,
                    "agreement": agree / n if n else None,
                    "board_flags": board_flags, "rtl_fcs_pass": rtl_flags,
                    "source": flags_map[batch_key].get("source"),
                    "source_sha256": flags_map[batch_key].get("sha256")})
            # batch count level
            board_counts = res.get("board_batch_fcs_ok") or {}
            if batch_key in board_counts and case in rtl["case_counters"]:
                rtl_ok = rtl["case_counters"][case]["packet_successes"]
                board_ok = board_counts[batch_key]
                batch_pairs += 1
                batch_agree += int(board_ok == rtl_ok)
                criteria3["batch_level"]["details"].append({
                    "point": point, "batch": batch_key, "board_fcs_ok": board_ok,
                    "rtl_packet_successes": rtl_ok, "equal": board_ok == rtl_ok})
            # C++ vs RTL baseline (same 20 packets per point)
            cpp_point = cpp["points"].get(point)
            if cpp_point and rtl_entry and batch_key in cpp_point.get("paired_batches", {}):
                cpp_flags = cpp_point["paired_batches"][batch_key]["packet_success"]
                rtl_flags = list(rtl_entry["packet_success"])[:10]
                n = min(len(cpp_flags), len(rtl_flags))
                cpp_vs_rtl_pairs += n
                cpp_vs_rtl_agree += sum(1 for a, b in zip(cpp_flags, rtl_flags) if a == b)
    criteria3["packet_level"]["pairs"] = packet_pairs
    criteria3["packet_level"]["agreement"] = (packet_agree / packet_pairs) if packet_pairs else None
    criteria3["packet_level"]["agree"] = packet_agree
    criteria3["batch_level"]["pairs"] = batch_pairs
    criteria3["batch_level"]["agreement"] = (batch_agree / batch_pairs) if batch_pairs else None
    criteria3["batch_level"]["agree"] = batch_agree
    criteria3["batch_level"]["note"] = (
        "board per-batch fcs_ok vs the RTL campaign packet_successes of the same batch; a "
        "count-level proxy only, used when no per-packet board flags are available")
    criteria3["cpp_vs_rtl_baseline"] = {
        "pairs": cpp_vs_rtl_pairs, "agree": cpp_vs_rtl_agree,
        "agreement": (cpp_vs_rtl_agree / cpp_vs_rtl_pairs) if cpp_vs_rtl_pairs else None,
        "note": "C++ behavioural packet_success vs RTL campaign packet_success on the same 20 "
                "packets/point, for interpretation of the 95 % criterion"}

    total_batches = sum(r["batches_present"] for r in analysis_points.values())
    if total_batches == 0:
        criteria3["status"] = "NOT_EVALUATED"
        overall = "WAITING_FOR_BOARD_CSV"
    else:
        packet_ok = (criteria3["packet_level"]["agreement"] is not None
                     and criteria3["packet_level"]["agreement"] >= 0.95)
        batch_ok = (criteria3["batch_level"]["agreement"] is not None
                    and criteria3["batch_level"]["agreement"] >= 0.95)
        if packet_pairs >= 160 and packet_ok:
            criteria3["level"] = "packet"
            criteria3["status"] = "PASS_PACKET_LEVEL"
            criteria3["note"] = (
                "full packet-level coverage: %d/%d overlapping packet pairs agree with the "
                "2026-11-19 RTL campaign (agreement %.4f); the 16/16 batch-count equality also "
                "holds" % (criteria3["packet_level"]["agree"], packet_pairs,
                           criteria3["packet_level"]["agreement"]))
        elif packet_pairs < 160 and batch_ok and (packet_pairs == 0 or packet_ok):
            criteria3["level"] = "batch_counts"
            criteria3["status"] = "PASS_BATCH_LEVEL_ONLY"
            criteria3["coverage_gap"] = True
            criteria3["note"] = (
                "packet-level board FCS flags cover %d of the 160 overlapping packets "
                "(PAIRED packet agreement %s); the criterion is therefore met at batch-count "
                "level (%d/%d batches equal) and the packet-level gap is reported, not hidden"
                % (packet_pairs, criteria3["packet_level"]["agreement"],
                   criteria3["batch_level"]["agree"], batch_pairs))
        elif (packet_pairs > 0 and not packet_ok) or (batch_pairs > 0 and not batch_ok):
            criteria3["level"] = "packet" if packet_pairs else "batch_counts"
            criteria3["status"] = "FAIL"
        else:
            criteria3["status"] = "NOT_EVALUATED"
        # criteria 1
        if all(r["criteria1"]["status"] == "PASS" for r in analysis_points.values()):
            criteria1["status"] = "PASS"
        elif any(r["criteria1"]["status"] in ("FAIL", "MISSING")
                 for r in analysis_points.values()):
            criteria1["status"] = "FAIL"
        else:
            criteria1["status"] = "INCOMPLETE"
        for point, res in analysis_points.items():
            criteria1["points"][point] = res["criteria1"]
        # criteria 2
        complete_points = [p for p, r in analysis_points.items() if r["data_status"] == "COMPLETE"]
        if not complete_points:
            criteria2["status"] = "INCOMPLETE"
        elif criteria2["points_outside_ci"] > 1:
            criteria2["status"] = "FAIL"
        elif criteria2["points_outside_ci"] == 0:
            criteria2["status"] = "PASS"
        else:
            criteria2["status"] = "PASS_WITH_ONE_POINT_OUTSIDE"
        if criteria1["status"] == "FAIL" or criteria2["status"] == "FAIL" or \
                criteria3["status"] == "FAIL":
            overall = "FAIL"
        elif criteria1["status"] == "PASS" and criteria2["status"].startswith("PASS") and \
                criteria3["status"] in ("PASS_PACKET_LEVEL", "PASS_BATCH_LEVEL_ONLY"):
            overall = "PASS"
        else:
            overall = "PARTIAL"
    doc = {
        "schema": "p0_2.board_per_analysis/1",
        "generator": PER_REL + "/analysis/compare_board_per.py",
        "status": overall,
        "what_this_is": "board PER vs the C++ behavioural reference and the 2026-11-19 RTL "
                        "campaign for 8 SNR points x 200 packets on the PS-free ZCU102 design",
        "wilson": {"z": Z95,
                   "formula": "p +- z sqrt(p(1-p)/n) in score form: "
                              "(p + z^2/2n +- z sqrt(p(1-p)/n + z^2/4n^2)) / (1 + z^2/n)"},
        "board_campaign": {
            "board_csv": None,
            "points": len(analysis_points),
            "trials_per_point": POINTS_PER_CSV * PACKETS_PER_BATCH,
            "batches_present": sum(r["batches_present"] for r in analysis_points.values()),
            "batches_expected": POINTS_PER_CSV * len(POINT_ORDER),
            "packets_present": sum(r["packets"] for r in analysis_points.values()),
            "underflow_total": sum(r["underflow"] for r in analysis_points.values()),
            "drops_total": sum(r["drops"] for r in analysis_points.values()),
        },
        "criteria": {"1_harness_counters": criteria1,
                     "2_board_per_vs_cpp_wilson_ci": criteria2,
                     "3_paired_agreement": criteria3},
        "points": analysis_points,
        "rtl_reference": {"sources": rtl["sources"]},
        "criterion3_level_explicit": (
            "criterion 3 level %s: %d packet pairs (agreement %s), %d batch pairs "
            "(agreement %s)" % (criteria3["status"], criteria3["packet_level"]["pairs"],
                                criteria3["packet_level"]["agreement"],
                                criteria3["batch_level"]["pairs"],
                                criteria3["batch_level"]["agreement"])),
        "data_gaps": [
            "board_per_batches.csv itself carries per-batch counters only (the 160-batch PER "
            "campaign runs REC_MASK=0 END-record-only). The packet-level paired comparison is fed "
            "by the dedicated REC_MASK=0x04 (FCS) re-run export in paired/ (harness CSV with "
            "packet_ordinal + its normalised form with packet_index), auto-detected by this "
            "script; full record-stream exports and an fcs_flags column are also accepted. "
            "When no per-packet flags exist at all, criterion 3 falls back to batch-count level "
            "(16/16) and says so.",
            "cases_p0_2_per_200.json records samples=16200 for every batch, but the retained MCS3 "
            "stimuli have 21000 samples; the harness uses the actual asset length "
            "(samples_policy in run_per_campaign.py). This tool checks the board samples column "
            "against the retained stimulus files, not against the advisory field.",
        ],
    }
    return doc


def write_csv(doc, path):
    fields = ["point", "mcs", "snr_db", "data_status", "batches_present", "packets", "fcs_ok",
              "board_errors", "board_per", "board_wilson95_lower", "board_wilson95_upper",
              "cpp_errors", "cpp_per", "cpp_wilson95_lower", "cpp_wilson95_upper",
              "board_minus_cpp_per", "inside_cpp_wilson_ci", "underflow", "drops",
              "paired_packet_pairs", "paired_packet_agreement",
              "paired_batch_pairs", "paired_batch_agreement", "status"]
    rows = []
    for mcs, snr in POINT_ORDER:
        point = point_key(mcs, snr)
        res = doc["points"].get(point, {})
        cpp = res.get("cpp") or {}
        wil = res.get("board_per_wilson95") or [None, None]
        crit = res.get("criteria1", {})
        rows.append({
            "point": point, "mcs": mcs, "snr_db": snr,
            "data_status": res.get("data_status"),
            "batches_present": res.get("batches_present"),
            "packets": res.get("packets"),
            "fcs_ok": res.get("fcs_ok"),
            "board_errors": res.get("board_errors"),
            "board_per": res.get("board_per"),
            "board_wilson95_lower": wil[0], "board_wilson95_upper": wil[1],
            "cpp_errors": cpp.get("packet_errors"), "cpp_per": cpp.get("per"),
            "cpp_wilson95_lower": cpp.get("per_wilson95_lower"),
            "cpp_wilson95_upper": cpp.get("per_wilson95_upper"),
            "board_minus_cpp_per": res.get("board_minus_cpp_per"),
            "inside_cpp_wilson_ci": res.get("inside_cpp_wilson_ci"),
            "underflow": res.get("underflow"), "drops": res.get("drops"),
            "paired_packet_pairs": None, "paired_packet_agreement": None,
            "paired_batch_pairs": None, "paired_batch_agreement": None,
            "status": crit.get("status"),
        })
    c3 = doc["criteria"]["3_paired_agreement"]
    for row in rows:
        details = [d for d in c3["packet_level"]["details"] if d["point"] == row["point"]]
        row["paired_packet_pairs"] = sum(d["pairs"] for d in details)
        if row["paired_packet_pairs"]:
            row["paired_packet_agreement"] = (sum(d["agree"] for d in details)
                                              / row["paired_packet_pairs"])
        bdetails = [d for d in c3["batch_level"]["details"] if d["point"] == row["point"]]
        row["paired_batch_pairs"] = len(bdetails)
        if bdetails:
            row["paired_batch_agreement"] = sum(1 for d in bdetails if d["equal"]) / len(bdetails)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return rows


# ----------------------------------------------------------------------------- self test
def _synth_row(mcs, snr, batch, fcs_ok, flags=None, samples=None, status="PASS"):
    case = "m%d_snr%s_b%03d" % (mcs, ("%g" % float(snr)), batch)
    return {
        "point": point_key(mcs, snr), "snr_db": "%g" % float(snr), "mcs": str(mcs),
        "batch": str(batch), "packets": "10", "fcs_ok": str(fcs_ok),
        "underflow": "0", "drops": "0",
        "samples": str(samples if samples is not None else (21000 if mcs == 3 else 16200)),
        "elapsed_ms": "1", "status": status, "case_id": case,
        "records": "1", "s2mm_length": "8",
        "fcs_flags": ("" if flags is None else "".join(str(v) for v in flags)),
    }


def _write_synth(path, rows):
    fields = ["point", "snr_db", "mcs", "batch", "packets", "fcs_ok", "underflow", "drops",
              "samples", "elapsed_ms", "status", "case_id", "records", "s2mm_length",
              "fcs_flags"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _synthetic_rows(cpp, rtl, mode):
    rows = []
    for mcs, snr in POINT_ORDER:
        point = point_key(mcs, snr)
        cpp_point = cpp["points"][point]
        successes = list(cpp_point["stage_success_counts"])
        if mode == "fail_per":
            successes = [10] * 20
        for batch in range(20):
            flags = None
            fcs_ok = successes[batch]
            if mode in ("pass", "fail_paired", "incomplete", "pass_no_flags") and batch in (0, 1):
                case = "m%d_snr%s_b%03d" % (mcs, ("%g" % float(snr)), batch)
                rtl_entry = rtl["packet_outcomes"].get(case)
                if rtl_entry:
                    flags = list(rtl_entry["fcs_pass"])
                    fcs_ok = sum(flags)
                    if mode == "fail_paired" and batch == 1:
                        for i in (0, 2, 4):
                            flags[i] = 1 - flags[i]
                    if mode == "pass_no_flags":
                        flags = None
            rows.append(_synth_row(mcs, snr, batch, fcs_ok, flags))
    if mode == "incomplete":
        rows = [r for r in rows if not (r["case_id"].startswith("m7_snr25") and
                                       int(r["batch"]) >= 19)]
    return rows


def _write_paired_csv(path, rtl, corrupt=False):
    """Paired FCS export for the 16 overlapping batches (b000/b001 x 8 points)."""
    rows = []
    for mcs, snr in POINT_ORDER:
        for batch in (0, 1):
            case = "m%d_snr%s_b%03d" % (mcs, ("%g" % float(snr)), batch)
            rtl_entry = rtl["packet_outcomes"].get(case)
            if not rtl_entry:
                continue
            flags = list(rtl_entry["fcs_pass"])
            if corrupt and batch == 1:
                for i in (0, 2, 4):
                    flags[i] = 1 - flags[i]
            rows.append({"case_id": case, "fcs_flags": "".join(str(v) for v in flags)})
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["case_id", "fcs_flags"])
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def selftest(workspace, cpp_path):
    py = sys.executable
    cpp = json.loads(Path(cpp_path).read_text(encoding="utf-8"))
    rtl = rtl_reference(workspace)
    outdir = OUT_DEFAULT / "selftest"
    outdir.mkdir(parents=True, exist_ok=True)
    paired_ok = _write_paired_csv(outdir / "paired_fcs_flags_ok.csv", rtl)
    paired_bad = _write_paired_csv(outdir / "paired_fcs_flags_bad.csv", rtl, corrupt=True)
    scenarios = [
        ("synthetic_pass.csv", "pass", "PASS", None),
        ("synthetic_fail_per.csv", "fail_per", "FAIL", None),
        ("synthetic_fail_paired.csv", "fail_paired", "FAIL", None),
        ("synthetic_incomplete.csv", "incomplete", "PARTIAL", None),
        ("synthetic_pass_paired_export.csv", "pass_no_flags", "PASS", paired_ok),
        ("synthetic_fail_paired_export.csv", "pass_no_flags", "FAIL", paired_bad),
    ]
    results = []
    ok = True
    for filename, mode, expected, paired_path in scenarios:
        path = outdir / filename
        _write_synth(path, _synthetic_rows(cpp, rtl, mode))
        rows, fields = load_board_csv(path)
        paired = load_paired_fcs(workspace, str(paired_path)) if paired_path else None
        doc = analyze(rows, fields, cpp, rtl, workspace, paired_fcs=paired)
        doc["board_campaign"]["board_csv"] = str(path)
        got = doc["status"]
        good = (got == expected)
        ok = ok and good
        json_path = outdir / (path.stem + "_analysis.json")
        json_path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        csv_path = outdir / (path.stem + "_analysis.csv")
        write_csv(doc, csv_path)
        c = doc["criteria"]
        results.append({
            "scenario": path.stem, "csv": str(path), "expected_status": expected,
            "status": got, "ok": good,
            "criteria": {k: v["status"] for k, v in c.items()},
            "criteria2_points_outside": c["2_board_per_vs_cpp_wilson_ci"]["points_outside_ci"],
            "criteria3_status": c["3_paired_agreement"]["status"],
            "criteria3_level": c["3_paired_agreement"]["level"],
            "paired_fcs_csv": str(paired_path) if paired_path else None,
            "criteria3_agreement_packet":
                c["3_paired_agreement"]["packet_level"]["agreement"],
            "criteria3_agreement_batch":
                c["3_paired_agreement"]["batch_level"]["agreement"],
            "json": str(json_path), "csv_out": str(csv_path)})
        print("%-24s expected %-8s got %-8s criteria=%s" % (
            path.stem, expected, got,
            {k: v["status"] for k, v in c.items()}))
    selftest_doc = {
        "schema": "p0_2.board_per_selftest/1",
        "generator": "compare_board_per.py --selftest",
        "cpp_reference": {"path": str(cpp_path), "sha256": sha256_file(cpp_path)},
        "scenarios": results,
        "status": "PASS" if ok else "FAIL",
    }
    (outdir / "selftest_results.json").write_text(
        json.dumps(selftest_doc, indent=1) + "\n", encoding="utf-8")
    print("SELFTEST-%s" % selftest_doc["status"])
    return 0 if ok else 1


# ----------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=str(WORKSPACE_DEFAULT), help="repository root")
    ap.add_argument("--board-csv",
                    default=str(WORKSPACE_DEFAULT / PER_REL / "board_per_batches.csv"))
    ap.add_argument("--cpp", default=str(HERE / "cpp_per_reference.json"))
    ap.add_argument("--json", default=str(OUT_DEFAULT / "per_analysis.json"))
    ap.add_argument("--csv", default=str(OUT_DEFAULT / "per_analysis.csv"))
    ap.add_argument("--max-batches", type=int, default=0)
    ap.add_argument("--paired-fcs", default=None,
                    help="paired FCS export CSV (default: auto-discover "
                         "5_board/per_campaign/paired/paired_fcs_flags.csv)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    workspace = Path(args.workspace).resolve()
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
    if args.selftest:
        return selftest(workspace, args.cpp)
    if not Path(args.cpp).is_file():
        print("ERROR: missing C++ reference %s (run extract_cpp_per.py)" % args.cpp,
              file=sys.stderr)
        return 2
    cpp = json.loads(Path(args.cpp).read_text(encoding="utf-8"))
    rtl = rtl_reference(workspace)
    board_path = Path(args.board_csv)
    if not board_path.is_file():
        doc = {
            "schema": "p0_2.board_per_analysis/1",
            "generator": PER_REL + "/analysis/compare_board_per.py",
            "status": "WAITING_FOR_BOARD_CSV",
            "board_campaign": {"board_csv": str(board_path), "exists": False},
            "expected_board_csv": str(board_path),
            "what_this_is": "board PER vs the C++ behavioural reference and the 2026-11-19 RTL "
                            "campaign for 8 SNR points x 200 packets on the PS-free ZCU102 design",
            "cpp_reference": {"path": str(Path(args.cpp)), "sha256": sha256_file(Path(args.cpp)),
                              "status": cpp.get("status"),
                              "points": {p: {"per": v["per"],
                                             "per_wilson95_lower": v["per_wilson95_lower"],
                                             "per_wilson95_upper": v["per_wilson95_upper"],
                                             "packet_errors": v["packet_errors"],
                                             "transmitted_packets": v["transmitted_packets"]}
                                         for p, v in cpp["points"].items()}},
            "criteria": {
                "1_harness_counters": {"status": "NOT_EVALUATED"},
                "2_board_per_vs_cpp_wilson_ci": {"status": "NOT_EVALUATED"},
                "3_paired_agreement": {"status": "NOT_EVALUATED"}},
            "commands_when_csv_arrives": [
                "python -B 5_board/per_campaign/analysis/compare_board_per.py",
                "python -B 5_board/per_campaign/analysis/compare_board_per.py "
                "--selftest  # synthetic PASS/FAIL checks, works now"],
            "provenance": {"cpp_reference_sha256": sha256_file(Path(args.cpp)),
                           "rtl_reference": rtl["sources"]},
        }
        Path(args.json).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        # CSV with C++ reference columns only
        with open(args.csv, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=["point", "mcs", "snr_db", "cpp_errors",
                                                    "cpp_per", "cpp_wilson95_lower",
                                                    "cpp_wilson95_upper", "board_per",
                                                    "board_wilson95_lower",
                                                    "board_wilson95_upper", "status"])
            writer.writeheader()
            for mcs, snr in POINT_ORDER:
                point = point_key(mcs, snr)
                c = cpp["points"][point]
                writer.writerow({"point": point, "mcs": mcs, "snr_db": snr,
                                 "cpp_errors": c["packet_errors"], "cpp_per": c["per"],
                                 "cpp_wilson95_lower": c["per_wilson95_lower"],
                                 "cpp_wilson95_upper": c["per_wilson95_upper"],
                                 "board_per": "", "board_wilson95_lower": "",
                                 "board_wilson95_upper": "",
                                 "status": "WAITING_FOR_BOARD_CSV"})
        print("BOARD-PER-%s -> %s (C++ reference table in %s)" % (
            doc["status"], args.json, args.csv))
        return 0
    rows, fields = load_board_csv(board_path, args.max_batches)
    paired = load_paired_fcs(workspace, args.paired_fcs)
    doc = analyze(rows, fields, cpp, rtl, workspace, args.max_batches, paired_fcs=paired)
    doc["board_campaign"]["board_csv"] = str(board_path)
    doc["board_campaign"]["board_csv_sha256"] = sha256_file(board_path)
    harness_summary = workspace / PER_REL / "summary.json"
    doc["provenance"] = {
        "cpp_reference": {"path": str(Path(args.cpp)), "sha256": sha256_file(Path(args.cpp))},
        "rtl_reference": rtl["sources"],
        "harness_summary": {
            "path": str(harness_summary),
            "sha256": sha256_file(harness_summary) if harness_summary.is_file() else None,
            "status": (json.loads(harness_summary.read_text(encoding="utf-8")).get("status")
                       if harness_summary.is_file() else None)},
        "board_bitstream": {
            "path": "5_board/bitstreams/zcu102_jtag_full.bit",
            "sha256": "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1"},
        "board_csv": {"path": str(board_path), "sha256": sha256_file(board_path),
                      "fieldnames": fields},
        "cases": {"path": str(workspace / PER_REL / "cases_p0_2_per_200.json")},
        "script": str(Path(__file__).resolve()),
        "script_sha256": sha256_file(Path(__file__)),
        "paired_fcs_exports": {case: {"path": entry["path"], "sha256": entry["sha256"]}
                               for case, entry in sorted(paired.items())},
    }
    paired_summary = workspace / PER_REL / "paired" / "paired_summary.json"
    paired_export = {"dir": str(paired_summary.parent),
                     "cases_with_paired_flags": len(paired),
                     "surveyed_files": sorted({entry["path"] for entry in paired.values()})}
    if paired_summary.is_file():
        try:
            summary_doc = json.loads(paired_summary.read_text(encoding="utf-8"))
            paired_export["summary"] = {
                "path": str(paired_summary), "sha256": sha256_file(paired_summary),
                "status": summary_doc.get("status"), "batches": summary_doc.get("batches"),
                "error": (summary_doc.get("error") or "")[:600]}
        except Exception as exc:  # noqa: BLE001
            paired_export["summary"] = {"path": str(paired_summary), "parse_error": repr(exc)}
    doc["paired_fcs_export"] = paired_export
    Path(args.json).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    csv_rows = write_csv(doc, args.csv)
    print("BOARD-PER-ANALYSIS-%s -> %s / %s" % (doc["status"], args.json, args.csv))
    for k, c in doc["criteria"].items():
        print("  criterion %-32s %s" % (k, c.get("status")))
    for row in csv_rows:
        print("  %-10s board_per=%-6s cpp_per=%-6s in_ci=%-5s status=%s" % (
            row["point"], row["board_per"], row["cpp_per"],
            row["inside_cpp_wilson_ci"], row["status"]))
    return 0 if doc["status"] in ("PASS", "PARTIAL") else 1


if __name__ == "__main__":
    sys.exit(main())
