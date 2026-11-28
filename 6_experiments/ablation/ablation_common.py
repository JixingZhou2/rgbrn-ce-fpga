"""Locations and imports shared by the scripts of the ablation experiment (portable: no workstation path).

  repository root   found through tools/repo_root.py (``$RGBRN_ROOT`` overrides)
  run directory     ``$RGBRN_ABLATION_OUT``, else ``<root>/work/ablation`` (git-ignored): ``runs/<name>/``, ``logs/``, ``queue.json``
                    and the CSV deliverables.  The tracked folder ``6_experiments/ablation/recorded`` is never written by a script.
  datasets          ``$RGBRN_ABLATION_DATA``, else ``<root>/work/data``: ``{train,val,test}/dataset.npz`` of the release asset
                    ``data_tgnb_v3`` (``python -B tools/fetch_assets.py --extract --only data_tgnb_v3``)
  python packages   ``3_simulation/`` first on ``sys.path`` (``paper_experiments``: data, models, metrics, complexity) and
                    ``3_simulation/baselines`` (the frozen TGn-B evaluator whose metric code is reused unchanged).  The from-scratch
                    trainer ``2_training/paper_experiments/training.py`` is registered as ``paper_experiments.training``; its sibling
                    modules ``models.py`` and ``data.py`` are byte-identical in the two trees (SHA-256 prefixes 0475eb4b3b4b52f3 and
                    322cb3fb8756a55f, the values recorded in every ``run_config.json`` of the campaign).
  retained inputs   ``$RGBRN_FROZEN`` (else ``<root>/work/frozen``): only ``check_harness_vs_retained.py`` reads
                    ``results/receiver_tgnb_v3_20261008/evaluation`` there (not a release asset; see the README of this folder)
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
_TOOLS = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"
sys.path.insert(0, str(_TOOLS))
import repo_root as rr  # noqa: E402

REPO = rr.repo_root(HERE)
RECORDED = HERE / "recorded"
OUT = Path(os.environ.get("RGBRN_ABLATION_OUT") or (REPO / "work" / "ablation")).resolve()
RUNS = OUT / "runs"
LOGS = OUT / "logs"
DATA = Path(os.environ.get("RGBRN_ABLATION_DATA") or (REPO / "work" / "data")).resolve()
FROZEN_BASE = Path(os.environ.get("RGBRN_FROZEN") or (REPO / "work" / "frozen")).resolve()
RETAINED_EVAL = FROZEN_BASE / "results" / "receiver_tgnb_v3_20261008" / "evaluation"

SIM = REPO / "3_simulation"
TRAIN_PKG = REPO / "2_training" / "paper_experiments"
V3_CKPT = REPO / "2_training" / "checkpoints" / "paper_model" / "model.pt"          # exact tensor copy of the deployed V3 checkpoint
V2_CKPT = REPO / "2_training" / "checkpoints" / "warm_start" / "model.pt"           # exact tensor copy of the retained receiver V2
V2_PROVENANCE = REPO / "2_training" / "checkpoints" / "warm_start" / "provenance.json"
PHASE_REFERENCE_CSV = REPO / "6_experiments" / "gate_diag" / "results" / "phase_stress.csv"   # common-phase table of the deployed V3 and LS

# make the repository packages importable (paper_experiments, the frozen evaluator module)
for _p in (SIM / "baselines", SIM):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def rel(path) -> str:
    """Repository-relative POSIX path when possible, else the bare name (no absolute path in any recorded output)."""
    try:
        return Path(path).resolve().relative_to(REPO).as_posix()
    except ValueError:
        return Path(path).name


def python_exe() -> str:
    return rr.python_exe()


def queue_path() -> Path:
    """The live queue (re-read by scheduler.py every cycle) lives in the run directory; the tracked queue.json is the template."""
    live = OUT / "queue.json"
    if not live.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        live.write_bytes((HERE / "queue.json").read_bytes())
    return live


def v2_source_sha256() -> str:
    """SHA-256 of the original V2 checkpoint file that the portable warm-start copy was made from."""
    return json.loads(V2_PROVENANCE.read_text(encoding="utf-8"))["source_checkpoint_sha256"]


def load_trainer():
    """Return the module ``paper_experiments.training`` (from-scratch trainer of the nominal campaign, unchanged)."""
    import paper_experiments  # noqa: F401  (the 3_simulation package; same models.py / data.py bytes as 2_training)
    name = "paper_experiments.training"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, str(TRAIN_PKG / "training.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def check_data(split: str) -> Path:
    p = DATA / split / "dataset.npz"
    if not p.is_file():
        raise SystemExit("dataset missing: %s\nextract the release asset: python -B tools/fetch_assets.py --extract --only data_tgnb_v3 "
                         "(or set RGBRN_ABLATION_DATA)" % p)
    return p
