#!/usr/bin/env python3
"""Build the 8-point x 20-batch x 10-packet board PER case list.

Points (200 packets each), taken from the IQ cohort (release asset iq_cohort_8x200, extracted to
5_board/per_campaign/iq_cohort/ or given with --cohort-dir):
  MCS3  9, 11, 13 dB  : <cohort>/mcs3_dense/stimuli
  MCS3 10 dB          : <cohort>/mcs3_200/stimuli
  MCS7 18,20,22,25 dB : <cohort>/mcs7/stimuli

Writes a case list (default <repo>/work/cases_p0_2_per_200.json; the recorded list shipped in this
directory is the reference) with one entry per batch, including the stimulus sha256 and the
expected packet count (10 packets per batch).  Stimulus paths are written relative to the case
list as "iq_cohort/<tag>/stimuli/<stage>/stimulus.txt".

Usage: python make_cases.py [--cohort-dir DIR] [--out FILE]
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                                   # repository root
DEFAULT_COHORT = Path(os.environ.get("RGBRN_COHORT") or (HERE / "iq_cohort"))
DEFAULT_OUT = ROOT / "work" / "cases_p0_2_per_200.json"
BATCHES_PER_POINT = 20
PACKETS_PER_BATCH = 10
# Sample count per batch is NOT the same for every asset family: the MCS7
# tgnb300 assets use 1620 samples/packet (10 packets -> 16200 samples) while the
# MCS3 dense / mcs3_200 assets use 2100 samples/packet (10 packets -> 21000
# samples).  The value is derived per batch from packet_manifest.json
# (packets x stride_samples) and cross-checked against the stimulus line count.
SAMPLES_PER_BATCH = 16200  # fallback only

ASSET_ROOTS = {}      # tag -> <cohort>/<tag>/stimuli, filled from --cohort-dir in main()

POINTS = [
    # (mcs, snr_db, asset_tag, name fragment)
    (3, 9.0, "dense", "ht?mcs3_dense"),
    (3, 10.0, "mcs3_200", "ht"),
    (3, 11.0, "dense", "mcs3_dense"),
    (3, 13.0, "dense", "mcs3_dense"),
    (7, 18.0, "mcs7", "mcs7"),
    (7, 20.0, "mcs7", "mcs7"),
    (7, 22.0, "mcs7", "mcs7"),
    (7, 25.0, "mcs7", "mcs7"),
]

TAG = {
    3: {9.0: "mcs3_dense", 10.0: "mcs3_200", 11.0: "mcs3_dense", 13.0: "mcs3_dense"},
    7: {18.0: "mcs7", 20.0: "mcs7", 22.0: "mcs7", 25.0: "mcs7"},
}


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def find_batch(mcs: int, snr_db: float, batch: int) -> Path:
    tag = TAG[mcs][snr_db]
    root = ASSET_ROOTS[tag]
    if tag == "mcs3_dense":
        pattern = f"*tgn_b_mcs3_dense_snr{int(snr_db)}_b{batch:03d}"
    elif tag == "mcs3_200":
        pattern = f"*tgn_b_mcs3_snr{int(snr_db)}_b{batch:03d}"
    else:
        pattern = f"*tgn_b_mcs7_snr{int(snr_db)}_b{batch:03d}"
    hits = sorted(root.glob(pattern))
    if len(hits) != 1:
        raise SystemExit(f"asset selection for {mcs=} {snr_db=} {batch=}: {len(hits)} hits of {pattern}")
    stim = hits[0] / "stimulus.txt"
    if not stim.is_file():
        raise SystemExit(f"missing stimulus {stim}")
    return stim


def batch_samples(stim: Path) -> int:
    """packets * stride_samples from packet_manifest.json, cross-checked by line count."""
    manifest = stim.parent / "packet_manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"missing packet_manifest.json next to {stim}")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    packets = data.get("packets")
    stride = data.get("stride_samples")
    if not packets or not stride:
        raise SystemExit(f"manifest without packets/stride: {manifest}")
    expected = len(packets) * int(stride)
    counted = 0
    for line in stim.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) == 2:
            counted += 1
    if counted != expected:
        raise SystemExit(
            f"sample count mismatch for {stim}: manifest {len(packets)}x{stride}={expected}, "
            f"stimulus has {counted} two-integer lines")
    return counted


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cohort-dir", default=str(DEFAULT_COHORT))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    cohort = Path(args.cohort_dir)
    for tag in ("mcs3_dense", "mcs3_200", "mcs7"):
        ASSET_ROOTS[tag] = cohort / tag / "stimuli"
    cases = []
    per_point = {}
    for mcs, snr, tag, _ in POINTS:
        found = []
        for batch in range(BATCHES_PER_POINT):
            stim = find_batch(mcs, snr, batch)
            found.append(stim)
        per_point[f"{mcs}@{snr:g}"] = len(found)
        for batch, stim in enumerate(found):
            samples = batch_samples(stim)
            cases.append({
                "case_id": f"m{mcs}_snr{snr:g}_b{batch:03d}",
                "mcs": mcs,
                "snr_db": snr,
                "batch": batch,
                "asset_tag": TAG[mcs][snr],
                "stimulus": "iq_cohort/%s/stimuli/%s/stimulus.txt" % (TAG[mcs][snr], stim.parent.name),
                "stimulus_sha256": sha256(stim),
                "samples": samples,
                "expected_pkts": PACKETS_PER_BATCH,
                "iq_bytes": 4 * samples,
            })
    doc = {
        "schema": "p0_2.board_per_cases/1",
        "purpose": "8 SNR points x 200 board packets via PS-free JTAG-to-AXI design",
        "bitstream": "5_board/bitstreams/zcu102_jtag_full.bit",
        "bitstream_sha256": "b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1",
        "points": len(POINTS),
        "batches_per_point": BATCHES_PER_POINT,
        "packets_per_batch": PACKETS_PER_BATCH,
        "total_batches": len(cases),
        "total_packets": len(cases) * PACKETS_PER_BATCH,
        "cases": cases,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"points": {f"{m}@{s:g}": c for (m, s, _, _), c in zip(POINTS, [per_point[f"{m}@{s:g}"] for m, s, _, _ in POINTS])},
                      "total_batches": len(cases), "total_packets": len(cases) * PACKETS_PER_BATCH,
                      "out": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())