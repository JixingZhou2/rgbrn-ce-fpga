#!/usr/bin/env python3
"""CE bit-exact check: board bridge CSI records vs the RTL receiver H stream.

Reference: the 2026-11-19 RTL campaign per-case dump new_lts.txt (shipped copy:
5_board/ce_coverage/rtl_reference/<case>/new_lts.txt)
which dot11_tb.v writes under exactly the condition that produces csi_valid:

  if ((num_ofdm_sym==1 || (pkt_ht==1 && num_ofdm_sym==5)) &&
      state==S_CPE_ESTIMATE && sample_in_strobe_dly==1 && enable && !reset)
      $fwrite(new_lts_fd, "%d %d %d", iq_count, lts_i_out, lts_q_out);

and the RTL csi signal is csi = csi_valid ? {lts_i_out, lts_q_out} : 0
(equalizer.v).  The ofdm_rx_dma_bridge logs that exact csi value as the type-5
CSI record payload (sample_index = iq_count in bits [55:32], payload =
{I16,Q16} in bits [31:0]).  This tool checks word by word:
  board CSI record k  <->  new_lts.txt row k  (iq_count and {I,Q})
and reports counts, first mismatches and sha256 of both normalised streams.

Usage: compare_ce_h.py --case m7_snr22_b000 --board <records.txt> [--json out.json]
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAMPAIGN = HERE / "rtl_reference"      # <case>/new_lts.txt of the RTL campaign (shipped copy)
CSI_TYPE = 5


def sha_text(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def load_board_csi(path):
    rows = []
    for line_no, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        value = int(line, 16)
        if ((value >> 60) & 0xF) != CSI_TYPE:
            continue
        rows.append((line_no, (value >> 32) & 0xFFFFFF, value & 0xFFFFFFFF))
    return rows


def load_new_lts(path):
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        iq_count, i, q = (int(x) for x in parts)
        if not (0 <= iq_count < (1 << 24)):
            continue
        if not (-32768 <= i <= 32767 and -32768 <= q <= 32767):
            raise SystemExit("new_lts value out of int16 range: " + repr(line))
        rows.append((iq_count, ((i & 0xFFFF) << 16) | (q & 0xFFFF)))
    return rows


def normalise(rows):
    return "\n".join("%06x %08x" % (iq, payload) for iq, payload in rows) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--board", type=Path, required=True)
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--campaign", type=Path, default=CAMPAIGN)
    args = ap.parse_args()

    ref_path = args.campaign / args.case / "new_lts.txt"
    if not ref_path.is_file():
        raise SystemExit("missing RTL reference " + str(ref_path))
    board = load_board_csi(args.board)
    ref = load_new_lts(ref_path)
    n = min(len(board), len(ref))
    payload_mismatch = 0
    iq_mismatch = 0
    first = []
    for k in range(n):
        _, b_iq, b_payload = board[k]
        r_iq, r_payload = ref[k]
        bad = (b_payload != r_payload) or (b_iq != r_iq)
        if b_iq != r_iq:
            iq_mismatch += 1
        if b_payload != r_payload:
            payload_mismatch += 1
        if bad and len(first) < 20:
            first.append({"index": k, "board_line": board[k][0], "board_iq": b_iq,
                          "ref_iq": r_iq, "board_payload": "%08x" % b_payload,
                          "ref_payload": "%08x" % r_payload})
    board_norm = normalise([(iq, p) for _, iq, p in board])
    ref_norm = normalise(ref)
    identical = (len(board) == len(ref)) and (board_norm == ref_norm)
    result = {
        "schema": "p0_2.ce_bitexact/1",
        "case": args.case,
        "board_records": str(args.board),
        "board_records_sha256": hashlib.file_digest(args.board.open("rb"), "sha256").hexdigest(),
        "rtl_reference": str(ref_path),
        "rtl_reference_sha256": hashlib.file_digest(ref_path.open("rb"), "sha256").hexdigest(),
        "board_csi_words": len(board),
        "rtl_reference_words": len(ref),
        "compared_words": n,
        "payload_mismatches": payload_mismatch,
        "sample_index_mismatches": iq_mismatch,
        "first_mismatches": first,
        "board_stream_sha256": sha_text(board_norm),
        "rtl_stream_sha256": sha_text(ref_norm),
        "full_stream_identical": identical,
        "status": "PASS" if identical else "FAIL",
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    keys = ("case", "board_csi_words", "rtl_reference_words", "compared_words",
            "payload_mismatches", "sample_index_mismatches", "full_stream_identical",
            "board_stream_sha256", "rtl_stream_sha256", "status")
    print(json.dumps({k: result[k] for k in keys}, indent=2))
    if first:
        print("first mismatches:", json.dumps(first[:5], indent=1))
    return 0 if identical else 1


if __name__ == "__main__":
    raise SystemExit(main())
