#!/usr/bin/env python3
"""compare_records.py -- offline comparator of a PS-free ZCU102 board record dump against the
RTL golden reference produced by the 2026-11-19 campaign (verification/jtag_axi_20261121/golden).

Board record file: one 16-hex-digit value per line (the format the board_case harness writes from
the ofdm_rx_dma_bridge S2MM stream):
    [63:60] type, [59:56] = 0, [55:32] sample index, [31:0] payload
    1 BYTE  {byte_count[15:0], 8'h00, byte_out[7:0]}
    2 FCS   {pkt_rate[7:0], pkt_len[15:0], 7'b0, fcs_ok}
    3 HDR   {pkt_rate[7:0], pkt_len[15:0], 3'b0, ht_sgi, ht_aggr_last, ht_aggr, ht_unsupport,
             pkt_header_valid}
    4 PHYLEN{phy_len_valid, 6'b0, n_ofdm_sym[14:0], n_bit_in_last_sym[9:0]}
    5 CSI   {I16, Q16}
    6 EQ    {I16, Q16}                      (not recorded with REC_MASK=0xBE)
    7 SYNC  {phase_offset_taken[15:0], 14'b0, long_rise, short_rise}
   15 END   {samples presented}              (must be the last record)

Comparison policy
-----------------
The bridge merges seven per-type FIFOs round-robin into one stream, so the ORDER BETWEEN record
types is an implementation detail of the bridge (and of the AXI-DMA drain), while the content of
each type and its sample index are DUT results.  The comparator therefore requires
  * identical per-type sequences (timestamp + full payload, in order),
  * identical record counts by type,
  * one END record, last, with payload == samples written (and its timestamp reported),
  * PKTS / FCS_OK derived from the FCS records == the campaign expected counters,
and reports the full-stream equality as information only.

Usage:
  python compare_records.py --case m7_snr22_b000 --board board_records.txt [--json out.json]
  python compare_records.py --case m7_snr20_b000 --board r.txt --drops 0 --underflow 0
  python compare_records.py --self-test
  python compare_records.py --case m7_snr22_b000 --golden-only        # summarize golden
Exit code: 0 = PASS, 1 = FAIL, 2 = usage/input error.
"""
import argparse
import hashlib
import json
import sys
import tempfile
from collections import Counter, OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TYPES = {1: "BYTE", 2: "FCS", 3: "HDR", 4: "PHYLEN", 5: "CSI", 6: "EQ", 7: "SYNC", 15: "END"}
MANDATORY_CHECKS = [
    "format_reserved_bits_zero",
    "record_count_equal",
    "counts_by_type_equal",
    "byte_sequence_identical",
    "fcs_sequence_identical",
    "fcs_flag_sequence_equal",
    "hdr_sequence_identical",
    "phylen_sequence_identical",
    "csi_sequence_identical",
    "sync_sequence_identical",
    "end_record_last",
    "end_record_count",
    "end_payload_equals_samples_written",
    "pkts_equals_expected",
    "fcs_ok_equals_expected",
]
OPTIONAL_CHECKS = ["end_timestamp_equals_samples_written", "no_dropped_records", "no_underflow"]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_records(path, allow_trailing_zero=False):
    """Load a board/golden record file -> ([(type, sample_index, payload), ...], meta)."""
    path = Path(path)
    recs = []
    trailing = 0
    reserved_nonzero = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if len(line) != 16 or any(c not in "0123456789abcdefABCDEF" for c in line):
                raise ValueError("%s:%d expected one 16-hex-digit value, got %r" % (path, lineno, line))
            value = int(line, 16)
            if value == 0 and allow_trailing_zero:
                trailing += 1
                continue
            if trailing:
                raise ValueError("%s:%d non-zero record after zero padding" % (path, lineno))
            if (value >> 56) & 0xF:
                reserved_nonzero += 1
            recs.append((((value >> 60) & 0xF), ((value >> 32) & 0xFFFFFF), value & 0xFFFFFFFF))
    meta = {"path": str(path), "sha256": sha256_file(path), "records": len(recs),
            "reserved_bits_nonzero": reserved_nonzero}
    return recs, meta


def by_type(recs):
    grouped = {}
    for rtype, ts, payload in recs:
        grouped.setdefault(rtype, []).append((ts, payload))
    return grouped


