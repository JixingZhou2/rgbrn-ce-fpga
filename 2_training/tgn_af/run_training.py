"""Run the frozen RG-BRN fine-tuning recipe for the two TGn A-F campaign arms.

Two arms are launched sequentially with identical recipe, budget, seed and warm start;
only the training distribution differs:

  b_only_control : the TGn-B train/val split of 1_dataset_generation (54,000 / 6,912 pairs)
  mixed_af       : mixed TGn A-F train/val split (54,000 / 6,912 pairs)

Both arms start from 2_training/checkpoints/warm_start/model.pt and call
2_training/run_train.py with the recipe recorded in
2_training/checkpoints/paper_model/provenance.json (40 epochs, batch 128, lr 5e-5,
seed 11, CUDA, 2 threads, eq-weight 0.1, stable-weight 0.05, eq-tau 0.05, high-SNR 25 dB,
residual factor 2). The published TGn-B model is not retrained here.

Every path is relative to the repository root (tools/repo_root.py); nothing machine
specific is stored. Default locations (all under the git-ignored work/ directory):

  --tgnb-data  work/data                    (output of 1_dataset_generation step 3: train/ val/ test/)
  --mixed-data work/tgn_af/data/mixed       (output of 1_dataset_generation/tgn_af/data/build_combined_datasets.py)
  --out-root   work/tgn_af/runs             (<out-root>/b_only_control, <out-root>/mixed_af)

    python -B 2_training/tgn_af/run_training.py --dry-run        # print the plan, start nothing
    python -B 2_training/tgn_af/run_training.py                  # both arms, CUDA, ~20 min each
    python -B 2_training/tgn_af/run_training.py --arms mixed_af --epochs 1 --device cpu   # plumbing only
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root()
RUN_TRAIN = REPO / "2_training" / "run_train.py"
WARM_START = REPO / "2_training" / "checkpoints" / "warm_start" / "model.pt"

# Recorded recipe (identical to checkpoints/paper_model/provenance.json "training_config").
RECIPE = {"--epochs": "40", "--batch-size": "128", "--lr": "0.00005", "--seed": "11",
          "--device": "cuda", "--threads": "2", "--eq-weight": "0.1", "--stable-weight": "0.05",
          "--eq-tau": "0.05", "--high-snr-db": "25", "--residual-factor": "2"}

PAUSED = 75     # exit code of a paused trainer (2_training/run_train.py)

ARM_DESCRIPTIONS = {
    "b_only_control": "TGn-B train/val split of stage 1, warm start, paper recipe.",
    "mixed_af": "Mixed TGn A-F train/val split (9,000 pairs/profile), warm start, paper recipe.",
}


def arm_specs(tgnb_data, mixed_data, out_root):
    return {
        "b_only_control": dict(train=Path(tgnb_data) / "train" / "dataset.npz",
                               val=Path(tgnb_data) / "val" / "dataset.npz",
                               out=Path(out_root) / "b_only_control"),
        "mixed_af": dict(train=Path(mixed_data) / "train" / "dataset.npz",
                         val=Path(mixed_data) / "val" / "dataset.npz",
                         out=Path(out_root) / "mixed_af"),
    }


def command(spec, recipe, resume=False):
    cmd = [str(rr.python_exe()), "-B", str(RUN_TRAIN),
           "--train", str(spec["train"]), "--val", str(spec["val"]),
           "--pretrained", str(WARM_START), "--out", str(spec["out"])]
    for flag, value in recipe.items():
        cmd += [flag, value]
    if resume:
        cmd.append("--resume")
    return cmd


def completed_epochs(run_dir):
    """Epochs of a finished run (the trainer writes summary.json when it completes), else None."""
    try:
        summary = json.loads((Path(run_dir) / "summary.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return summary.get("epochs") if summary.get("status") == "completed" else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arms", nargs="+", default=["b_only_control", "mixed_af"],
                    choices=sorted(ARM_DESCRIPTIONS))
    ap.add_argument("--tgnb-data", default=str(REPO / "work" / "data"))
    ap.add_argument("--mixed-data", default=str(REPO / "work" / "tgn_af" / "data" / "mixed"))
    ap.add_argument("--out-root", default=str(REPO / "work" / "tgn_af" / "runs"))
    ap.add_argument("--epochs", default=RECIPE["--epochs"],
                    help="recorded recipe: 40 (reduce only for plumbing checks)")
    ap.add_argument("--device", default=RECIPE["--device"], help="recorded recipe: cuda")
    ap.add_argument("--resume", action="store_true",
                    help="resume an interrupted or paused arm (identical recipe); completed arms are skipped, arms without "
                         "a run directory are started")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    recipe = dict(RECIPE, **{"--epochs": str(a.epochs), "--device": str(a.device)})
    specs = arm_specs(a.tgnb_data, a.mixed_data, a.out_root)
    plan = {arm: dict(description=ARM_DESCRIPTIONS[arm],
                      **{k: str(v) for k, v in specs[arm].items()},
                      command=command(specs[arm], recipe, a.resume)) for arm in a.arms}
    if a.dry_run:
        print(json.dumps(plan, indent=2))
        return 0
    for arm in a.arms:
        spec = specs[arm]
        for key in ("train", "val"):
            if not spec[key].is_file():
                raise SystemExit("missing %s dataset for arm %s: %s (see 1_dataset_generation/README.md)"
                                 % (key, arm, spec[key]))
        if spec["out"].exists() and not a.resume:
            raise SystemExit("run directory exists; use --resume only for an interrupted run: " + str(spec["out"]))
    log = Path(a.out_root) / "training_launch.json"
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and not a.resume:
        raise SystemExit("refusing to overwrite " + str(log))
    if not log.exists():
        log.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    for arm in a.arms:
        resume = a.resume and specs[arm]["out"].exists()    # an arm that never started begins from the warm start
        done = completed_epochs(specs[arm]["out"]) if resume else None
        if done is not None:
            if str(done) != recipe["--epochs"]:
                raise SystemExit("arm %s: %s holds a completed run of %s epochs, not of %s; move it away or pass another "
                                 "--out-root" % (arm, specs[arm]["out"], done, recipe["--epochs"]))
            print("=== training arm:", arm, "-> already completed, skipped:", specs[arm]["out"], flush=True)
            continue
        print("=== training arm:", arm, "->", specs[arm]["out"], flush=True)
        result = subprocess.run(command(specs[arm], recipe, resume), cwd=str(REPO))
        if result.returncode == PAUSED:
            print("arm %s paused at an epoch boundary; delete its pause file (PAUSE_REQUESTED in the run directory, or "
                  "$PAPER_TRAINING_PAUSE_FILE) and rerun with --resume" % arm, flush=True)
            return PAUSED
        if result.returncode != 0:
            raise SystemExit("arm %s failed with exit code %d" % (arm, result.returncode))
    print(json.dumps(dict(status="completed", arms=a.arms, runs=str(a.out_root)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
