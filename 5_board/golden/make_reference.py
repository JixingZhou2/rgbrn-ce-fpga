#!/usr/bin/env python3
"""make_reference.py -- build the golden reference for the PS-free ZCU102 JTAG-to-AXI board cases.

Inputs (read-only):
  verification/rtl_per_tgnb_20261119_0157/               2026-11-19 V3 full-receiver RTL PER campaign
    rtl_per_by_case.csv                                  expected PKTS / FCS_OK per batch
    cases/<case>/model_records.txt                       RTL probe stream in the board record format
    cases/<case>/{fcs_out,byte_out,phy_len,sync_long_frame_detected,short_preamble_detected}.txt
    cases/<case>/simulate.log                            TB-FULL-DONE / CF-RX-PASS evidence
    inputs/<case>/{stimulus.txt,case_input.json,packet_manifest.json}
  results/system_tgnb300_assets_20261008/stimuli/<asset>/stimulus.txt   board-case stimulus
  verification/v3_rtl_cf2r2_20261118/simulation/model/params/*.mem     V3 fixed-point parameters
  openwifi-hw-cf2r2/{channel_first/rtl,ip/openofdm_rx}                 current DUT sources

Outputs (written here):
  golden_<case>_records.txt   exact copy of the campaign RTL record stream (board record format)
  reference.json              every expected value with its source path + sha256, provenance
                              verdicts, comparator usage, caveats
  provenance.json             raw provenance evidence (from provenance_check.gather)

Usage:  python make_reference.py --workspace ROOT [--out-dir DIR] [--force]

This is a REGENERATION tool for the research workspace: it reads the 2026-11-19 RTL campaign
(verification/rtl_per_tgnb_20261119_0157), the V3 export and the openwifi-hw-cf2r2 trees, none
of which are shipped in this repository.  Point --workspace (or $RGBRN_WS) at a checkout that
holds them.  Outputs go to --out-dir (default <repo>/work/golden_regen, git-ignored) so the
shipped, hash-bound golden files in this directory are never overwritten.  Users who only want
to check board records do not need this script: use compare_records.py.
"""
import argparse
import collections
import csv
import datetime
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provenance_check as prov          # noqa: E402
import compare_records as cmp            # noqa: E402

DEFAULT_WORKSPACE = os.environ.get("RGBRN_WS", "")
OUT = HERE.parents[1] / "work" / "golden_regen"          # set from --out-dir in main()
REL_CAMPAIGN = "verification/rtl_per_tgnb_20261119_0157"
TYPES = {1: "BYTE", 2: "FCS", 3: "HDR", 4: "PHYLEN", 5: "CSI", 6: "EQ", 7: "SYNC", 15: "END"}
TARGET_CASES = {"m7_snr22_b000": "stage01_tgn_b_mcs7_snr22_b000",
                "m7_snr20_b000": "stage01_tgn_b_mcs7_snr20_b000"}


def sha256_file(path):
    return prov.sha256_file(path)


def read_text(path):
    return prov.read_text(path)


def load_records(path):
    recs, meta = cmp.load_records(path)
    return recs, meta


def split_fields(rtype, payload):
    if rtype == 2:
        return {"rate": (payload >> 24) & 0xFF, "len": (payload >> 8) & 0xFFFF, "ok": payload & 1}
    if rtype == 3:
        return {"rate": (payload >> 24) & 0xFF, "len": (payload >> 8) & 0xFFFF,
                "flags": payload & 0x1F}
    if rtype == 4:
        return {"phy_len_valid": (payload >> 31) & 1,
                "n_ofdm_sym": (payload >> 10) & 0x7FFF,
                "n_bit_in_last_sym": payload & 0x3FF}
    if rtype == 7:
        return {"long": payload & 2, "short": payload & 1,
                "phase": payload >> 16}
    return {}


