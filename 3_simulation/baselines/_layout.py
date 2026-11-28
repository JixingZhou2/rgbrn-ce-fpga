"""Where the baseline evaluators find their frozen inputs.

The as-run evaluators were written for the research workspace, whose `results/` directory holds the frozen
TGn-B receiver run, channel bank and earlier evaluation outputs (all hash-bound by the evaluators).  These files
are not release assets (the assets data_tgnb_v3 and tgnb_channel_bank hold copies with rewritten paths, and the
evaluation outputs are not released; see README.md of this folder).  The evaluators look for copies of the
research-workspace files, so that

    <frozen base>/results/receiver_tgnb_v3_20261008/data/test/dataset.npz
    <frozen base>/results/receiver_tgnb_v3_20261008/evaluation/{evaluation_manifest.json,per_sample_errors.csv,...}
    <frozen base>/results/tgnb_training_assets_20261008/channel_bank/...
    <frozen base>/results/openwifi_nominal_nmse_20261009/..., openwifi_tgnb_nmse_20261009/...

exist.  The frozen base is `$RGBRN_FROZEN` when set, otherwise `<repository>/work/frozen`.
Evaluators write their outputs below `<frozen base>/results/` (a new directory per run; existing
directories are never overwritten).
"""
from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())
FROZEN_BASE = Path(os.environ.get("RGBRN_FROZEN") or (REPO / "work" / "frozen"))
RESULTS = FROZEN_BASE / "results"


def relative_to_layout(path, root):
    """Key under which a file is bound in the evaluators' hash tables.

    Files below the frozen base are keyed `results/...` (as in the original manifests); files of the
    repository are keyed relative to `root` (3_simulation)."""
    path = Path(path).resolve()
    for base in (root.resolve(), FROZEN_BASE.resolve()):
        try:
            return str(path.relative_to(base)).replace("\\", "/")
        except ValueError:
            continue
    return path.as_posix()
