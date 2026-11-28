#!/usr/bin/env python3
"""Extract the compact per-packet outcome table that the cluster bootstrap reads.

Source: the `per_packet.csv` files of the three C++-model PER campaigns on TGn-B (release asset `cpp_per_results`,
extracted to `work/cpp_per_results/`; the research workspace keeps the same relative paths below its `results/`):

    iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/per_packet.csv      MCS3, 11 points x 3 methods x 200 packets
    iscas2027_system_tgnb_mcs3_dense200_20261010/reports/combined200/per_packet.csv   MCS3 base grid + 7/9/11/13 dB
    iscas2027_system_tgnb300_20261008/reports/cumulative200/per_packet.csv            MCS7, 11 points x 3 methods x 200 packets

Output: `mcs,snr_db,method,waveform_id,packet_error` for the methods `binary_cpp` (RG-BRN), `original_openwifi`
and `ls` at the SNR points listed in POINTS (the union of the points the manuscript and the bootstrap use), sorted by
(mcs, snr, method, waveform_id).  A key that occurs in more than one source file must carry the same value (otherwise the
script stops).  The output file must not exist (recorded results are never overwritten).

    python -B 6_experiments/per_bootstrap/extract_per_packet.py --out work/per_bootstrap/per_packet_cpp.csv
    python -B 6_experiments/per_bootstrap/extract_per_packet.py --campaign-root <dir with the three campaign folders> --out ...

Only the standard library is needed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root()
SOURCES = [
    "iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/per_packet.csv",
    "iscas2027_system_tgnb_mcs3_dense200_20261010/reports/combined200/per_packet.csv",
    "iscas2027_system_tgnb300_20261008/reports/cumulative200/per_packet.csv",
]
METHODS = ("binary_cpp", "original_openwifi", "ls")
# (mcs, snr_db): waterfall points (openwifi PER in (0.1, 0.9)), the points shared by the three campaigns that the bootstrap
# pools in its second line, and the eight points that the board also ran (MCS3 9/10/11/13 dB, MCS7 18/20/22/25 dB)
POINTS = sorted({(3, 9.0), (3, 10.0), (3, 11.0), (3, 13.0), (3, 15.0),
                 (7, 18.0), (7, 20.0), (7, 22.0), (7, 25.0), (7, 30.0), (7, 35.0), (7, 40.0)})


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--campaign-root", type=Path, default=ROOT / "work" / "cpp_per_results",
                    help="directory that holds the three campaign folders (default work/cpp_per_results, asset cpp_per_results)")
    ap.add_argument("--out", type=Path, default=ROOT / "work" / "per_bootstrap" / "per_packet_cpp.csv")
    a = ap.parse_args(argv)
    if a.out.exists():
        raise SystemExit("refusing to overwrite " + str(a.out))
    want = set(POINTS)
    table = {}
    used = []
    for rel in SOURCES:
        src = a.campaign_root / rel
        if not src.is_file():
            raise SystemExit("missing %s (extract the release asset: python -B tools/fetch_assets.py --extract --only cpp_per_results)" % src)
        used.append((rel, sha256_file(src)))
        with open(src, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                key = (int(r["mcs"]), float(r["snr_db"]))
                if key not in want or r["method"] not in METHODS:
                    continue
                k = (int(r["mcs"]), r["snr_db"], r["method"], r["waveform_id"])
                v = r["packet_error"]
                if k in table and table[k] != v:
                    raise SystemExit("conflicting duplicate %r: %s vs %s" % (k, table[k], v))
                table[k] = v
    rows = sorted(table.items(), key=lambda kv: (kv[0][0], float(kv[0][1]), METHODS.index(kv[0][2]), kv[0][3]))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["mcs", "snr_db", "method", "waveform_id", "packet_error"])
        for (mcs, snr, method, wid), err in rows:
            w.writerow([mcs, snr, method, wid, err])
    per = {}
    for (mcs, snr, method, _w) in table:
        per[(mcs, float(snr), method)] = per.get((mcs, float(snr), method), 0) + 1
    print("wrote %s: %d rows, %d (mcs, snr, method) cells with %s packets each" % (
        a.out, len(rows), len(per), sorted(set(per.values()))))
    for rel, digest in used:
        print("source %s sha256 %s" % (rel, digest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
