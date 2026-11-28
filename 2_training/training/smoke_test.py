"""CPU plumbing check with ARTIFICIAL fixtures; does not reproduce paper metrics."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from paper_experiments.data import generate_dataset, normalize_observations, save_dataset
from paper_experiments.models import load_checkpoint
from paper_experiments.receiver_training import main as train

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, help="New disposable smoke directory")
    a = p.parse_args()
    out = Path(a.out)
    if out.exists():
        p.error("output directory exists: %s (choose a new --out)" % out)
    out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(2)
    for split in ("train", "val"):
        data = generate_dataset(split=split, seed=424242, profiles=("exponential",),
                                channels_per_profile=2, snrs=(20,), scenario="ARTIFICIAL_SMOKE_ONLY")
        data["metadata"]["scope"] = "ARTIFICIAL software plumbing fixture; not TGn-B and not a paper result"
        save_dataset(data, out / (split + ".npz"))
    model, config, _ = load_checkpoint(ROOT / "checkpoints/paper_model/model.pt")
    x, _, _ = normalize_observations(data)
    with torch.inference_mode():
        y = model(torch.from_numpy(x), torch.as_tensor(data["snr_db"]))
    assert y.shape == (2, 2, 64) and torch.isfinite(y).all()
    summary = train(["--train", str(out / "train.npz"), "--val", str(out / "val.npz"),
                     "--pretrained", str(ROOT / "checkpoints/warm_start/model.pt"),
                     "--out", str(out / "one_epoch"), "--epochs", "1", "--batch-size", "2",
                     "--device", "cpu", "--threads", "2", "--seed", "11"])
    assert summary["epochs"] == 1 and np.isfinite(summary["best_validation"]["mean_linear_nmse"])
    report = {"passed": True, "forward_shape": list(y.shape), "training_epochs": 1,
              "scope": "ARTIFICIAL smoke fixture only; no scientific result or hardware claim"}
    (out / "smoke_result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
