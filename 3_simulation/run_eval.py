#!/usr/bin/env python3
"""Evaluate a trained RG-BRN checkpoint on the TGn-B CE test-set dataset.

This is a thin, reproducible wrapper around ``paper_experiments.evaluate``, the
same frozen-model evaluator used for the paper's channel-estimation NMSE curves.
It loads one compatible checkpoint, adds paired least-squares (LS) as the
baseline, predicts on the supplied test dataset and writes per-SNR NMSE tables,
per-sample errors, bootstrap summaries and an optional figure.

Expected data: the ``.npz`` CE test dataset produced by ``1_dataset_generation``
(``--split test``). Its metadata must declare the same reference plane, target
definition and SNR definition as the checkpoint's training domain; otherwise the
evaluator refuses the comparison unless ``--allow-domain-shift`` is given.

Outputs (inside the new ``--out`` directory):
  summary.csv, macro_summary.csv, per_sample_errors.csv, manifest.json,
  nmse.png / nmse.pdf (unless --no-plots), optionally predictions.npz.

This evaluates NRMSE-style channel-estimation accuracy only. It does not
reproduce the paper's full-PHY PER curves (see 3_simulation/README.md).

Example:
  python 3_simulation/run_eval.py \
    --data work/data/test/dataset.npz \
    --checkpoint 2_training/checkpoints/paper_model/model.pt \
    --out work/ce_evaluation

Runtime: minutes on CPU for the 13,824-pair test split (one model, batch 128).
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
                    help="CE test dataset .npz from 1_dataset_generation (metadata split=test)")
    ap.add_argument("--out", type=Path, required=True,
                    help="new output directory; must not exist")
    ap.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT,
                    help="RG-BRN .pt checkpoint (default: 2_training/checkpoints/paper_model/model.pt)")
    ap.add_argument("--method-name", default="RG-BRN",
                    help="label for the checkpoint curve (default: RG-BRN)")
    ap.add_argument("--baselines", type=Path, default=None,
                    help="optional saved baseline state file accepted by paper_experiments.evaluate")
    ap.add_argument("--methods", nargs="+", default=None,
                    help="optional baseline method names to evaluate when --baselines is given")
    ap.add_argument("--ablation-gates", nargs="*", default=[],
                    choices=["pc", "l2", "fixed", "none", "oracle"],
                    help="optional frozen-gate diagnostics (not retrained ablations)")
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--device", default="cpu", help="torch device (default: cpu)")
    ap.add_argument("--save-predictions", action="store_true")
    ap.add_argument("--no-plots", action="store_true", help="skip the matplotlib figure")
    ap.add_argument("--allow-domain-shift", action="store_true",
                    help="evaluate even if the dataset declares a different reference plane/target/SNR definition")
    args = ap.parse_args(argv)

    if not args.data.is_file():
        ap.error("dataset does not exist: " + str(args.data))
    if not args.checkpoint.is_file():
        ap.error("checkpoint does not exist: " + str(args.checkpoint))
    if args.out.exists():
        ap.error("refusing to overwrite an existing output directory: " + str(args.out))
    if args.threads < 1 or args.batch_size < 1 or args.bootstrap < 0:
        ap.error("--threads, --batch-size and --bootstrap must be positive (bootstrap may be 0)")

    from paper_experiments.evaluate import evaluate

    print("PyTorch CE evaluation:", flush=True)
    print("  data      :", args.data.resolve(), flush=True)
    print("  checkpoint:", args.checkpoint.resolve(), flush=True)
    print("  output    :", args.out.resolve(), flush=True)
    try:
        result = evaluate(args.data, args.out,
                          baseline_path=args.baselines,
                          methods=args.methods,
                          checkpoints=[f"{args.method_name}={args.checkpoint}"],
                          ablation_gates=args.ablation_gates,
                          batch_size=args.batch_size, device=args.device,
                          threads=args.threads, bootstrap=args.bootstrap,
                          save_predictions=args.save_predictions,
                          plot=not args.no_plots,
                          allow_domain_shift=args.allow_domain_shift)
    except FileExistsError as error:
        print("output directory already exists: " + str(error), file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as error:
        print("evaluation failed: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    print("\nwrote:", args.out.resolve(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
