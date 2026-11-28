"""sys.path set-up shared by the system-level IQ generators (repository-relative, no machine paths).

Importing this module (``import _paths``) makes the following importable from any working directory:

* ``tools/repo_root.py``                      (``import repo_root``)
* this directory                              (``tgnb_system_stimuli`` ...)
* ``1_dataset_generation``                    (``data_generation.generate_waveforms`` / ``generate_channel_bank``)
* ``2_training``                              (``paper_experiments.data`` / ``system_stimuli``)

``ROOT`` is the repository root (``$RGBRN_ROOT`` overrides the automatic search).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent                                     # 1_dataset_generation


def _find_root() -> Path:
    env = os.environ.get("RGBRN_ROOT", "").strip().strip('"')
    if env:
        return Path(env).resolve()
    for cand in HERE.parents:
        if (cand / "tools" / "repo_root.py").is_file():
            return cand
    raise RuntimeError("repository root not found above %s; set RGBRN_ROOT" % HERE)


ROOT = _find_root()
for _extra in reversed((HERE, STAGE, ROOT / "2_training", ROOT / "tools")):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))


def resolve_matlab(explicit=None) -> str:
    """MATLAB executable: an explicit value (install directory or matlab.exe), else $MATLAB / $MATLAB_ROOT /
    $RGBRN_MATLAB or PATH.  Call it before any output directory is created."""
    import repo_root
    return str(repo_root.resolve_matlab(explicit))