def read_csv_rows(path):
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def dump_consistency(case_dir, recs, dumps):
    """Cross-check the record stream against the per-case dot11_tb dumps."""
    def cols(name):
        p = case_dir / name
        if not p.exists():
            return None
        rows = [ln.split() for ln in read_text(p).splitlines() if ln.strip()]
        return rows

    byte_dump = cols("byte_out.txt")
    fcs_dump = cols("fcs_out.txt")
    phy_dump = cols("phy_len.txt")
    sync_l = cols("sync_long_frame_detected.txt")
    sync_s = cols("short_preamble_detected.txt")
    out = {}
    b_rec = [((v >> 32) & 0xFFFFFF, v & 0xFF) for v in []]
    b_rec = [((v >> 32) & 0xFFFFFF, v & 0xFF) for v in []]
    # (records are tuples; rebuild explicit lists)
    b_rec = [(ts, payload & 0xFF) for t, ts, payload in recs if t == 1]
    f_rec = [(ts, payload & 1) for t, ts, payload in recs if t == 2]
    p_rec = [(ts, (payload >> 31) & 1, (payload >> 10) & 0x7FFF, payload & 0x3FF)
             for t, ts, payload in recs if t == 4]
    l_rec = [ts for t, ts, payload in recs if t == 7 and (payload & 2)]
    s_rec = [ts for t, ts, payload in recs if t == 7 and (payload & 1)]
    checks = {
        "byte_out.txt": ((byte_dump is not None),
                         byte_dump is not None and [(int(r[0]), int(r[1], 16)) for r in byte_dump] == b_rec),
        "fcs_out.txt": ((fcs_dump is not None),
                        fcs_dump is not None and [(int(r[0]), int(r[1])) for r in fcs_dump] == f_rec),
        "phy_len.txt": ((phy_dump is not None),
                        phy_dump is not None and [(int(r[0]), 1, int(r[1]), int(r[2]))
                                                  for r in phy_dump] == p_rec),
        "sync_long_frame_detected.txt": ((sync_l is not None),
                                         sync_l is not None and [int(r[0]) for r in sync_l] == l_rec),
        "short_preamble_detected.txt": ((sync_s is not None),
                                        sync_s is not None and [int(r[0]) for r in sync_s] == s_rec),
    }
    for name, (present, identical) in checks.items():
        p = case_dir / name
        out[name] = {"path": str(p), "present": present,
                     "sha256": sha256_file(p) if p.exists() else None,
                     "identical_to_record_stream": bool(identical)}
    out["all_identical"] = all(v["identical_to_record_stream"] for v in out.values()
                               if isinstance(v, dict))
    return out


def packet_outcome_consistency(campaign, case, fcs_flags):
    """Check that the FCS flags are the packet success/failure sequence of the per-packet CSV."""
    path = campaign / "rtl_packet_outcomes.csv"
    rows = [r for r in read_csv_rows(path) if r.get("case") == case]
    rows.sort(key=lambda r: int(r["packet_id"].split(":")[1]))
    passes = [int(r["fcs_pass"] == "True") for r in rows]
    successes = [int(r["packet_success"] == "True") for r in rows]
    return {
        "path": str(path), "sha256": sha256_file(path),
        "packets": len(rows),
        "fcs_pass_flags": passes, "packet_success_flags": successes,
        "fcs_flags_equal_per_packet_fcs_pass": passes == list(fcs_flags),
        "packet_success_equal_fcs_pass": successes == passes,
        "packet_error_indices": [i for i, v in enumerate(passes) if not v],
    }


