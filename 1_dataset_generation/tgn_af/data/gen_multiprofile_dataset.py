"""Generate receiver-domain train/val/test datasets for TGn A-F banks.

Run from anywhere; paths are explicit. Output layout:
    <out>/TGn-A/train/dataset.npz ... <out>/TGn-F/test/dataset.npz
Each profile uses the same published waveform templates and SNR grid, so only
the channel delay profile differs across datasets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1]
for candidate in (SCRIPTS, HERE.parent):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import tgn_profiles  # noqa: E402
import multiprofile_receiver_data as data_mod  # noqa: E402


def sha256_file(path):
    return hashlib.file_digest(Path(path).open("rb"), "sha256").hexdigest() if False else __import__("paper_experiments.data", fromlist=["file_sha256"]).file_sha256(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--waveform-manifest", required=True)
    ap.add_argument("--bank-root", required=True, help="directory containing TGn-A ... TGn-F bank dirs")
    ap.add_argument("--out", required=True)
    ap.add_argument("--models", nargs="+", default=list(tgn_profiles.LETTERS))
    ap.add_argument("--counts", nargs=3, type=int, default=(9000, 1152, 2304), metavar=("TRAIN", "VAL", "TEST"))
    ap.add_argument("--seed", type=int, default=tgn_profiles.DATASET_SEED)
    ap.add_argument("--snrs", nargs="+", type=float, default=list(tgn_profiles.SNR_GRID))
    ap.add_argument("--batch-size", type=int, default=128)
    a = ap.parse_args()
    bank_root = Path(a.bank_root).resolve()
    waveform_manifest = Path(a.waveform_manifest).resolve()
    outputs = {}
    for raw in a.models:
        letter = raw.upper().replace("TGN-", "")
        spec = tgn_profiles.model(letter)
        bank_manifest = bank_root / spec["model"] / "manifest.json"
        if not bank_manifest.is_file():
            raise SystemExit("missing bank manifest: " + str(bank_manifest))
        for split, count in zip(("train", "val", "test"), a.counts):
            out = Path(a.out).resolve() / spec["model"] / split
            manifest = data_mod.generate_tgn_dataset(
                waveform_manifest, bank_manifest, out, letter=letter, split=split,
                n_samples=int(count), seed=int(a.seed), snr_grid=a.snrs,
                batch_size=int(a.batch_size))
            outputs[spec["model"] + "/" + split] = dict(
                dataset=manifest["dataset"], sha256=manifest["dataset_sha256"],
                samples=manifest["samples"],
                cells=len(manifest["cells"]), bank_manifest_sha256=sha256_file(bank_manifest))
            print(json.dumps(outputs[spec["model"] + "/" + split]), flush=True)
    summary = dict(schema_version=1, status="completed", bank_root=str(bank_root),
                   waveform_manifest=str(waveform_manifest),
                   waveform_manifest_sha256=sha256_file(waveform_manifest),
                   seed=int(a.seed), snr_grid=[float(s) for s in a.snrs],
                   bank_candidate_factor=tgn_profiles.CANDIDATE_FACTOR,
                   accepted_per_model=dict(zip(("train", "val", "test"), a.counts)),
                   outputs=outputs, source_hashes=data_mod.source_hashes())
    path = Path(a.out).resolve() / "generation_summary.json"
    if path.exists():
        raise SystemExit("refusing to overwrite " + str(path))
    path.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(status="completed", summary=str(path))), flush=True)


if __name__ == "__main__":
    main()