def sequence_equal(board_seq, golden_seq):
    n = min(len(board_seq), len(golden_seq))
    mismatches = []
    for i in range(n):
        if board_seq[i] != golden_seq[i]:
            mismatches.append({
                "index": i,
                "board": list(board_seq[i]),
                "golden": list(golden_seq[i]),
            })
    equal = len(board_seq) == len(golden_seq) and not mismatches
    return {"equal": equal, "board_records": len(board_seq),
            "golden_records": len(golden_seq), "mismatches": len(mismatches),
            "first_mismatches": mismatches[:5]}


def fcs_fields(payload):
    return {"rate": (payload >> 24) & 0xFF, "len": (payload >> 8) & 0xFFFF,
            "ok": payload & 1}


def hdr_fields(payload):
    return {"rate": (payload >> 24) & 0xFF, "len": (payload >> 8) & 0xFFFF,
            "flags": payload & 0x1F}


def phylen_fields(payload):
    return {"phy_len_valid": (payload >> 31) & 1, "n_ofdm_sym": (payload >> 10) & 0x7FFF,
            "n_bit_in_last_sym": payload & 0x3FF}


def end_record(recs):
    ends = [r for r in recs if r[0] == 15]
    if not ends:
        return None
    ts, payload = ends[-1][1], ends[-1][2]
    return {"count": len(ends), "timestamp": ts, "payload": payload,
            "is_last": recs[-1][0] == 15}


def derive_counters(recs):
    fcs = [fcs_fields(p) for t, _, p in recs if t == 2]
    return {"PKTS": len(fcs), "FCS_OK": sum(1 for f in fcs if f["ok"]),
            "FCS_FLAGS": [f["ok"] for f in fcs]}


def describe_file(path):
    p = Path(path)
    return {"path": str(p), "sha256": sha256_file(p), "exists": p.exists()}


