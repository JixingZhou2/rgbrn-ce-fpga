#!/usr/bin/env python3
"""Run the channel-first CF2 RTL numeric co-simulation from one trained .pt.

This is a thin launcher for ``openwifi-hw-cf2r2/channel_first/scripts/run.py``.
Each invocation re-exports the six quantized parameter memories from the given
checkpoint into a fresh private directory, compiles the C++ DPI reference with
Vivado's xsc, elaborates the real CF2 RTL with xsim and checks, frame by frame:

  1. the RTL layer maps against an independent Python integer model,
  2. the final channel estimate and scalars against that integer model,
  3. the RTL fixed-point result against FP64 PyTorch inference on the same
     retained CE input vectors.

The output directory is always a new directory below ``rtl_cosim/verification``
(the only writable validation root that run.py accepts for this package). The
outer ``summary.json`` reports ``PASS_SIMULATION`` only if all of the checks
above passed and the exported parameter hashes match the simulated snapshot.

Requires: Vivado/XSim 2025.2 (with its bundled MinGW for xsc), PyTorch, NumPy,
and a checkpoint that matches the fixed 64-channel/7-block RG-BRN architecture.

Vivado: --vivado (install directory or vivado.bat), else $VIVADO / $CF_VIVADO /
$HWAXI_VIVADO, else vivado on PATH (tools/repo_root.py).

Examples:
  python rtl_cosim/run_rtl_sim.py --frames 12
  python rtl_cosim/run_rtl_sim.py --checkpoint ../2_training/checkpoints/paper_model/model.pt --frames 12
  $env:CF_VIVADO = '<Vivado install directory>'
  python rtl_cosim/run_rtl_sim.py --traffic isolated

Exit codes are run.py's: 0 means PASS_SIMULATION, 1 a failed check, 2 bad
arguments, 3 only appears with --implement (not offered by this wrapper).
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent            # 3_simulation/rtl_cosim
SIMULATION = HERE.parent                          # 3_simulation
PACKAGE_ROOT = SIMULATION.parent                  # repository root
CF = HERE / "openwifi-hw-cf2r2" / "channel_first"
RUN_PY = CF / "scripts" / "run.py"
DEFAULT_CHECKPOINT = PACKAGE_ROOT / "2_training" / "checkpoints" / "paper_model" / "model.pt"
# searched upwards (as in run.py): a private copy of this folder (tgn_af run_cosim.ps1, below <repo>/work) has no tools/ beside it
sys.path.append(str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import repo_root as rr  # noqa: E402


def _checkpoint_path(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if path.is_dir():
        raise argparse.ArgumentTypeError("--checkpoint must name a .pt file, not a directory")
    return path


def _output_root() -> Path:
    return HERE / "verification"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--checkpoint", type=_checkpoint_path, default=DEFAULT_CHECKPOINT,
                    help="trained RG-BRN .pt checkpoint (default: 2_training/checkpoints/paper_model/model.pt)")
    ap.add_argument("--frames", type=int, default=12,
                    help="validation frames, 12..4096 (default: 12)")
    ap.add_argument("--traffic", choices=("saturated", "isolated"), default="saturated",
                    help="constant input vs. one-frame-at-a-time pacing (default: saturated)")
    ap.add_argument("--banks", default=None,
                    help="one bank count or fifteen alternating full/binary-map counts (default: run.py's 64/4)")
    ap.add_argument("--engine-pe", default="64,64",
                    help="two physical-engine channel PE counts, each 32 or 64 (default: 64,64)")
    ap.add_argument("--out", type=Path, default=None,
                    help="fresh output directory under rtl_cosim/verification/ (default: run_<UTC timestamp>)")
    ap.add_argument("--vivado", default=None,
                    help="Vivado 2025.2 install directory or vivado.bat (default: $VIVADO / $CF_VIVADO / "
                         "$HWAXI_VIVADO, then PATH)")
    args = ap.parse_args(argv)

    if not RUN_PY.is_file():  # pragma: no cover - packaging check
        ap.error("missing channel-first entry point: " + str(RUN_PY))
    try:
        args.vivado = rr.resolve_vivado(args.vivado)
    except rr.ToolNotFound as exc:
        ap.error(str(exc))
    if not (args.vivado / "settings64.bat").is_file():
        ap.error("Vivado settings64.bat not found under --vivado: " + str(args.vivado))
    if not args.checkpoint.is_file():
        ap.error("checkpoint does not exist: " + str(args.checkpoint))
    if not 12 <= args.frames <= 4096:
        ap.error("--frames must be between 12 and 4096 (pipeline fill/drain coverage)")

    root = _output_root()
    if args.out is None:
        out = root / ("run_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    else:
        out = args.out.expanduser()
        out = (out if out.is_absolute() else (Path.cwd() / out)).resolve()
        if not out.is_relative_to(root.resolve()):
            ap.error("--out must be a new directory below " + str(root))
    if out.exists():
        ap.error("refusing to overwrite an existing output directory: " + str(out))

    command = [sys.executable, "-B", str(RUN_PY),
               "--checkpoint", str(args.checkpoint),
               "--frames", str(args.frames),
               "--traffic", args.traffic,
               "--engine-pe", args.engine_pe,
               "--out", str(out),
               "--vivado", str(args.vivado.resolve())]
    if args.banks is not None:
        command += ["--banks", args.banks]

    # paper_experiments is a sibling package of rtl_cosim; the verification
    # scripts also add it to sys.path themselves. Keep the environment clean.
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SIMULATION) + ((os.pathsep + env["PYTHONPATH"]) if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    print("RTL co-simulation:", flush=True)
    print("  entry     :", RUN_PY, flush=True)
    print("  checkpoint:", args.checkpoint, flush=True)
    print("  frames    :", args.frames, "traffic:", args.traffic, flush=True)
    print("  vivado    :", args.vivado.resolve(), flush=True)
    print("  output    :", out, flush=True)
    started = datetime.now()
    code = subprocess.run(command, cwd=str(CF), env=env).returncode
    elapsed = (datetime.now() - started).total_seconds()

    report = out / "summary.json"
    if report.is_file():
        summary = json.loads(report.read_text(encoding="utf-8"))
        print("\nCF-RUN summary:", report, flush=True)
        for key in ("status", "frames", "traffic", "simulation_status", "simulation_exit_code",
                    "checkpoint_sha256", "error"):
            if key in summary:
                print(f"  {key}: {summary[key]}", flush=True)
        for name, digest in (summary.get("parameter_sha256") or {}).items():
            print(f"  param {name}: {digest}", flush=True)
        comparison = out / "simulation" / "python_comparison.json"
        integer = out / "simulation" / "python_full_integer_comparison.json"
        body = out / "simulation" / "python_integer_comparison.json"
        try:
            full = json.loads(integer.read_text(encoding="utf-8"))
            print(f"  independent Python integer network: status={full.get('status')} "
                  f"mismatches={full.get('mismatches')} values={full.get('map_values')}", flush=True)
        except (OSError, ValueError):
            pass
        try:
            part = json.loads(body.read_text(encoding="utf-8"))
            print(f"  independent Python integer body   : status={part.get('status')} "
                  f"mismatches={part.get('mismatches')} values={part.get('compared_values')}", flush=True)
        except (OSError, ValueError):
            pass
        try:
            torch_ref = json.loads(comparison.read_text(encoding="utf-8"))
            print(f"  PyTorch FP64 gate                 : passed={torch_ref.get('passed')} "
                  f"worst_nmse_db={torch_ref.get('worst_nmse_db'):.3f} "
                  f"max_snr_diff_db={torch_ref.get('max_snr_difference_db'):.4f} "
                  f"max_g_diff={torch_ref.get('max_g_difference'):.6f}", flush=True)
        except (OSError, ValueError, TypeError):
            pass
    print(f"\nelapsed: {elapsed:.1f} s; exit code: {code}", flush=True)
    if code == 0:
        print("RTL co-simulation PASS (outer status: " +
              str(json.loads(report.read_text(encoding='utf-8')).get('status')) + ")", flush=True)
    else:
        print("RTL co-simulation FAILED; inspect the logs under " + str(out), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
