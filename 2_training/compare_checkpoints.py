"""Compare the state tensors of two RG-BRN checkpoints (raw run ``best.pt`` or portable ``model.pt``).

    python -B 2_training/compare_checkpoints.py work/rgbrn_finetuned/best.pt 2_training/checkpoints/paper_model/model.pt

Prints whether all tensors are bit-identical and, if not, the number of differing tensors and the largest
absolute difference. Exit status 0 when identical, 1 otherwise. A CUDA fine-tune on the recorded software stack
reproduces the paper model tensor for tensor (the TGn A-F control arm did, see
``checkpoints/tgn_af/b_only_control``); a CPU run or another PyTorch / CUDA version is expected to differ in the last bits.
"""
from __future__ import annotations

import argparse
import sys

import torch


def load_state(path):
    ck = torch.load(path, map_location="cpu", weights_only=False)
    return ck["sd"] if isinstance(ck, dict) and "sd" in ck else ck


def compare(a_path, b_path):
    a, b = load_state(a_path), load_state(b_path)
    if list(a) != list(b):
        print("different tensor names: only in A %s, only in B %s" % (sorted(set(a) - set(b))[:5], sorted(set(b) - set(a))[:5]))
        return 1
    differing, largest = [], 0.0
    for name in a:
        x, y = a[name], b[name]
        if x.shape != y.shape or x.dtype != y.dtype:
            differing.append(name)
            largest = float("inf")
        elif not torch.equal(x, y):
            differing.append(name)
            largest = max(largest, float((x.double() - y.double()).abs().max()))
    print("tensors: %d, bit-identical: %d, differing: %d%s" % (
        len(a), len(a) - len(differing), len(differing),
        "" if not differing else ", max |A-B| = %.6g (first: %s)" % (largest, differing[0])))
    return 0 if not differing else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a")
    ap.add_argument("b")
    args = ap.parse_args(argv)
    return compare(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
