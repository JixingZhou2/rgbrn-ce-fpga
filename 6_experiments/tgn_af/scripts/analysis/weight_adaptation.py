"""Compare two checkpoints of the fixed RG-BRN architecture (weights-only adaptation).

Reports, for a reference and an adapted checkpoint with identical architecture:
  * architecture / state-dict shape identity;
  * binary convolution-weight sign-flip fraction per block, per dilated branch and
    per dilation value (the mixed-dilation structure is unchanged; only the
    learned signs change);
  * relative L2 change of every tensor, grouped by role.

This is analysis only: it never retrains or rewrites a checkpoint.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import torch

DILS_FIRST = (1, 2, 3, 4, 6, 8, 11, 16)
DILS_SECOND = (2, 3, 4, 6, 8, 10, 14, 16)


def load(path):
    saved = torch.load(path, map_location="cpu", weights_only=False)
    return saved


def state(saved):
    for key in ("sd", "state_dict"):
        if key in saved and isinstance(saved[key], dict):
            return saved[key]
    raise ValueError("checkpoint has no state dict")


def roles(key):
    if ".conv1.branches." in key or ".conv2.branches." in key:
        return "conv_branch"
    if ".bn" in key:
        return "batchnorm"
    if ".act" in key:
        return "prelu_affine"
    if ".rs" in key:
        return "rsign_beta"
    return "stem_head_gate"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reference", required=True)
    ap.add_argument("--adapted", required=True)
    ap.add_argument("--reference-name", default="TGn-B reference")
    ap.add_argument("--adapted-name", default="mixed A-F")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists():
        raise SystemExit("refusing to overwrite " + str(out))
    ref_saved, ad_saved = load(a.reference), load(a.adapted)
    ref_cfg, ad_cfg = ref_saved.get("model_config"), ad_saved.get("model_config")
    ref, ad = state(ref_saved), state(ad_saved)
    if list(ref) != list(ad):
        raise ValueError("state-dict key order differs; not the same architecture")
    shapes_identical = all(tuple(ref[k].shape) == tuple(ad[k].shape) for k in ref)
    dtypes_identical = all(ref[k].dtype == ad[k].dtype for k in ref)
    if not (shapes_identical and dtypes_identical and ref_cfg == ad_cfg):
        raise ValueError("checkpoints do not share one architecture")
    out.mkdir(parents=True)
    rows = []
    branch_rows = []
    for key in ref:
        if not torch.is_floating_point(ref[key]) or ref[key].numel() == 0:
            continue
        r = ref[key].detach().double().flatten()
        d = ad[key].detach().double().flatten()
        delta = d - r
        ref_norm = float(torch.linalg.vector_norm(r))
        row = dict(key=key, role=roles(key), numel=int(r.numel()),
                   ref_l2=ref_norm, delta_l2=float(torch.linalg.vector_norm(delta)),
                   relative_l2_change=float(torch.linalg.vector_norm(delta) / max(ref_norm, 1e-30)),
                   max_abs_delta=float(delta.abs().max()))
        if row["role"] == "conv_branch":
            ref_sign = (r >= 0)
            ad_sign = (d >= 0)
            flips = int(torch.sum(ref_sign != ad_sign))
            row.update(binary_flip_fraction=flips / r.numel(), binary_flips=flips)
        else:
            row.update(binary_flip_fraction=None, binary_flips=None)
        rows.append(row)
    # Per-block, per-conv, per-dilation sign flips.
    flip_by_dilation = {}
    for key in ref:
        if ".conv1.branches." not in key and ".conv2.branches." not in key:
            continue
        parts = key.split(".")
        block = int(parts[parts.index("blocks") + 1])
        conv = parts[parts.index("blocks") + 2]
        branch = int(parts[parts.index("branches") + 1])
        dils = DILS_FIRST if conv == "conv1" else DILS_SECOND
        r = ref[key].detach().double()
        d = ad[key].detach().double()
        flips = int(torch.sum((r >= 0) != (d >= 0)))
        count = r.numel()
        branch_rows.append(dict(block=block, conv=conv, branch=branch, dilation=dils[branch],
                                numel=count, binary_flips=flips,
                                binary_flip_fraction=flips / count))
        flip_by_dilation.setdefault((conv, dils[branch]), []).append(flips / count)
    with (out / "weight_adaptation_per_tensor.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (out / "weight_adaptation_per_branch.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(branch_rows[0]))
        writer.writeheader()
        writer.writerows(branch_rows)
    report = dict(
        schema_version=1,
        reference=dict(name=a.reference_name, path=str(Path(a.reference).resolve()),
                       sha256=__import__("hashlib").sha256(Path(a.reference).read_bytes()).hexdigest()),
        adapted=dict(name=a.adapted_name, path=str(Path(a.adapted).resolve()),
                     sha256=__import__("hashlib").sha256(Path(a.adapted).read_bytes()).hexdigest()),
        architecture=dict(model_config=ref_cfg, identical_model_config=ref_cfg == ad_cfg,
                          state_dict_keys_identical=True, tensor_count=len(ref),
                          tensor_shapes_identical=shapes_identical, tensor_dtypes_identical=dtypes_identical,
                          total_parameters=int(sum(v.numel() for v in ref.values()))),
        conv_branch=dict(
            total_binary_weights=int(sum(row["numel"] for row in rows if row["role"] == "conv_branch")),
            total_flips=int(sum(row["binary_flips"] for row in rows if row["role"] == "conv_branch")),
            flip_fraction=float(sum(row["binary_flips"] for row in rows if row["role"] == "conv_branch")
                                / max(1, sum(row["numel"] for row in rows if row["role"] == "conv_branch"))),
            flip_fraction_by_dilation={("%s:d=%d" % key): float(np.mean(value))
                                       for key, value in sorted(flip_by_dilation.items())},
            flip_fraction_by_conv={conv: float(np.mean([row["binary_flip_fraction"] for row in branch_rows
                                                        if row["conv"] == conv]))
                                   for conv in ("conv1", "conv2")},
        ),
        non_binary=dict(
            mean_relative_l2_change_by_role={role: float(np.mean([row["relative_l2_change"] for row in rows
                                                                  if row["role"] == role]))
                                              for role in sorted({row["role"] for row in rows})},
            max_tensor_relative_change=max((row for row in rows if row["role"] != "conv_branch"),
                                           key=lambda row: row["relative_l2_change"]),
        ),
        interpretation=("Both checkpoints expose the same RG-BRN model_config, the same "
                        "state-dict key order and the same tensor shapes; adaptation to the "
                        "mixed TGn A-F environment is a change of learned values only."),
    )
    (out / "weight_adaptation.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.7), sharey=True)
    for ax, conv, dils in zip(axes, ("conv1", "conv2"), (DILS_FIRST, DILS_SECOND)):
        for key in sorted(flip_by_dilation):
            if key[0] != conv:
                continue
            values = flip_by_dilation[key]
            ax.bar([str(key[1])], [100 * np.mean(values)], yerr=[100 * np.std(values)],
                   capsize=2, color="#31688e" if conv == "conv1" else "#35b779")
        ax.set(xlabel="dilation", title=("%s branch sign-flip rate" % conv))
        ax.grid(alpha=.25, axis="y")
    axes[0].set_ylabel("binary weight flips (% of weights)")
    fig.suptitle("Weights-only adaptation: same mixed-dilation architecture, new signs", fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "fig_weight_adaptation.png", dpi=220)
    fig.savefig(out / "fig_weight_adaptation.pdf")
    plt.close(fig)
    print(json.dumps(dict(status="completed", out=str(out),
                          flip_fraction=report["conv_branch"]["flip_fraction"],
                          tensors=len(ref), parameters=report["architecture"]["total_parameters"]), indent=2))


if __name__ == "__main__":
    main()
