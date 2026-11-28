"""Repository-relative locations for the mixed-weight (TGn A-F adapted) board experiment.

Every script of this folder imports this module instead of carrying machine paths.  The
repository root is the first parent directory that contains ``tools/repo_root.py`` (or
``$RGBRN_ROOT``).  Run products are written to ``<repo>/work/mixed_weights`` (git-ignored)
unless ``$RGBRN_OUT`` or a command-line option says otherwise, so the recorded evidence that is
tracked in this folder is never overwritten by a re-run.

Bitstream of the mixed-weight build (not distributed, not tracked):
    $RGBRN_BITSTREAM_MIXED            full path of the .bit  (the .ltx is looked up next to it)
    $RGBRN_BITSTREAM_DIR/zcu102_jtag_mixed.bit
    5_board/bitstreams/zcu102_jtag_mixed.bit
It is produced by ``4_fpga/rebuild_board_psfree_mixed.ps1`` (SHA-256 recorded in
``mixed_build_provenance.json``).
"""
from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _find_root() -> Path:
    env = os.environ.get("RGBRN_ROOT")
    if env:
        return Path(env).resolve()
    for parent in HERE.parents:
        if (parent / "tools" / "repo_root.py").is_file():
            return parent
    raise SystemExit("repository root not found (no tools/repo_root.py above %s); set RGBRN_ROOT" % HERE)


REPO = _find_root()
OUT_DIR = Path(os.environ.get("RGBRN_OUT") or (REPO / "work" / "mixed_weights"))

BOARD = REPO / "5_board"
HARNESS = BOARD / "harness"
CE_COVERAGE = BOARD / "ce_coverage"          # compare_ce_h.py, V3 RTL reference, V3 board records
PER_CAMPAIGN = BOARD / "per_campaign"        # V3 board PER (board_per_batches.csv, cohort case list)
GOLDEN = BOARD / "golden"

CHANNEL_FIRST = REPO / "hardware" / "openwifi-hw-cf2r2" / "channel_first"
PARAMS_MIXED = CHANNEL_FIRST / "model" / "params_mixed_af"     # the six MEM images of the mixed A-F weights
PARAMS_V3 = CHANNEL_FIRST / "model" / "params_v3"              # the six MEM images of the TGn-B (V3) weights

V3_RTL_CASES = HERE / "reference_v3" / "cases"                 # V3 RTL captures (new_lts.txt) of the three E2 cases
V3_RTL_PER_BY_CASE = HERE / "reference_v3" / "rtl_per_by_case.csv"

MEMS = ("bnn_affine.mem", "bnn_fp_layers.mem", "bnn_rprelu.mem",
        "bnn_rsign.mem", "bnn_snr.mem", "bnn_weights.mem")


def bitstream_mixed() -> Path:
    """Path of the mixed-weight bitstream (may not exist; callers check)."""
    env = os.environ.get("RGBRN_BITSTREAM_MIXED")
    if env:
        return Path(env)
    candidates = []
    if os.environ.get("RGBRN_BITSTREAM_DIR"):
        candidates.append(Path(os.environ["RGBRN_BITSTREAM_DIR"]) / "zcu102_jtag_mixed.bit")
    candidates.append(BOARD / "bitstreams" / "zcu102_jtag_mixed.bit")
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def ltx_of(bit: Path) -> Path:
    return Path(bit).with_suffix(".ltx")


def out_path(name: str) -> Path:
    """Destination of a run product; creates the directory."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUT_DIR / name


def rel(path) -> str:
    """Repository-relative POSIX path (or the plain string when outside the repository)."""
    p = Path(path)
    try:
        return p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(p)
