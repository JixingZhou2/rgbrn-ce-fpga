"""Turn a finished training run directory into a portable checkpoint folder.

A run directory written by 2_training/run_train.py holds ``best.pt`` with the run
configuration of the machine that produced it (data paths, output paths, optimizer
history). The portable form keeps exactly the 249 state tensors, the architecture,
the training-domain definition and the data-identity file, and drops everything
machine specific, in the format of ``2_training/checkpoints/paper_model``::

    <out>/best.pt             portable checkpoint (keys: sd, model_config, run_config, release_provenance)
    <out>/data_identity.npz   copy of the run's data-identity file (hash-checked)
    <out>/provenance.json     source checkpoint hash, selection epoch, validation NMSE, recipe

    python -B 2_training/tgn_af/make_portable_checkpoint.py \
        --run-dir work/tgn_af/runs/mixed_af --out work/tgn_af/portable/mixed_af

The tool refuses to write into an existing folder and checks that every tensor of the
portable file equals the source tensor bit for bit (``tensors_unchanged``). This is how
2_training/checkpoints/tgn_af/{b_only_control,mixed_af} were derived from the two
campaign runs (see 2_training/tgn_af/README.md).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import torch

# Fields of the recorded training configuration that are machine specific.
MACHINE_SPECIFIC = ("train", "val", "pretrained", "out")


def sha256_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_portable(run_dir, out_dir, *, arm=None, description=None, warm_start_sha256=None):
    run_dir, out_dir = Path(run_dir).resolve(), Path(out_dir).resolve()
    if out_dir.exists():
        raise SystemExit("refusing to overwrite " + str(out_dir))
    source = run_dir / "best.pt"
    source_sha = sha256_file(source)
    ck = torch.load(source, map_location="cpu", weights_only=False)
    run = ck["run_config"]
    identity = run["data_identity"]
    rel = Path(identity["path"])
    if rel.is_absolute() or ".." in rel.parts:
        raise SystemExit("data identity path must stay inside the run directory")
    identity_file = run_dir / rel
    if sha256_file(identity_file) != identity["sha256"]:
        raise SystemExit("data identity file does not match the hash recorded in best.pt")
    training_config = {k: v for k, v in run["training_config"].items() if k not in MACHINE_SPECIFIC}
    sd = {k: v.detach().cpu().clone() for k, v in ck["sd"].items()}
    portable = {
        "sd": sd,
        "model_config": ck["model_config"],
        "run_config": {
            "data_identity": {"path": "data_identity.npz", "sha256": identity["sha256"]},
            "training_domain": run["training_domain"],
            "training_config": training_config,
            "pretraining_overlap_audit": run["pretraining_overlap_audit"],
        },
        "release_provenance": {
            "source_checkpoint_sha256": source_sha,
            "selection": {"epoch": int(ck["epoch"]), "best_linear_nmse": ck["validation"]["mean_linear_nmse"]},
            "format": "portable_RG-BRN_v1",
            "purpose": "Exact tensor copy; workstation paths, optimizer, and unrelated run metadata omitted.",
        },
    }
    unchanged = (list(sd) == list(ck["sd"]) and all(torch.equal(sd[k], ck["sd"][k]) for k in sd))
    if not unchanged:
        raise SystemExit("internal error: tensor copy differs from the source")
    out_dir.mkdir(parents=True)
    torch.save(portable, out_dir / "best.pt")
    shutil.copyfile(identity_file, out_dir / "data_identity.npz")
    reloaded = torch.load(out_dir / "best.pt", map_location="cpu", weights_only=False)
    if not all(torch.equal(reloaded["sd"][k], ck["sd"][k]) for k in ck["sd"]):
        raise SystemExit("reloaded portable checkpoint differs from the source tensors")
    provenance = {
        "arm": arm,
        "description": description,
        "source_checkpoint_sha256": source_sha,
        "selection": {"epoch": int(ck["epoch"]), "epoch_numbering": ck.get("epoch_numbering"),
                      "best_linear_nmse": ck["validation"]["mean_linear_nmse"],
                      "best_linear_mean_nmse_db": ck["validation"]["linear_mean_nmse_db"],
                      "criterion": run.get("selection_metric")},
        "warm_start_validation_nmse_db": (ck.get("baseline_validation") or {}).get("linear_mean_nmse_db"),
        "warm_start_portable_sha256": warm_start_sha256,
        "format": "portable_RG-BRN_v1",
        "purpose": portable["release_provenance"]["purpose"],
        "portable_checkpoint_sha256": sha256_file(out_dir / "best.pt"),
        "data_identity_sha256": identity["sha256"],
        "tensor_count": len(sd),
        "tensors_unchanged": True,
        "model_config": ck["model_config"],
        "training_config": training_config,
        "environment_recorded_by_training_run": {"torch": run.get("torch"), "numpy": run.get("numpy"),
                                                 "cuda_runtime": run.get("cuda_runtime")},
    }
    with (out_dir / "provenance.json").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(provenance, indent=2) + "\n")
    return provenance


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True, help="finished run directory (contains best.pt, data_identity.npz)")
    ap.add_argument("--out", required=True, help="new portable checkpoint folder")
    ap.add_argument("--arm", default=None, help="label stored in provenance.json")
    ap.add_argument("--description", default=None)
    ap.add_argument("--warm-start-sha256", default=None,
                    help="portable sha256 of the warm-start checkpoint (documentation only)")
    a = ap.parse_args(argv)
    prov = make_portable(a.run_dir, a.out, arm=a.arm, description=a.description,
                         warm_start_sha256=a.warm_start_sha256)
    print(json.dumps({k: prov[k] for k in ("arm", "portable_checkpoint_sha256", "tensor_count", "tensors_unchanged")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