def build_case(workspace, case, asset, provenance_hashes):
    campaign = workspace / REL_CAMPAIGN
    case_dir = campaign / "cases" / case
    src_records = case_dir / "model_records.txt"
    recs, rec_meta = load_records(src_records)
    type_counts = collections.Counter(t for t, _, _ in recs)
    golden_name = "golden_%s_records.txt" % case
    golden_path = OUT / golden_name
    shutil.copyfile(src_records, golden_path)
    golden_sha = sha256_file(golden_path)
    if golden_sha != rec_meta["sha256"]:
        raise RuntimeError("golden copy hash mismatch for %s" % case)
    provenance_hashes[str(src_records)] = rec_meta["sha256"]
    provenance_hashes[str(golden_path)] = golden_sha

    # ---- expected counters: campaign per-case CSV (primary) + case dumps (corroboration)
    csv_path = campaign / "rtl_per_by_case.csv"
    rows = [r for r in read_csv_rows(csv_path) if r.get("case") == case]
    if len(rows) != 1:
        raise RuntimeError("expected exactly one CSV row for %s, got %d" % (case, len(rows)))
    row = rows[0]
    trans = int(row["transmitted_packets"])
    succ = int(row["packet_successes"])
    provenance_hashes[str(csv_path)] = sha256_file(csv_path)
    fcs_dump = case_dir / "fcs_out.txt"
    fcs_rows = [ln.split() for ln in read_text(fcs_dump).splitlines() if ln.strip()]
    fcs_dump_ok = sum(1 for r in fcs_rows if int(r[1]) == 1)
    fcs_flags = [payload & 1 for t, _, payload in recs if t == 2]
    end = [r for r in recs if r[0] == 15]
    end_rec = {"count": len(end), "timestamp": end[0][1], "payload": end[0][2],
               "is_last": recs[-1][0] == 15} if end else None
    outcome = packet_outcome_consistency(campaign, case, fcs_flags)
    if not (len(fcs_flags) == trans and fcs_dump_ok == succ and sum(fcs_flags) == succ):
        raise RuntimeError("counter corroboration failed for %s: records %d, dump_ok %d, csv %d/%d"
                           % (case, len(fcs_flags), fcs_dump_ok, succ, trans))
    if not outcome["fcs_flags_equal_per_packet_fcs_pass"]:
        raise RuntimeError("per-packet fcs_pass does not match the record stream for %s" % case)

    # ---- expected per-type content summaries
    def seq(rtype):
        return [(ts, payload) for t, ts, payload in recs if t == rtype]

    fcs_detail = [{"ts": ts, **split_fields(2, payload)} for ts, payload in seq(2)]
    hdr_detail = [{"ts": ts, **split_fields(3, payload)} for ts, payload in seq(3)]
    phylen_detail = [{"ts": ts, **split_fields(4, payload)} for ts, payload in seq(4)]
    sync_detail = [{"ts": ts, **split_fields(7, payload)} for ts, payload in seq(7)]
    csi_seq = seq(5)
    counts = {TYPES.get(k, "T%d" % k): v for k, v in sorted(type_counts.items())}

    # ---- stimulus
    case_input = json.loads(read_text(campaign / "inputs" / case / "case_input.json"))
    stimulus_asset = workspace / "results" / "system_tgnb300_assets_20261008" / "stimuli" / asset / "stimulus.txt"
    stim_meta = {
        "campaign_input": {"path": str(campaign / "inputs" / case / "stimulus.txt"),
                           "sha256": provenance_hashes.get(str(campaign / "inputs" / case / "stimulus.txt"))},
        "board_asset": {"path": str(stimulus_asset), "sha256": sha256_file(stimulus_asset)},
        "byte_identical": sha256_file(stimulus_asset) == sha256_file(campaign / "inputs" / case / "stimulus.txt"),
        "samples": case_input["samples"],
        "lines_in_file": len(read_text(stimulus_asset).splitlines()),
        "first_line": read_text(stimulus_asset).splitlines()[0],
        "note": "samples = lines with exactly 2 integers; the first line is 9-field metadata",
    }
    provenance_hashes[str(stimulus_asset)] = stim_meta["board_asset"]["sha256"]

    # ---- case input (TB configuration used by the campaign)
    ci_path = campaign / "inputs" / case / "case_input.json"
    provenance_hashes[str(ci_path)] = sha256_file(ci_path)

    return {
        "case": case,
        "stimulus": stim_meta,
        "campaign_case_input": {
            "path": str(ci_path), "sha256": provenance_hashes[str(ci_path)],
            "tb": case_input.get("tb"),
            "receiver_mode": case_input.get("receiver_mode"),
        },
        "expected_counters": {
            "PKTS": trans,
            "FCS_OK": succ,
            "DERIVED_PKTS_FROM_RECORDS": len(fcs_flags),
            "DERIVED_FCS_OK_FROM_RECORDS": sum(fcs_flags),
            "sources": [
                {"path": str(csv_path), "sha256": sha256_file(csv_path),
                 "derivation": "row with case == '%s': transmitted_packets -> PKTS, "
                               "packet_successes -> FCS_OK" % case,
                 "row": {k: row[k] for k in ("transmitted_packets", "packet_errors",
                                             "packet_successes", "detected_packets",
                                             "header_ok_packets", "psdu_complete_packets")}},
                {"path": str(fcs_dump), "sha256": sha256_file(fcs_dump),
                 "derivation": "count of fcs_out.txt lines -> PKTS; count with flag 1 -> FCS_OK"},
                {"path": str(src_records), "sha256": rec_meta["sha256"],
                 "derivation": "FCS records (type 2) in the record stream: count -> PKTS, "
                               "sum of payload bit0 -> FCS_OK"},
            ],
            "caveats": [
                "Expected counters are behavioural-RTL XSim results of the 2026-11-19 campaign, "
                "not a board measurement.",
                "PER is defined over all transmitted packet slots; all 10 slots were detected in "
                "this case, so PKTS = 10 and FCS_OK = packet_successes.",
            ],
        },
        "expected_fcs": fcs_detail,
        "expected_fcs_flags": fcs_flags,
        "expected_fcs_ok_packet_indices": [i for i, v in enumerate(fcs_flags) if not v],
        "expected_hdr": hdr_detail,
        "expected_phylen": phylen_detail,
        "expected_sync": sync_detail,
        "expected_end": end_rec,
        "expected_record_counts_by_type": counts,
        "expected_csi_first5": [{"ts": ts, "payload": "0x%08x" % payload}
                                for ts, payload in csi_seq[:5]],
        "golden_records": {
            "file": golden_name, "path": str(golden_path), "sha256": golden_sha,
            "n_records": len(recs),
            "counts_by_type": counts,
            "source": {"path": str(src_records), "sha256": rec_meta["sha256"],
                       "derivation": "verbatim copy of the campaign RTL record probe "
                                     "(dot11_tb MODEL_RECORD_PROBE_V1, REC_MASK 0xBE); it is the "
                                     "same 64-bit encoding the ofdm_rx_dma_bridge emits"},
            "record_stream_consistency": dump_consistency(case_dir, recs, None),
            "per_packet_outcome_consistency": outcome,
            "full_stream_order_note": "the stream is in dot11_tb fixed priority order per clock; "
                                      "the board bridge merges seven per-type FIFOs round-robin, so "
                                      "only per-type sequences are compared",
        },
    }


