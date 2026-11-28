#!/usr/bin/env python3
"""Compare PyTorch against the C++ double/float reference with INT16 interfaces.

This wraps ``paper_experiments.cpp_check``, which on the *same* explicitly
quantized inputs compares:

  * C++ double vs PyTorch FP64      -> pointwise agreement check
  * C++ float  vs PyTorch FP32/FP64 -> per-SNR aggregate NMSE delta check
  * C++ INT16  I/O round/clip       -> exact integer interface check
  * all outputs finite

The C++ kernel is ``3_simulation/cpp/ce_core_model.cpp`` driven by
``paper_experiments/cpp/runner.cpp`` and the floating parameter header
``3_simulation/cpp/receiver_checkpoint_weights.h`` (or a freshly exported
header passed with ``--weights``).

This is a *floating* software reference: the INT16 quantisation is only the
input/output interface. It is not a fixed-point network and it is not the RTL
implementation; see ``3_simulation/README.md`` for the fixed-point boundary.

Expected data: a CE dataset ``.npz`` from ``1_dataset_generation`` (the same
format as ``run_eval.py``). The check is also useful on a small smoke subset.

Outputs (inside the new ``--out`` directory): one sub-directory per run with
``report.json``, ``nmse_by_snr.csv``, ``per_sample_errors.csv``,
``all_predictions.npz``, compiled-reference diagnostics and manifests.

Compiler: a C++11-capable ``g++``. On the packaging host no system g++ was on
PATH, so the Vivado-bundled MinGW was used (replace the placeholders with the
versions of your installation, or pass ``--compiler``; the search order is
``--compiler``, ``CXX``, ``g++`` on ``PATH``, then the MinGW of the Vivado named
by ``VIVADO`` / ``CF_VIVADO`` / ``HWAXI_VIVADO`` / ``VIVADO_HOME`` or on
``PATH``):
  $env:CXX = '<Vivado>/tps/mingw/<version>/win64.o/nt/bin/g++.exe'

Example:
  python 3_simulation/run_cpp_check.py \
    --data work/data/test/dataset.npz \
    --checkpoint 2_training/checkpoints/paper_model/model.pt \
    --out work/cpp_check

Runtime: one short compile per precision plus a few seconds of inference.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # 3_simulation
PACKAGE_ROOT = HERE.parent                      # repository root
DEFAULT_CHECKPOINT = PACKAGE_ROOT / "2_training" / "checkpoints" / "paper_model" / "model.pt"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True,
                    help="CE dataset .npz (any split; small subsets are useful for a smoke check)")
    ap.add_argument("--out", type=Path, required=True,
                    help="new output directory; must not exist")
    ap.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT,
                    help="RG-BRN .pt checkpoint binding the comparison (default: 2_training/checkpoints/paper_model/model.pt)")
    ap.add_argument("--weights", type=Path, default=None,
                    help="optional pre-exported floating weight header; omitted: export the checkpoint into the run directory")
    ap.add_argument("--compiler", default=None,
                    help="g++ executable; defaults to $env:CXX, g++ on PATH, then the MinGW of Vivado ($env:VIVADO ...)")
    ap.add_argument("--scale", type=float, default=256.0,
                    help="INT16 interface scale (default: 256; inputs are rounded to even and clipped)")
    ap.add_argument("--double-normalized-tolerance", type=float, default=1e-9,
                    help="pointwise normalized tolerance for C++ double vs PyTorch FP64 (default: 1e-9)")
    ap.add_argument("--float-nmse-tolerance-db", type=float, default=0.005,
                    help="max per-SNR NMSE delta between C++ float and PyTorch (default: 0.005 dB)")
    ap.add_argument("--pointwise-threshold", type=float, default=1e-3,
                    help="diagnostic per-sample pointwise threshold for FP32 (default: 1e-3)")
    ap.add_argument("--require-float-pointwise", action="store_true",
                    help="additionally require zero FP32 pointwise outliers")
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--trace-activations", action="store_true",
                    help="also measure PyTorch FP64/FP32 sign flips on the same quantized inputs")
    args = ap.parse_args(argv)

    if not args.data.is_file():
        ap.error("dataset does not exist: " + str(args.data))
    if args.weights is not None and not args.weights.is_file():
        ap.error("--weights header does not exist: " + str(args.weights))
    if args.weights is None and not args.checkpoint.is_file():
        ap.error("checkpoint does not exist: " + str(args.checkpoint))
    if args.out.exists():
        ap.error("refusing to overwrite an existing output directory: " + str(args.out))
    if min(args.double_normalized_tolerance, args.float_nmse_tolerance_db, args.pointwise_threshold) <= 0:
        ap.error("tolerances must be positive")
    if args.threads < 1 or args.batch_size < 1:
        ap.error("--threads and --batch-size must be positive")

    from paper_experiments.cpp_check import compare_references
    from paper_experiments.data import load_dataset

    print("C++ reference check:", flush=True)
    print("  data      :", args.data.resolve(), flush=True)
    print("  checkpoint:", args.checkpoint.resolve() if args.weights is None else "(pre-exported --weights)", flush=True)
    print("  output    :", args.out.resolve(), flush=True)
    try:
        report = compare_references(load_dataset(args.data), args.out,
                                    checkpoint=args.checkpoint,
                                    scale=args.scale,
                                    compiler=args.compiler,
                                    double_normalized_tolerance=args.double_normalized_tolerance,
                                    float_nmse_tolerance_db=args.float_nmse_tolerance_db,
                                    pointwise_threshold=args.pointwise_threshold,
                                    require_float_pointwise=args.require_float_pointwise,
                                    batch_size=args.batch_size, threads=args.threads,
                                    weights=args.weights,
                                    trace_activations=args.trace_activations)
    except FileExistsError as error:
        print("output directory already exists: " + str(error), file=sys.stderr)
        return 2
    except (ValueError, RuntimeError, FileNotFoundError) as error:
        print("C++ reference check failed: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps({"passed": report["passed"], "checks": report["checks"],
                      "output_dir": report["output_dir"]}, indent=2))
    print("\nwrote:", report["output_dir"], flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