def load_reference(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_golden(reference, case, override=None):
    if override:
        return Path(override)
    entry = reference["board_cases"][case]["golden_records"]
    if "file" in entry:
        candidate = HERE / entry["file"]
        if candidate.exists():
            return candidate
    return Path(entry["path"])


def compare(board_path, golden_path, expected, samples_written,
            drops=None, underflow=None, allow_trailing_zero=False, full_stream_info=True):
    board, board_meta = load_records(board_path, allow_trailing_zero)
    golden, golden_meta = load_records(golden_path, allow_trailing_zero)
    gtype = by_type(golden)
    btype = by_type(board)
    all_types = sorted(set(gtype) | set(btype))
    counts = {}
    seq = {}
    for rtype in all_types:
        name = TYPES.get(rtype, "T%d" % rtype)
        counts[name] = {"board": len(btype.get(rtype, [])), "golden": len(gtype.get(rtype, []))}
        seq[name] = sequence_equal(btype.get(rtype, []), gtype.get(rtype, []))

    board_counts = {TYPES.get(k, "T%d" % k): v for k, v in
                    Counter(t for t, _, _ in board).items()}
    golden_counts = {TYPES.get(k, "T%d" % k): v for k, v in
                     Counter(t for t, _, _ in golden).items()}
    board_ctr = derive_counters(board)
    b_fcs = [(ts, fcs_fields(p)) for t, ts, p in board if t == 2]
    g_fcs = [(ts, fcs_fields(p)) for t, ts, p in golden if t == 2]
    b_hdr = [(ts, hdr_fields(p)) for t, ts, p in board if t == 3]
    g_hdr = [(ts, hdr_fields(p)) for t, ts, p in golden if t == 3]
    b_phy = [(ts, phylen_fields(p)) for t, ts, p in board if t == 4]
    g_phy = [(ts, phylen_fields(p)) for t, ts, p in golden if t == 4]
    b_end = end_record(board)
    g_end = end_record(golden)

    checks = OrderedDict()
    checks["format_reserved_bits_zero"] = (board_meta["reserved_bits_nonzero"] == 0 and
                                          golden_meta["reserved_bits_nonzero"] == 0)
    board_meta["format_ok"] = checks["format_reserved_bits_zero"]
    checks["record_count_equal"] = len(board) == len(golden)
    checks["counts_by_type_equal"] = all(c["board"] == c["golden"] for c in counts.values())
    checks["byte_sequence_identical"] = seq.get("BYTE", {"equal": True})["equal"] and \
        seq.get("BYTE", {"board_records": 0})["board_records"] == seq.get("BYTE", {"golden_records": 0})["golden_records"]
    checks["fcs_sequence_identical"] = seq.get("FCS", {"equal": True})["equal"]
    checks["fcs_flag_sequence_equal"] = board_ctr["FCS_FLAGS"] == \
        derive_counters(golden)["FCS_FLAGS"]
    checks["hdr_sequence_identical"] = seq.get("HDR", {"equal": True})["equal"]
    checks["phylen_sequence_identical"] = seq.get("PHYLEN", {"equal": True})["equal"]
    checks["csi_sequence_identical"] = seq.get("CSI", {"equal": True})["equal"]
    checks["sync_sequence_identical"] = seq.get("SYNC", {"equal": True})["equal"]
    checks["end_record_last"] = bool(b_end and b_end["is_last"])
    checks["end_record_count"] = bool(b_end and b_end["count"] == 1)
    checks["end_payload_equals_samples_written"] = bool(
        b_end and samples_written is not None and b_end["payload"] == samples_written)
    checks["pkts_equals_expected"] = expected.get("PKTS") is None or \
        board_ctr["PKTS"] == expected["PKTS"]
    checks["fcs_ok_equals_expected"] = expected.get("FCS_OK") is None or \
        board_ctr["FCS_OK"] == expected["FCS_OK"]
    checks["end_timestamp_equals_samples_written"] = bool(
        b_end and samples_written is not None and b_end["timestamp"] == samples_written)
    checks["no_dropped_records"] = True if drops is None else drops == 0
    checks["no_underflow"] = True if underflow is None else underflow == 0

    failures = [k for k in MANDATORY_CHECKS if not checks.get(k, False)]
    if drops is not None and not checks["no_dropped_records"]:
        failures.append("no_dropped_records")
    if underflow is not None and not checks["no_underflow"]:
        failures.append("no_underflow")
    verdict = "PASS" if not failures else "FAIL"
    result = {
        "schema": "jtag_axi_record_compare_v1",
        "case": expected.get("case"),
        "board_file": board_meta,
        "golden_file": golden_meta,
        "expected": expected,
        "observed": {
            "records": len(board),
            "counts_by_type": board_counts,
            "PKTS": board_ctr["PKTS"],
            "FCS_OK": board_ctr["FCS_OK"],
            "FCS_FLAGS": board_ctr["FCS_FLAGS"],
            "END": b_end,
            "DROPS": drops,
            "UNDERFLOW": underflow,
        },
        "golden_reference": {
            "records": len(golden),
            "counts_by_type": golden_counts,
            "PKTS": derive_counters(golden)["PKTS"],
            "FCS_OK": derive_counters(golden)["FCS_OK"],
            "FCS_FLAGS": derive_counters(golden)["FCS_FLAGS"],
            "END": g_end,
        },
        "counts_by_type": counts,
        "checks": checks,
        "csi_payload_sequence": seq.get("CSI", {}),
        "fcs_sequences": {"equal": seq.get("FCS", {}).get("equal"),
                          "board": [[ts, f] for ts, f in b_fcs],
                          "golden": [[ts, f] for ts, f in g_fcs]},
        "hdr_sequences_equal": seq.get("HDR", {}).get("equal"),
        "phylen_sequences_equal": seq.get("PHYLEN", {}).get("equal"),
        "sync_sequences_equal": seq.get("SYNC", {}).get("equal"),
        "full_stream_identical": board == golden,
        "verdict": verdict,
        "failures": failures,
        "notes": [
            "Per-type sequences are authoritative; cross-type order is not compared because the "
            "bridge merges seven per-type FIFOs round-robin.",
            "PKTS = number of FCS records, FCS_OK = FCS records with payload bit0 = 1.",
        ],
    }
    return result


def print_summary(result):
    obs, ref, checks = result["observed"], result["golden_reference"], result["checks"]
    print("CASE %s   VERDICT %s" % (result["case"], result["verdict"]))
    print("  board : %s (%d records, sha256 %s)" % (result["board_file"]["path"],
                                                    obs["records"], result["board_file"]["sha256"][:16]))
    print("  golden: %s (%d records, sha256 %s)" % (result["golden_file"]["path"],
                                                    ref["records"], result["golden_file"]["sha256"][:16]))
    print("  counts by type (board/golden): %s" % json.dumps(
        {k: [v["board"], v["golden"]] for k, v in result["counts_by_type"].items()}))
    print("  PKTS %d (expected %s)   FCS_OK %d (expected %s)   FCS flags %s (golden %s)" % (
        obs["PKTS"], result["expected"].get("PKTS"), obs["FCS_OK"],
        result["expected"].get("FCS_OK"), obs["FCS_FLAGS"], ref["FCS_FLAGS"]))
    print("  END: board %s" % json.dumps(obs["END"]))
    csi = result["csi_payload_sequence"]
    csi_matched = csi.get("board_records", 0) - csi.get("mismatches", 0)
    print("  CSI payload sequence: %d/%d match (golden %d), %d mismatches%s" % (
        csi_matched, csi.get("board_records", 0), ref["counts_by_type"].get("CSI", 0),
        csi.get("mismatches", 0),
        "" if csi.get("equal") else "  <-- FAIL"))
    if result["csi_payload_sequence"].get("first_mismatches"):
        for mm in result["csi_payload_sequence"]["first_mismatches"][:3]:
            print("    CSI #%d board %s golden %s" % (mm["index"], mm["board"], mm["golden"]))
    print("  full-stream (cross-type) identical: %s  (informational)" %
          result["full_stream_identical"])
    for key in MANDATORY_CHECKS + OPTIONAL_CHECKS:
        if key in checks and not checks[key]:
            print("  FAILED CHECK: %s" % key)
    print("  notes: %s" % "; ".join(result["notes"]))
    print("COMPARE-%s" % result["verdict"])


# --------------------------------------------------------------------------- self test
def _synthetic_reorder(recs):
    """Reorder across types while keeping every per-type sequence: block records by type.
    This is a legal 'different bridge merge order' input for the comparator (per-type order is
    preserved) and guarantees full_stream_identical == False."""
    return sorted(recs, key=lambda r: (r[0], r[1]))


def _write_records(path, recs):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for rtype, ts, payload in recs:
            fh.write("%016x\n" % ((rtype << 60) | (ts << 32) | payload))


def _run_case_check(compare_fn, tmpdir, name, recs, golden, expected, samples_written,
                    expect_verdict, drops=None, underflow=None, allow_trailing_zero=False,
                    padding=0):
    path = Path(tmpdir) / (name + ".txt")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for rtype, ts, payload in recs:
            fh.write("%016x\n" % ((rtype << 60) | (ts << 32) | payload))
        for _ in range(padding):
            fh.write("%016x\n" % 0)
    res = compare(str(path), str(golden), expected, samples_written,
                  drops=drops, underflow=underflow, allow_trailing_zero=allow_trailing_zero)
    ok = res["verdict"] == expect_verdict
    print("  %-58s expect %-4s got %-4s %s" % (name, expect_verdict, res["verdict"],
                                               "OK" if ok else "SELFTEST-FAILURE"))
    return ok, res


def self_test(reference_path):
    reference = load_reference(reference_path)
    all_ok = True
    with tempfile.TemporaryDirectory(prefix="rec_cmp_selftest_") as tmp:
        for case in sorted(reference["board_cases"]):
            info = reference["board_cases"][case]
            golden = resolve_golden(reference, case)
            expected = {"case": case, "PKTS": info["expected_counters"]["PKTS"],
                        "FCS_OK": info["expected_counters"]["FCS_OK"]}
            samples = info["stimulus"]["samples"]
            grecs, grecs_meta = load_records(golden)
            print("self-test case %s (golden %s, %d records)" % (case, golden.name, len(grecs)))
            ok, _ = _run_case_check(compare, tmp, case + "_identical", grecs, golden, expected,
                                    samples, "PASS")
            all_ok &= ok
            ok, res = _run_case_check(compare, tmp, case + "_bridge_order",
                                       _synthetic_reorder(grecs), golden, expected,
                                       samples, "PASS")
            all_ok &= ok
            if res["full_stream_identical"]:
                print("  %-58s cross-type order was not actually changed -> SELFTEST-FAILURE"
                      % (case + "_bridge_order"))
                all_ok = False
            # corrupt one CSI payload
            bad = list(grecs)
            for i, r in enumerate(bad):
                if r[0] == 5 and r[1] > 1000:
                    bad[i] = (r[0], r[1], r[2] ^ 0x1)
                    break
            ok, _ = _run_case_check(compare, tmp, case + "_csi_corrupt", bad, golden, expected,
                                    samples, "FAIL")
            all_ok &= ok
            # flip one FCS ok bit
            bad = list(grecs)
            for i, r in enumerate(bad):
                if r[0] == 2:
                    bad[i] = (r[0], r[1], r[2] ^ 0x1)
                    break
            ok, _ = _run_case_check(compare, tmp, case + "_fcs_flag_corrupt", bad, golden,
                                    expected, samples, "FAIL")
            all_ok &= ok
            # wrong END payload
            bad = list(grecs)
            bad[-1] = (bad[-1][0], bad[-1][1], bad[-1][2] - 1)
            ok, _ = _run_case_check(compare, tmp, case + "_end_payload_wrong", bad, golden,
                                    expected, samples, "FAIL")
            all_ok &= ok
            # missing END
            ok, _ = _run_case_check(compare, tmp, case + "_missing_end", grecs[:-1], golden,
                                    expected, samples, "FAIL")
            all_ok &= ok
            # one extra duplicated record
            bad = list(grecs)
            bad.insert(len(bad) - 1, bad[1])
            ok, _ = _run_case_check(compare, tmp, case + "_duplicate_record", bad, golden,
                                    expected, samples, "FAIL")
            all_ok &= ok
            # dropped-record counter reported by the board
            ok, _ = _run_case_check(compare, tmp, case + "_drops1", grecs, golden, expected,
                                    samples, "FAIL", drops=1)
            all_ok &= ok
            ok, _ = _run_case_check(compare, tmp, case + "_zero_padding",
                                    grecs, golden, expected, samples, "PASS",
                                    allow_trailing_zero=True, padding=8)
            all_ok &= ok
    print("SELFTEST-%s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", help="board case name, e.g. m7_snr22_b000")
    ap.add_argument("--board", help="board record hex file")
    ap.add_argument("--golden", help="override golden record file")
    ap.add_argument("--reference", default=str(HERE / "reference.json"))
    ap.add_argument("--samples-written", type=int, default=None,
                    help="number of IQ samples the board harness wrote (overrides reference)")
    ap.add_argument("--expected-pkts", type=int, default=None)
    ap.add_argument("--expected-fcs-ok", type=int, default=None)
    ap.add_argument("--drops", type=int, default=None,
                    help="bridge DROPS counter read by the harness (must be 0)")
    ap.add_argument("--underflow", type=int, default=None,
                    help="bridge UNDERFLOW counter read by the harness (must be 0)")
    ap.add_argument("--allow-trailing-zero", action="store_true",
                    help="ignore trailing 0000000000000000 lines (zero padding in the record BRAM)")
    ap.add_argument("--json", default=None, help="write the result JSON here")
    ap.add_argument("--golden-only", action="store_true",
                    help="summarize the golden reference without a board file")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test(args.reference)
    try:
        reference = load_reference(args.reference)
    except Exception as exc:  # noqa: BLE001
        print("ERROR: cannot read reference %s: %r" % (args.reference, exc), file=sys.stderr)
        return 2
    case = args.case
    if not case:
        print("ERROR: --case is required (known: %s)" % ", ".join(reference["board_cases"]),
              file=sys.stderr)
        return 2
    if case not in reference["board_cases"]:
        print("ERROR: unknown case %r" % case, file=sys.stderr)
        return 2
    info = reference["board_cases"][case]
    golden = resolve_golden(reference, case, args.golden)
    expected = {"case": case,
                "PKTS": args.expected_pkts if args.expected_pkts is not None
                else info["expected_counters"]["PKTS"],
                "FCS_OK": args.expected_fcs_ok if args.expected_fcs_ok is not None
                else info["expected_counters"]["FCS_OK"]}
    samples = args.samples_written if args.samples_written is not None else info["stimulus"]["samples"]
    if args.golden_only:
        grecs, grecs_meta = load_records(golden)
        result = {"schema": "jtag_axi_record_compare_v1", "case": case, "mode": "golden-only",
                  "golden_file": describe_file(golden), "expected": expected,
                  "samples_written": samples,
                  "golden_reference": {"records": len(grecs),
                                       "counts_by_type": {TYPES.get(k, "T%d" % k): v for k, v in
                                                          Counter(t for t, _, _ in grecs).items()},
                                       "PKTS": derive_counters(grecs)["PKTS"],
                                       "FCS_OK": derive_counters(grecs)["FCS_OK"],
                                       "FCS_FLAGS": derive_counters(grecs)["FCS_FLAGS"],
                                       "END": end_record(grecs)},
                  "verdict": "INFO"}
        print(json.dumps(result, indent=1))
        if args.json:
            Path(args.json).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        return 0
    if not args.board:
        print("ERROR: --board is required (or use --golden-only / --self-test)", file=sys.stderr)
        return 2
    try:
        result = compare(args.board, golden, expected, samples, drops=args.drops,
                         underflow=args.underflow,
                         allow_trailing_zero=args.allow_trailing_zero)
    except Exception as exc:  # noqa: BLE001
        print("ERROR: %r" % (exc,), file=sys.stderr)
        return 2
    result["reference"] = {"path": str(Path(args.reference)), "sha256": sha256_file(args.reference)}
    print_summary(result)
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        print("result json: %s" % out)
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