def main(argv=None):
    global OUT
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                    help="research workspace root (default: $RGBRN_WS); not shipped")
    ap.add_argument("--out-dir", default=str(OUT), help="where to write the regenerated files")
    ap.add_argument("--force", action="store_true", help="overwrite reference.json/provenance.json")
    args = ap.parse_args(argv)
    if not args.workspace:
        print("ERROR: the research workspace is required (--workspace ROOT or $RGBRN_WS); "
              "it is not part of this repository", file=sys.stderr)
        return 2
    workspace = Path(args.workspace).resolve()
    OUT = Path(args.out_dir).resolve()
    OUT.mkdir(parents=True, exist_ok=True)

    ev = prov.gather(workspace, [])
    (OUT / "provenance.json").write_text(json.dumps(ev, indent=1) + "\n", encoding="utf-8")
    hashes = dict(ev["hashes"])
    if ev["overall_verdict"] != "PROVEN":
        print("ERROR: provenance is not PROVEN; refusing to write a golden reference", file=sys.stderr)
        return 1

    cases = {}
    for case, asset in TARGET_CASES.items():
        cases[case] = build_case(workspace, case, asset, hashes)

    reference = {
        "schema": "jtag_axi_golden_reference_v1",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "generator": "verification/jtag_axi_20261121/golden/make_reference.py",
        "task": "task-2: RTL golden reference and record comparator for the PS-free JTAG-to-AXI "
                "ZCU102 board cases",
        "status": "FULL_STREAM_AVAILABLE",
        "golden_stream_status": ("both target cases have a complete 64-bit event-record stream "
                                 "derived from the 2026-11-19 RTL campaign"),
        "board_cases": cases,
        "record_format": {
            "text": "one 16-hex-digit value per line; value = {type[3:0], 4'h0, sample_index[23:0], "
                    "payload[31:0]}",
            "types": {str(k): v for k, v in TYPES.items()},
            "bridge_rtl": {
                "path": str(workspace / "openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/"
                                       "ofdm_rx_dma_bridge.v"),
                "sha256": sha256_file(workspace / "openwifi-hw-cf2r2/ip/openofdm_rx/"
                                                 "board_zcu102/ofdm_rx_dma_bridge.v"),
                "encoding_reference": "header comment lines 10-26 and the event-record section",
            },
            "bridge_config": {"REC_MASK": "0xBE (types 1,2,3,4,5,7; EQ off; END always written)",
                              "DRAIN": 20000, "TAIL_ZEROS": 0, "STROBE_DIV": 5},
        },
        "board_design_reference": {
            "dut": "current channel-first receiver (openwifi-hw-cf2r2/ip/openofdm_rx/verilog) + "
                   "channel-first CE core (openwifi-hw-cf2r2/channel_first/rtl) with V3 TGn-B "
                   "fixed-point parameters (verification/v3_rtl_cf2r2_20261118/simulation/model/params)",
            "v3_parameter_sha256": {
                mem: sha256_file(workspace / REL_V3SIM_PARAMS / mem) for mem in prov.MEM_NAMES},
            "v3_parameter_note": "the board build must inject exactly these images; the in-tree IP "
                                 "directory openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params "
                                 "currently holds V6 weights and would NOT match this reference",
            "clock_profile": ev["checks"]["prior_board_clock_profile"],
        },
        "provenance": {
            "evidence_file": "5_board/golden/provenance.json",
            "overall_verdict": ev["overall_verdict"],
            "verdicts": ev["verdicts"],
            "campaign_cf_rtl": {k: ev["checks"]["cf_core_rtl_vs_current"][k]
                                for k in ("count", "functional_differences", "left_only",
                                          "right_only")},
            "campaign_cf_rtl_vs_v3": {k: ev["checks"]["cf_core_rtl_vs_v3"][k]
                                      for k in ("count", "functional_differences")},
            "campaign_receiver_rtl": {k: ev["checks"]["receiver_rtl_vs_current"][k]
                                      for k in ("count", "functional_differences", "different")},
            "board_harness": ev["checks"]["board_harness"],
            "parameters": {"verdict": ev["checks"]["parameters_numeric"]["verdict"],
                           "comparisons": [{"left": c["left"], "right": c["right"],
                                            "numeric_identical_all_mems":
                                                c["numeric_identical_all_mems"]}
                                           for c in ev["checks"]["parameters_numeric"]["comparisons"]]},
            "stimuli": ev["checks"]["stimuli"],
            "hashes": hashes,
        },
        "comparator": {
            "script": "5_board/golden/compare_records.py",
            "usage": [
                "python compare_records.py --case m7_snr22_b000 --board board_records.txt "
                "--json compare_m7_snr22_b000.json",
                "python compare_records.py --case m7_snr20_b000 --board board_records.txt "
                "--drops 0 --underflow 0",
                "python compare_records.py --self-test",
            ],
            "pass_rule": "identical per-type sequences (timestamp+payload, in order), identical "
                         "counts by type, one END record last with payload == samples written, "
                         "PKTS/FCS_OK == expected counters (and DROPS/UNDERFLOW == 0 when given)",
            "not_compared": "cross-type record order (bridge round-robin merge)",
        },
        "caveats": [
            "The golden stream is a behavioural-RTL XSim result of the exact V3 DUT sources and "
            "fixed-point parameters, for the byte-identical stimulus; it is not a board measurement.",
            "Cross-type record order is bridge/implementation dependent and is not part of the "
            "pass/fail rule; per-type content and the END record are.",
            "The campaign ran dot11_tb (no bridge/DMA).  The bridge is a passive event capture path; "
            "the earlier V6-era board validation reported records identical to the dot11_tb dumps "
            "(openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/README.md), and DROPS=0/UNDERFLOW=0 "
            "must be checked on the board run (--drops/--underflow).",
            "The campaign presented 300 flush zero samples after the 16200 input samples; the last "
            "record of both cases is at sample 15961, so the flush does not change the record stream. "
            "The bridge DRAIN phase presents no samples and only delays the END record.",
            "Silicon timing/CDC behaviour and the actual bitstream contents are not covered by these "
            "file-level checks; verify the build's injected parameter words with provenance_check.py "
            "--candidate-params-dir <build cf_config/params>.",
        ],
        "not_proven": [
            "that the programmed bitstream contains V3 parameters and the current RTL "
            "(build-side check required; the in-tree IP params dir is V6)",
            "that the board's MMCM phases match the simulated 100/200 MHz phase-0 configuration "
            "(design baseline evidence is the previous board clock profile, not the new build)",
            "any behaviour on real hardware outside the recorded event streams",
        ],
        "hashes": hashes,
    }
    ref_path = OUT / "reference.json"
    ref_path.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")

    # comparator self-test against the freshly written reference, then record it
    print("running comparator self-test ...")
    rc = cmp.self_test(str(ref_path))
    reference["comparator"]["self_test"] = {
        "verdict": "PASS" if rc == 0 else "FAIL",
        "command": "python compare_records.py --self-test",
    }
    ref_path.write_text(json.dumps(reference, indent=1) + "\n", encoding="utf-8")

    print("REFERENCE-%s" % ("WRITTEN" if rc == 0 else "WRITTEN-BUT-SELFTEST-FAILED"))
    for case in TARGET_CASES:
        info = cases[case]
        print("  %-14s PKTS %d FCS_OK %d records %d (%s) end %s stimulus %s" % (
            case, info["expected_counters"]["PKTS"], info["expected_counters"]["FCS_OK"],
            info["golden_records"]["n_records"],
            ", ".join("%s %d" % kv for kv in info["expected_record_counts_by_type"].items()),
            json.dumps(info["expected_end"]),
            info["stimulus"]["board_asset"]["sha256"][:16]))
    print("  reference: %s" % ref_path)
    return 0 if rc == 0 else 1


REL_V3SIM_PARAMS = "verification/v3_rtl_cf2r2_20261118/simulation/model/params"

if __name__ == "__main__":
    sys.exit(main())
