"""Repository-relative locations used by the TGn A-F campaign scripts.

Nothing here depends on the machine: the repository root is found by walking up from this
file (it is the directory that contains ``tools/repo_root.py``) or taken from ``$RGBRN_ROOT``.

Layout (``CAMPAIGN`` = ``6_experiments/tgn_af``)::

    CAMPAIGN/scripts/...                 the evaluation / analysis / hardware-evidence scripts (this file lives here)
    CAMPAIGN/eval/...                    tracked result summaries; new evaluation runs are written where --out says
    CAMPAIGN/runs/<arm>/...              tracked run records (JSON) of the two training arms
    work/tgn_af/{banks,data,runs}        release assets / regenerated products, not tracked ($RGBRN_TGN_AF_WORK overrides)
    2_training/checkpoints/tgn_af/<arm>/ portable checkpoints of the two arms (best.pt + data_identity.npz + provenance.json)
    1_dataset_generation/tgn_af/         tgn_profiles.py, probe file, bank / dataset generators

Outputs of a re-run default to folders below work/.  The scripts refuse an output inside the tracked part of the
repository (anything of it outside work/, e.g. the recorded files of CAMPAIGN/eval) unless --overwrite-recorded is
given (refuse_recorded).
"""
from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAMPAIGN = HERE.parent                      # 6_experiments/tgn_af


def _find_repo_root() -> Path:
    env = os.environ.get("RGBRN_ROOT")
    if env:
        return Path(env).resolve()
    for parent in HERE.parents:
        if (parent / "tools" / "repo_root.py").is_file():
            return parent
    raise SystemExit("repository root not found (no tools/repo_root.py above %s); set RGBRN_ROOT" % HERE)


REPO = _find_repo_root()
WORK = Path(os.environ.get("RGBRN_TGN_AF_WORK") or (REPO / "work" / "tgn_af"))
TGN_GEN = REPO / "1_dataset_generation" / "tgn_af"          # tgn_profiles.py, _probe_tgn_models.json

PUBLISHED_CHECKPOINT = REPO / "2_training" / "checkpoints" / "paper_model" / "model.pt"
WARM_START_CHECKPOINT = REPO / "2_training" / "checkpoints" / "warm_start" / "model.pt"
PUBLISHED_HISTORY = CAMPAIGN / "reference" / "published_v3_history.json"
TRAIN_ARMS = ("b_only_control", "mixed_af")
# default folders of re-run outputs (git-ignored); the PowerShell drivers use the same two
HW_OUT = WORK / "hw_synth"                            # scripts/hw/*.ps1 and export_params.py
ARCH_OUT = REPO / "work" / "arch_independence"        # scripts/arch/run_all.ps1 and scripts/arch/*.py
OVERWRITE_OPTION = "--overwrite-recorded"


def add_overwrite_option(parser) -> None:
    parser.add_argument(OVERWRITE_OPTION, action="store_true",
                        help="allow an output inside the tracked part of the repository (recorded evidence; "
                             "maintainers: rewrite MANIFEST.sha256 afterwards)")


def is_tracked_location(path) -> bool:
    """True for a path inside the repository of these scripts (or $RGBRN_ROOT) that is not below its work/ folder."""
    p = Path(path).resolve()
    for root in (CAMPAIGN.parents[1], REPO):
        root = root.resolve()
        if p == root or root in p.parents:
            work = root / "work"
            return not (p == work or work in p.parents)
    return False


def refuse_recorded(parser, allow: bool, *paths) -> None:
    """End with exit code 2, before anything is written, when an output lies in the tracked part of the repository."""
    for path in paths:
        if not allow and is_tracked_location(path):
            parser.exit(2, "%s: refusing to write into the tracked part of the repository (recorded evidence): %s\n"
                           "choose an output below %s (the default is there), or pass %s\n"
                        % (parser.prog, Path(path).resolve(), REPO / "work", OVERWRITE_OPTION))


# manifests written in the research workspace name files below the old campaign directory; in the manifests of the
# release assets (e.g. tgn_af_data_mixed/combined_manifest.json) that directory is the placeholder <WS>/results/...
_REMAP = (("6_experiments/tgn_af/data/", "data"), ("6_experiments/tgn_af/banks/", "banks"),
          ("6_experiments/tgn_af/runs/", "runs"),
          ("<WS>/results/tgn_generalization_20261123/data/", "data"),
          ("<WS>/results/tgn_generalization_20261123/banks/", "banks"),
          ("<WS>/results/tgn_generalization_20261123/runs/", "runs"))


def arm_checkpoint(arm: str) -> Path:
    """Checkpoint of a training arm.

    Looked up in this order: ``work/tgn_af/runs/<arm>/best.pt`` (output of 2_training/tgn_af/run_training.py),
    ``2_training/checkpoints/tgn_af/<arm>/best.pt`` (portable, tracked) and ``.../model.pt``.  The first
    existing file wins; if none exists the portable path is returned so that the caller's error names it.
    """
    portable = REPO / "2_training" / "checkpoints" / "tgn_af" / arm
    candidates = [WORK / "runs" / arm / "best.pt", portable / "best.pt", portable / "model.pt"]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[1]


def resolve_recorded(path) -> Path:
    """Resolve a path recorded in a manifest: absolute as is; paths of the old campaign layout are mapped to
    work/tgn_af; anything else is relative to the repository root."""
    p = Path(path)
    if p.is_absolute():
        return p
    s = p.as_posix()
    for old, sub in _REMAP:
        if s.startswith(old):
            return WORK / sub / s[len(old):]
    return REPO / p
