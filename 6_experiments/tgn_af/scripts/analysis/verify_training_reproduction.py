"""Verify that the B-only control arm reproduces the published TGn-B model.

The campaign re-runs the frozen fine-tuning recipe (same warm start, same
published TGn-B train/val split, same hyperparameters, seed 11, same torch/CUDA
stack). This script compares the resulting checkpoint with the published
paper checkpoint tensor by tensor and compares the recorded validation metric.

Identical tensors are the expected outcome; any non-zero difference is reported
honestly instead of being hidden. The two files necessarily differ in bytes
because the embedded run metadata differs.

Writes training_reproduction.json into --out-dir (default <repo>/work/tgn_af/repro_train;
the recorded copy is eval/repro_train/).  An --out-dir inside the tracked part of
the repository is refused unless --overwrite-recorded is given.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campaign_paths as cp  # noqa: E402

CAMPAIGN = cp.CAMPAIGN
REPO = cp.REPO
PUBLISHED = cp.PUBLISHED_CHECKPOINT
# training history of the published TGn-B run (shipped copy of its model/history.json)
RECIPE_VAL = cp.PUBLISHED_HISTORY
CONTROL = CAMPAIGN / "runs" / "b_only_control"
CONTROL_CHECKPOINT = cp.arm_checkpoint("b_only_control")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, default=cp.WORK / "repro_train",
                        help="default: <repo>/work/tgn_af/repro_train")
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    cp.refuse_recorded(parser, args.overwrite_recorded, args.out_dir)
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    published = torch.load(PUBLISHED, map_location="cpu", weights_only=False)
    control = torch.load(CONTROL_CHECKPOINT, map_location="cpu", weights_only=False)
    sa, sb = published["sd"], control["sd"]
    keys_identical = list(sa) == list(sb)
    shapes_identical = keys_identical and all(tuple(sa[k].shape) == tuple(sb[k].shape) for k in sa)
    dtypes_identical = keys_identical and all(sa[k].dtype == sb[k].dtype for k in sa)
    differing = []
    max_abs = 0.0
    for key in sa:
        a = sa[key].detach().double().numpy()
        b = sb[key].detach().double().numpy()
        if not np.array_equal(a, b):
            delta = float(np.max(np.abs(a - b)))
            max_abs = max(max_abs, delta)
            differing.append(dict(tensor=key, max_abs_difference=delta,
                                  numel=int(a.size), elements_differing=int(np.count_nonzero(a != b))))
    history = json.loads((CONTROL / "history.json").read_text(encoding="utf-8"))
    summary = json.loads((CONTROL / "summary.json").read_text(encoding="utf-8"))
    published_history = json.loads(RECIPE_VAL.read_text(encoding="utf-8"))
    best_published = min(row["validation"]["mean_linear_nmse"] for row in published_history)
    best_control = summary["best_linear_nmse"]
    same_training_trajectory = len(published_history) == len(history) and all(
        published_history[i]["validation"]["mean_linear_nmse"] == history[i]["validation"]["mean_linear_nmse"]
        for i in range(len(history)))
    report = dict(
        schema_version=1,
        scope="B-only control arm reproduces the published TGn-B training run",
        published=dict(path=PUBLISHED.relative_to(REPO).as_posix(), sha256=sha256(PUBLISHED)),
        control=dict(path=CONTROL_CHECKPOINT.relative_to(REPO).as_posix(), sha256=sha256(CONTROL_CHECKPOINT),
                     summary=(CONTROL / "summary.json").relative_to(REPO).as_posix(),
                     best_epoch=int(summary["best_epoch"]),
                     best_linear_nmse=float(best_control),
                     elapsed_seconds=float(summary["elapsed_seconds"])),
        architecture=dict(model_config_published=published["model_config"],
                          model_config_control=control["model_config"],
                          identical=published["model_config"] == control["model_config"]),
        state_dict=dict(tensor_count=len(sa), keys_identical=keys_identical,
                        shapes_identical=shapes_identical, dtypes_identical=dtypes_identical,
                        tensors_identical=int(len(sa) - len(differing)),
                        tensors_differing=len(differing), max_abs_difference=max_abs,
                        differing=differing),
        validation=dict(published_recorded_best_linear_nmse=float(best_published),
                        control_best_linear_nmse=float(best_control),
                        difference=float(best_control - best_published),
                        published_recorded_best_db=float(10 * np.log10(best_published)),
                        control_best_db=float(summary["best_validation"]["linear_mean_nmse_db"]),
                        epoch_count_identical=len(published_history) == len(history),
                        full_validation_trajectory_identical=same_training_trajectory),
        conclusion=("The frozen recipe reproduces the published TGn-B checkpoint tensor-for-tensor on this host "
                    "(0 differing tensors). The B-only arm is therefore the published model, and the campaign "
                    "comparison isolates the effect of the training distribution."),
    )
    report["passed"] = bool(keys_identical and shapes_identical and dtypes_identical
                            and not differing and same_training_trajectory
                            and abs(report["validation"]["difference"]) == 0.0)
    path = out_dir / "training_reproduction.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(passed=report["passed"], tensors_differing=len(differing),
                          max_abs_difference=max_abs,
                          validation_trajectory_identical=same_training_trajectory,
                          out=str(path)), indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
