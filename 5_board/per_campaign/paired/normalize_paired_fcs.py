#!/usr/bin/env python3
"""Normalise the harness paired FCS export into the analysis comparator format.

The harness writes paired_fcs_flags.csv with columns
  point,snr_db,batch,packet_ordinal,sample_index,fcs_ok
while compare_board_per.py discovers long-format exports by the columns
  case_id,case,packet_index,fcs_pass/fcs_ok
(point names like mcs3_dense_snr9 are not part of the case-id regex either).

This script re-derives the case id from the per-batch record files that the
harness already exported (paired/<case>_fcs_records.txt, type-2 FCS records with
payload bit0 = fcs_ok) and writes
  paired/paired_fcs_flags_normalized.csv
with case_id,point,mcs,snr_db,batch,packet_index,sample_index,fcs_ok.
No board access; deterministic.
"""
import csv
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent

SOURCES = [
    HERE / "paired_fcs_flags.csv",
]


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def parse_records(path):
    rows = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        value = int(line, 16)
        if ((value >> 60) & 0xF) != 2:
            continue
        rows.append(((value >> 32) & 0xFFFFFF, value & 0x1))
    rows.sort()
    return rows


def main():
    if not SOURCES[0].is_file():
        raise SystemExit(f"missing {SOURCES[0]}")
    rows = list(csv.DictReader(SOURCES[0].open(encoding="utf-8-sig")))
    by_case = {}
    for row in rows:
        p = (row.get("point") or "").strip()
        snr = (row.get("snr_db") or "").strip()
        batch = int((row.get("batch") or "0").strip())
        m = re.search(r"([37])", p)
        if not m:
            raise SystemExit(f"cannot derive MCS from point {p!r}")
        mcs = int(m.group(1))
        case = "m%d_snr%g_b%03d" % (mcs, float(snr), batch)
        by_case.setdefault(case, []).append({
            "packet_ordinal": int((row.get("packet_ordinal") or "0").strip()),
            "sample_index": row.get("sample_index") or "",
            "fcs_ok": int((row.get("fcs_ok") or "0").strip()),
        })
    out = HERE / "paired_fcs_flags_normalized.csv"
    keys = ["case_id", "point", "mcs", "snr_db", "batch", "packet_index",
            "sample_index", "fcs_ok"]
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        for i, row in enumerate(rows):
            p = (row.get("point") or "").strip()
            snr = (row.get("snr_db") or "").strip()
            batch = int((row.get("batch") or "0").strip())
            m = re.search(r"([37])", p)
            mcs = int(m.group(1))
            case = "m%d_snr%g_b%03d" % (mcs, float(snr), batch)
            records = HERE / f"{case}_fcs_records.txt"
            board_flags = [r[1] for r in parse_records(records)] if records.is_file() else []
            ordinal = int((row.get("packet_ordinal") or "0").strip())
            fcs_ok = int((row.get("fcs_ok") or "0").strip())
            assert not board_flags or board_flags[ordinal] == fcs_ok, (case, ordinal, board_flags, fcs_ok)
            writer.writerow({
                "case_id": case,
                "point": p,
                "mcs": mcs,
                "snr_db": snr,
                "batch": batch,
                "packet_index": ordinal,
                "sample_index": row.get("sample_index") or "",
                "fcs_ok": fcs_ok,
            })
    print(json.dumps({"out": str(out), "sha256": sha(out),
                      "rows": len(rows), "cases": len(by_case)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
