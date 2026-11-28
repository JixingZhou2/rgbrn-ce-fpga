"""Payload BER and all-transmission PER for isolated full-receiver cases.

This module reads receiver observations, never estimates missing bits.  The
supported packet format is 20-MHz, single-stream, non-aggregated HT/BCC MCS0--7.
The caller must verify successful simulation completion before analyzing it.
Packet slots are explicit, nonoverlapping half-open sample intervals and must
contain the complete receiver latency.  A slot reset or adequate guard prevents
one packet's delayed output from being attributed to the following packet.

Required backend logs (empty files mean no observation):
  packet_header_out.txt: iq_count valid psdu_length mcs [optional columns]
  data_byte_out.txt:     iq_count zero_based_psdu_byte_index hex_byte
  fcs_out.txt:           iq_count pass
Optional data_demod_out.txt: iq_count b0 b1 b2 b3 b4 b5, DATA only.
Traditional byte_out.txt mixes PHY headers and PSDU and is deliberately unused.

``packet_manifest`` is a dict with ``packets``.  Each packet supplies packet_id,
slot_start_sample, slot_end_sample, waveform_id, mcs, payload_hex and psdu_hex.
Payload/PSDU may instead be supplied in ``truth[waveform_id]``.  Optional fields
are channel_id (bootstrap cluster), bits_per_subcarrier and n_data_symbols.
Manifest iq_count_offset is subtracted from log timestamps, default zero.
The four PSDU FCS bytes must match independent Python/zlib CRC32, little endian.

Optional pre-FEC truth contains ``pre_fec_bits`` (one list of NbPSC bits per
data subcarrier), ``pre_fec_source`` (independent_tx or
clean_receiver_crc_checked), and ``independently_validated=True``.  Clean hard
decisions are only an explicitly labelled diagnostic reference; CRC-valid
decoding does not prove that every clean coded hard decision was error-free.
Use build_clean_truth to validate this reference against independent TX bytes.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import NormalDist
import zlib

import numpy as np

_NBPSC = (1, 2, 2, 4, 4, 6, 6, 6)
_NDBPS = (26, 52, 78, 104, 156, 208, 234, 260)


def wilson_interval(errors, attempts, confidence=.95):
    """Two-sided Wilson interval; binomial interpretation assumes iid packets."""
    if not isinstance(errors, (int, np.integer)) or not isinstance(attempts, (int, np.integer)):
        raise ValueError("Counts must be integers")
    if attempts <= 0 or not 0 <= errors <= attempts or not 0 < confidence < 1:
        raise ValueError("Require 0 <= errors <= positive attempts and 0 < confidence < 1")
    z = NormalDist().inv_cdf((1 + confidence) / 2)
    p, n = errors / attempts, attempts
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z / denom * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return {"confidence": confidence, "lower": max(0., center - half),
            "upper": min(1., center + half), "method": "Wilson_two_sided",
            "assumption": "independent_binomial_packet_trials"}


def zero_error_upper(attempts, confidence=.95):
    """Exact one-sided bound after ZERO errors in fixed N iid packet trials."""
    if not isinstance(attempts, (int, np.integer)) or attempts <= 0 or not 0 < confidence < 1:
        raise ValueError("Require positive integer attempts and 0 < confidence < 1")
    return -math.expm1(math.log1p(-confidence) / attempts)


def _load(value):
    return json.loads(Path(value).read_text(encoding="utf-8")) if isinstance(value, (str, Path)) else value


def _rows(path, required=False):
    if not path.is_file():
        if required:
            raise FileNotFoundError(f"Missing required receiver log: {path}")
        return []
    result = []
    previous = -1
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split()
        try:
            iq = int(fields[0])
        except (ValueError, IndexError) as exc:
            raise ValueError(f"Malformed timestamp at {path}:{line_no}") from exc
        if iq < previous:
            raise ValueError(f"Nonmonotonic timestamps at {path}:{line_no}")
        previous = iq
        result.append((iq, fields[1:]))
    return result


def _packet_specs(manifest, truth):
    manifest = _load(manifest)
    truth = _load(truth) if truth is not None else {}
    if not isinstance(manifest, dict) or not manifest.get("packets"):
        raise ValueError("packet_manifest must contain a nonempty packets list")
    if not isinstance(truth, dict):
        raise ValueError("truth must map waveform_id to a dictionary")
    if float(manifest.get("sampling_rate_hz", 20e6)) != 20e6:
        raise ValueError("Only 20-MHz sample-rate packet manifests are supported")
    result, seen = [], set()
    for item in manifest["packets"]:
        template = truth.get(str(item.get("waveform_id", item["packet_id"])), {})
        p = dict(template, **item)
        identity = str(p["packet_id"])
        if identity in seen:
            raise ValueError("Duplicate packet_id")
        seen.add(identity)
        start, end = int(p["slot_start_sample"]), int(p["slot_end_sample"])
        if start < 0 or end <= start:
            raise ValueError("Invalid half-open packet slot")
        mcs = int(p["mcs"])
        if not 0 <= mcs <= 7 or p.get("aggregated", False) or p.get("n_streams", 1) != 1:
            raise ValueError("Only single-stream non-aggregated HT/BCC MCS0--7 is supported")
        if p.get("channel_bandwidth", "CBW20") != "CBW20" or p.get("channel_coding", "BCC") != "BCC":
            raise ValueError("Only CBW20 BCC packets are supported")
        payload, psdu = bytes.fromhex(p["payload_hex"]), bytes.fromhex(p["psdu_hex"])
        if not payload or psdu != payload + zlib.crc32(payload).to_bytes(4, "little"):
            raise ValueError(f"Independent payload/PSDU CRC32 validation failed: {identity}")
        bpsc = _NBPSC[mcs]
        symbols = math.ceil((16 + 8 * len(psdu) + 6) / _NDBPS[mcs])
        if int(p.get("bits_per_subcarrier", bpsc)) != bpsc or int(p.get("n_data_symbols", symbols)) != symbols:
            raise ValueError("Modulation/data-symbol metadata disagrees with HT/BCC packet length")
        # If both manifest and template carry independent bytes they must agree.
        for key in ("payload_hex", "psdu_hex"):
            if key in template and bytes.fromhex(template[key]) != bytes.fromhex(p[key]):
                raise ValueError(f"Manifest/template truth conflict: {key}")
        reference = p.get("pre_fec_bits")
        if reference is not None:
            ref = np.asarray(reference)
            if ref.shape != (symbols * 52, bpsc) or not np.isin(ref, (0, 1)).all():
                raise ValueError("pre_fec_bits must contain exactly 52*NSYM rows of NbPSC binary bits")
            if p.get("pre_fec_source") not in ("independent_tx", "clean_receiver_crc_checked") or p.get("independently_validated") is not True:
                raise ValueError("Pre-FEC truth needs a declared, independently validated source")
            reference = ref.astype(np.uint8)
        p.update(packet_id=identity, start=start, end=end, payload=payload, psdu=psdu,
                 mcs=mcs, bpsc=bpsc, symbols=symbols, reference=reference)
        result.append(p)
    ordered = sorted(result, key=lambda p: p["start"])
    if any(a["end"] > b["start"] for a, b in zip(ordered, ordered[1:])):
        raise ValueError("Overlapping packet slots make association ambiguous")
    return manifest, result


def _bootstrap(records, error_key, bits_key, repetitions, seed):
    """Ratio-of-sums percentile interval; includes zero-observation packets."""
    cluster = {}
    for row in records:
        pair = cluster.setdefault(row["cluster_id"], [0, 0])
        pair[0] += row[error_key]
        pair[1] += row[bits_key]
    values = np.asarray(list(cluster.values()), dtype=np.float64)
    out = {"lower": None, "upper": None, "confidence": .95,
           "method": "cluster_percentile_ratio_of_sums", "clusters": len(values),
           "replicates": repetitions, "valid_replicates": 0,
           "unit": "channel_id_when_provided_else_packet_id"}
    # A percentile bootstrap cannot infer an upper bound when every observed
    # error count is zero (or every observed bit is wrong). Do not report [0,0].
    if not len(values) or values[:, 1].sum() == 0:
        out["unavailable_reason"] = "no_observed_bits"
    elif values[:, 0].sum() in (0, values[:, 1].sum()):
        out["unavailable_reason"] = "boundary_rate_no_nonparametric_tail_information"
    elif repetitions == 0 or len(values) < 2:
        out["unavailable_reason"] = "insufficient_clusters_or_disabled"
    else:
        rng, samples = np.random.default_rng(seed), []
        for first in range(0, repetitions, 64):
            index = rng.integers(len(values), size=(min(64, repetitions - first), len(values)))
            totals = values[index].sum(axis=1)
            keep = totals[:, 1] > 0
            samples.extend((totals[keep, 0] / totals[keep, 1]).tolist())
        if samples:
            lo, hi = np.quantile(samples, [.025, .975])
            out.update(lower=float(lo), upper=float(hi), valid_replicates=len(samples))
    return out


def analyze_case(case_dir, packet_manifest, truth=None, *, bootstrap_replicates=2000, seed=1):
    """Return JSON-serializable per_packet, aggregate and association diagnostics.

    PER success requires one correct header, every PSDU byte exactly matching
    independent TX truth, and exactly one subsequent passing FCS indication.
    Payload BER uses only known indexed payload bytes after the correct header;
    incomplete packets can contribute observed bits, never guessed missing bits.
    Duplicate byte indices or multiple valid headers make alignment ambiguous
    and exclude that slot from BER. Header/FCS bytes never enter payload BER.
    """
    if not isinstance(bootstrap_replicates, int) or bootstrap_replicates < 0:
        raise ValueError("bootstrap_replicates must be a nonnegative integer")
    root = Path(case_dir)
    manifest, packets = _packet_specs(packet_manifest, truth)
    completion_source = "caller"
    if (root / "case.json").is_file():
        case_metadata = _load(root / "case.json")
        if case_metadata.get("status") != "completed":
            raise ValueError("Receiver simulation is not completed; it cannot be counted as packet loss")
        completion_source = "completed_case.json_and_caller"
        recorded_stride = case_metadata.get("packet_stride_samples")
        if recorded_stride and manifest.get("stride_samples") and int(recorded_stride) != int(manifest["stride_samples"]):
            raise ValueError("Manifest stride disagrees with backend packet-isolation stride")
    offset = int(manifest.get("iq_count_offset", 0))
    names = {"header": "packet_header_out.txt", "byte": "data_byte_out.txt",
             "fcs": "fcs_out.txt", "demod": "data_demod_out.txt",
             "preamble": "long_preamble_detected.txt"}
    logs = {key: [(iq - offset, fields) for iq, fields in _rows(root / name, key in ("header", "byte", "fcs"))]
            for key, name in names.items()}
    result = []
    for p in packets:
        selected = {key: [(iq, fields) for iq, fields in rows if p["start"] <= iq < p["end"]]
                    for key, rows in logs.items()}
        headers = []
        for iq, f in selected["header"]:
            if len(f) < 3:
                raise ValueError("Header log requires valid, length and MCS")
            if int(f[0]) == 1:
                headers.append((iq, int(f[1]), int(f[2]), int(f[3]) if len(f) >= 4 else 1))
        header_ok = (len(headers) == 1 and headers[0][1:3] == (len(p["psdu"]), p["mcs"])
                     and headers[0][3] == 1)
        header_time = headers[0][0] if header_ok else p["end"]
        byte_rows = [(iq, f) for iq, f in selected["byte"] if iq >= header_time]
        received, duplicate, unknown, outside = {}, False, 0, 0
        for iq, f in byte_rows:
            if len(f) < 2:
                raise ValueError("DATA-byte log requires index and hex byte")
            index = int(f[0])
            if index in received:
                duplicate = True
            try:
                value = int(f[1], 16)
                if not 0 <= value <= 255:
                    raise ValueError()
            except ValueError:
                value = None
                unknown += 1
            received[index] = value
            if not 0 <= index < len(p["psdu"]):
                outside += 1
        aligned = header_ok and not duplicate
        observed = {i: v for i, v in received.items() if 0 <= i < len(p["payload"]) and v is not None} if aligned else {}
        post_errors = sum((value ^ p["payload"][index]).bit_count() for index, value in observed.items())
        complete = aligned and not outside and len(received) == len(p["psdu"]) and all(v is not None for v in received.values())
        exact = complete and all(received[i] == value for i, value in enumerate(p["psdu"]))
        fcs = [(iq, int(f[0])) for iq, f in selected["fcs"] if iq >= header_time]
        last_byte = max((iq for iq, _ in byte_rows), default=header_time)
        fcs_ok = len(fcs) == 1 and fcs[0][1] == 1 and fcs[0][0] >= last_byte
        success = bool(header_ok and exact and fcs_ok)
        pre_bits, pre_errors, pre_reason = 0, 0, "no_validated_pre_fec_reference"
        if p["reference"] is not None:
            demod = selected["demod"]
            if not header_ok:
                pre_reason = "header_not_uniquely_matched"
            elif len(demod) != len(p["reference"]):
                pre_reason = "incomplete_or_ambiguous_data_symbol_sequence"
            elif any(len(f) < p["bpsc"] or any(bit not in ("0", "1") for bit in f[:p["bpsc"]]) for _, f in demod):
                pre_reason = "unknown_hard_decision_bits"
            else:
                hard = np.asarray([[int(bit) for bit in f[:p["bpsc"]]] for _, f in demod], dtype=np.uint8)
                pre_errors = int(np.count_nonzero(hard != p["reference"]))
                pre_bits, pre_reason = hard.size, None
        reasons = []
        if not header_ok:
            reasons.append("missing_wrong_or_ambiguous_header")
        if not complete:
            reasons.append("missing_partial_or_ambiguous_psdu")
        elif not exact:
            reasons.append("decoded_psdu_mismatch")
        if not fcs_ok:
            reasons.append("missing_failed_or_ambiguous_fcs")
        result.append({"packet_id": p["packet_id"], "waveform_id": str(p.get("waveform_id", p["packet_id"])),
                       "channel_id": p.get("channel_id"), "cluster_id": str(p.get("channel_id") or p["packet_id"]),
                       "profile": p.get("profile"), "mcs": p["mcs"],
                       "detected": bool(selected["preamble"] or selected["header"] or selected["byte"] or selected["fcs"]),
                       "preamble_detected": bool(selected["preamble"]),
                       "header_ok": header_ok, "psdu_complete": bool(complete), "psdu_matches_tx": bool(exact),
                       "fcs_pass": bool(fcs_ok), "packet_success": success, "packet_error": int(not success),
                       "failure_reasons": reasons, "payload_bit_errors": post_errors,
                       "payload_observed_bits": 8 * len(observed), "payload_transmitted_bits": 8 * len(p["payload"]),
                       "payload_ber": post_errors / (8 * len(observed)) if observed else None,
                       "payload_coverage": len(observed) / len(p["payload"]),
                       "pre_fec_bit_errors": pre_errors, "pre_fec_observed_bits": int(pre_bits),
                       "pre_fec_transmitted_bits": p["symbols"] * 52 * p["bpsc"],
                       "pre_fec_ber": pre_errors / pre_bits if pre_bits else None,
                       "pre_fec_source": p.get("pre_fec_source"), "pre_fec_unavailable_reason": pre_reason,
                       "duplicate_byte_indices": duplicate, "unknown_bytes": unknown,
                       "out_of_range_bytes": outside, "observed_header_events": len(selected["header"]),
                       "observed_fcs_events": len(selected["fcs"])})
    n = len(result)
    errors = sum(r["packet_error"] for r in result)
    agg = {"transmitted_packets": n, "packet_errors": errors, "packet_successes": n - errors,
           "per": errors / n, "per_wilson95": wilson_interval(errors, n),
           "per_zero_error_upper95_one_sided": zero_error_upper(n) if errors == 0 else None,
           "detected_packets": sum(r["detected"] for r in result),
           "preamble_detected_packets": sum(r["preamble_detected"] for r in result),
           "header_ok_packets": sum(r["header_ok"] for r in result),
           "psdu_complete_packets": sum(r["psdu_complete"] for r in result),
           "independent_clusters": len({r["cluster_id"] for r in result}),
           "per_definition": "all_transmitted_slots; exact_PSDU_and_matching_header_and_passing_FCS_required",
           "ber_definition": "conditional_on_indexed_observable_bits; missing_bits_not_imputed",
           "payload_definition": "PSDU_without_four_FCS_bytes; excludes_PHY_headers",
           "detection_definition": "receiver_activity_within_slot; false_alarms_may_contribute; not_independent_probability_of_correct_detection",
           "binomial_ci_limitation": "iid fixed-size packet trials; repeated channel realizations may be correlated",
           "pre_fec_limitation": "complete DATA-only sequence required; clean hard-decision reference is diagnostic, not independent coded-bit truth"}
    for prefix, ekey, bkey, tkey in (
            ("payload", "payload_bit_errors", "payload_observed_bits", "payload_transmitted_bits"),
            ("pre_fec", "pre_fec_bit_errors", "pre_fec_observed_bits", "pre_fec_transmitted_bits")):
        e, b, total = (sum(r[key] for r in result) for key in (ekey, bkey, tkey))
        agg.update({f"{prefix}_bit_errors": e, f"{prefix}_observed_bits": b,
                    f"{prefix}_transmitted_bits": total, f"{prefix}_ber": e / b if b else None,
                    f"{prefix}_coverage": b / total, f"{prefix}_ber_cluster_ci95":
                    _bootstrap(result, ekey, bkey, bootstrap_replicates, seed)})
    outside_slots = {key: sum(not any(p["start"] <= iq < p["end"] for p in packets) for iq, _ in rows)
                     for key, rows in logs.items()}
    return {"per_packet": result, "aggregate": agg,
            "diagnostics": {"events_outside_transmission_slots": outside_slots,
                            "iq_count_offset": offset, "traditional_mixed_byte_log_used": False,
                            "simulation_completion_verified_by": completion_source}}


def build_clean_truth(case_dir, packet_manifest):
    """Validate clean RX against independent TX bytes and extract DATA templates.

    Every clean packet must pass strict PER checks. Hard-decision templates are
    available only when DATA-row counts match the independently calculated
    symbol count. Multiple copies of a waveform must produce identical bits.
    This is not an independently implemented convolutional encoder reference.
    """
    manifest, packets = _packet_specs(packet_manifest, None)
    checked = analyze_case(case_dir, packet_manifest, bootstrap_replicates=0)
    if checked["aggregate"]["packet_errors"]:
        raise ValueError("Clean receiver failed independent TX/CRC/header validation")
    rows = _rows(Path(case_dir) / "data_demod_out.txt", required=True)
    offset = int(manifest.get("iq_count_offset", 0))
    result = {}
    for p in packets:
        selected = [f for iq, f in rows if p["start"] <= iq - offset < p["end"]]
        if len(selected) != p["symbols"] * 52 or any(len(f) < p["bpsc"] or any(b not in ("0", "1") for b in f[:p["bpsc"]]) for f in selected):
            raise ValueError("Clean DATA hard-decision sequence cannot be structurally aligned")
        bits = [[int(b) for b in f[:p["bpsc"]]] for f in selected]
        key = str(p.get("waveform_id", p["packet_id"]))
        value = {"payload_hex": p["payload"].hex(), "psdu_hex": p["psdu"].hex(),
                 "pre_fec_bits": bits, "pre_fec_source": "clean_receiver_crc_checked",
                 "independently_validated": True,
                 "validation": "decoded_clean_PSDU_equals_independent_TX; independent_zlib_CRC32; receiver_FCS_pass",
                 "limitation": "clean_coded_hard_bits_are_not_independently_encoded_TX_truth"}
        if key in result and result[key] != value:
            raise ValueError("Clean copies of the same waveform disagree")
        result[key] = value
    return result
