"""Portable CLI for unchanged approximate-receiver TGn-B dataset generation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from paper_experiments.data import assert_disjoint, load_dataset
from paper_experiments.tgnb_receiver_data import generate_tgnb_dataset


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--waveform-manifest", required=True)
    p.add_argument("--channel-bank", required=True, help="Completed audited channel-bank manifest.json")
    p.add_argument("--out", required=True)
    p.add_argument("--split", choices=("train", "val", "test", "all"), default="all")
    p.add_argument("--samples", type=int, help="Accepted sample count; single-split mode only")
    p.add_argument("--counts", nargs=3, type=int, default=(54000, 6912, 13824), metavar=("TRAIN", "VAL", "TEST"))
    p.add_argument("--seed", type=int, default=20261009)
    p.add_argument("--snrs", nargs="+", type=float, default=list(range(0, 41, 5)))
    p.add_argument("--batch-size", type=int, default=128)
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    if a.split == "all" and a.samples is not None:
        p.error("Use --counts for --split all")
    if a.split != "all" and a.samples is None:
        p.error("Single-split mode requires --samples")
    splits = dict(zip(("train", "val", "test"), a.counts)) if a.split == "all" else {a.split: a.samples}
    generated = {}
    for split, count in splits.items():
        dest = Path(a.out) / split if a.split == "all" else Path(a.out)
        result = generate_tgnb_dataset(a.waveform_manifest, a.channel_bank, dest,
            split=split, n_samples=count, seed=a.seed, snr_grid=a.snrs,
            resume=a.resume, batch_size=a.batch_size)
        generated[split] = {"status": result["status"], "path": str(dest)}
    if len(generated) == 3:
        assert_disjoint(*(load_dataset(Path(a.out) / s / "dataset.npz") for s in splits))
    print(json.dumps({"generated": generated, "scope": "Accepted approximate-front-end CE pairs; not full-PHY packet trials"}, indent=2))


if __name__ == "__main__":
    main()
