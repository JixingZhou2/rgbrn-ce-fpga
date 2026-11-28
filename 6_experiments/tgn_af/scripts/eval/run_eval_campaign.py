"""Evaluate campaign checkpoints on the combined TGn A-F test dataset.

This is a thin wrapper around the frozen paper evaluator
(3_simulation/paper_experiments/evaluate.py). It keeps the published evaluation
semantics (per-sample linear NMSE on the 52 active tones, LS baseline,
channel-clustered paired bootstrap) and adds campaign provenance:

  * every checkpoint must be identity-audited against its training split and
    must not overlap the new A-F test identities;
  * the checkpoint training domain must match the dataset reference plane,
    target definition and SNR definition (recorded, not relaxed);
  * each profile is an out-of-training-support TGn delay profile, which is the
    whole point of the experiment and is recorded explicitly.

Outputs are the frozen evaluator's: summary.csv (rows grouped by profile and
SNR), macro_summary.csv, per_sample_errors.csv, predictions.npz and a figure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campaign_paths as cp  # noqa: E402

CAMPAIGN = cp.CAMPAIGN
REPO = cp.REPO
for candidate in (REPO / "3_simulation",):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from paper_experiments.evaluate import evaluate  # noqa: E402
from paper_experiments.data import file_sha256, load_dataset  # noqa: E402

RECIPE_EPOCHS = 40   # the recorded recipe of both arms (2_training/tgn_af/run_training.py)
ARM_OF = {"RG-BRN-Bonly": "b_only_control", "RG-BRN-MixedAF": "mixed_af"}
DEFAULT_CHECKPOINTS = {"RG-BRN-TGnB": cp.PUBLISHED_CHECKPOINT,
                       **{name: cp.arm_checkpoint(arm) for name, arm in ARM_OF.items()}}


def _rel(path):
    """Repository-relative POSIX path when inside the repository (keeps manifests portable)."""
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def require_finished_run(name, arm):
    """An arm run below work/ stands for the arm only when it finished the recorded recipe; otherwise stop."""
    run = cp.WORK / "runs" / arm
    if not run.exists():
        return                      # no run of the user's own: the shipped checkpoint of the arm is used
    try:
        summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        summary = {}
    if summary.get("status") != "completed" or summary.get("epochs") != RECIPE_EPOCHS:
        raise SystemExit(
            "%s: the run %s did not finish %d epochs (summary.json: status %r, epochs %r). Finish it "
            "(2_training/tgn_af/run_training.py --resume), move the run directory away (the shipped checkpoint is then "
            "used), or name the checkpoints with --checkpoint NAME=PATH."
            % (name, run, RECIPE_EPOCHS, summary.get("status"), summary.get("epochs")))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default=str(cp.WORK / "data" / "mixed" / "test" / "dataset.npz"),
                    help="combined A-F test set (release asset tgn_af_data_mixed or 1_dataset_generation/tgn_af output)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--checkpoint", action="append", default=[], metavar="NAME=PATH",
                    help="checkpoint specification; repeatable (defaults: published, b-only control, mixed; an arm run in "
                         "work/tgn_af/runs/ replaces the shipped arm and must have finished its 40 epochs)")
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--no-plot", action="store_true")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists():
        raise SystemExit("refusing to overwrite existing output: " + str(out))
    data = Path(a.data).resolve()
    if not data.is_file():
        raise SystemExit("missing test dataset: " + str(data))
    if not a.checkpoint:
        for name, arm in ARM_OF.items():
            require_finished_run(name, arm)
    specs = a.checkpoint or ["%s=%s" % (name, path) for name, path in DEFAULT_CHECKPOINTS.items()
                             if Path(path).is_file()]
    if not specs:
        raise SystemExit("no checkpoints available")
    for spec in specs:
        name, _, path = spec.partition("=")
        print("checkpoint %s: %s" % (name, _rel(path) if path else "<missing>"), flush=True)
    dataset = load_dataset(data)
    if dataset["metadata"]["split"] != "test":
        raise SystemExit("evaluation requires a test split dataset")
    result = evaluate(data, out, checkpoints=specs, batch_size=a.batch_size, device=a.device,
                      threads=a.threads, bootstrap=a.bootstrap, save_predictions=True,
                      plot=not a.no_plot, allow_domain_shift=False)
    profiles = sorted(set(str(p) for p in dataset["profile"]))
    campaign = dict(
        schema_version=1, campaign="tgn_multi_profile_generalization",
        data=_rel(data), data_sha256=file_sha256(data), data_samples=int(len(dataset["h1"])),
        data_profiles=profiles,
        data_profile_counts={p: int(sum(str(x) == p for x in dataset["profile"])) for p in profiles},
        data_snr_grid=[float(x) for x in sorted(set(float(v) for v in dataset["snr_db"]))],
        checkpoints={},
        evaluation=result,
        note=("Each profile is outside the training support of the TGn-B-trained checkpoints; "
              "identity and reference-plane audits are recorded by the frozen evaluator manifest. "
              "Test data is never used for checkpoint selection."),
    )
    for spec in specs:
        name, path = spec.split("=", 1)
        campaign["checkpoints"][name] = dict(path=_rel(Path(path).resolve()),
                                             sha256=file_sha256(path))
    summary = out / "campaign_eval_manifest.json"
    summary.write_text(json.dumps(campaign, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(dict(status="completed", out=str(out), checkpoints=list(campaign["checkpoints"]),
                          profiles=profiles, manifest=str(summary)), indent=2))


if __name__ == "__main__":
    main()
