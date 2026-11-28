#!/usr/bin/env python3
"""Reliability proxy q_PC, gate g and frozen-weight gate replacements of the V3 checkpoint on the TGn-B test set.

Read-only diagnostic: it evaluates the shipped checkpoint on the independent 13,824-pair test split and writes one JSON file.
The paper's gate numbers (``gate.*`` in ``7_paper_results/paper_numbers.json``) come from the file this script writes
(``7_paper_results/data/gate_diag_tgnb_v3.json`` is a copy of its result).

The frozen-weight replacements (g = 0, 0.5, 1, true packet-SNR gate) are diagnostics of the trained network, not retrained
ablations; the SNR labels are used only in the true-SNR row.

Usage (repository root; the test set is part of the release asset ``data_tgnb_v3``):
    python -B 3_simulation/baselines/gate_diag_tgnb_v3.py --data work/data/test/dataset.npz --out work/gate_diag
Optional: --checkpoint (default 2_training/checkpoints/paper_model/model.pt), --threads (default 2).
The output directory must not exist yet.  Runtime on a CPU with 2 threads: a few minutes (six passes over the test split).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent            # 3_simulation/baselines
SIM = HERE.parent                                 # 3_simulation (holds the paper_experiments package used by the evaluators)
ROOT = SIM.parent
DEFAULT_CHECKPOINT = ROOT / "2_training" / "checkpoints" / "paper_model" / "model.pt"
if str(SIM) not in sys.path:
    sys.path.insert(0, str(SIM))
sys.dont_write_bytecode = True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, required=True, help="TGn-B test dataset.npz (13,824 pairs)")
    ap.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    ap.add_argument("--out", type=Path, required=True, help="new output directory")
    ap.add_argument("--threads", type=int, default=2)
    args = ap.parse_args(argv)
    if args.out.exists():
        print("ERROR: --out exists already: %s" % args.out)
        return 2

    import numpy as np
    import torch
    import torch.nn.functional as F
    from paper_experiments.data import load_dataset, normalize_observations
    from paper_experiments.gate_diagnostics import measure_model
    from paper_experiments.models import load_checkpoint, reliability_db

    torch.set_num_threads(args.threads)
    ds = load_dataset(str(args.data))
    model, _cfg, _ck = load_checkpoint(str(args.checkpoint))
    x, _y, rms = normalize_observations(ds)
    snr = np.asarray(ds["snr_db"], float)
    levels = np.unique(snr)
    with torch.inference_mode():
        q = np.concatenate([reliability_db(torch.as_tensor(x[i:i + 512]), "pc").numpy()
                            for i in range(0, len(x), 512)]).astype(float)
    meas = measure_model(model, ds, batch_size=256)
    mu = float(model.mu.item())
    width = float(F.softplus(model.s_raw).item() + 0.1)
    db = lambda v: 10 * np.log10(v)

    rows = []
    for lv in levels:
        k = snr == lv
        g = meas["gate"][k]
        rows.append(dict(
            snr_db=float(lv), n=int(k.sum()),
            q_pc_mean_db=float(q[k].mean()), q_pc_std_db=float(q[k].std()), q_minus_snr_bias_db=float((q[k] - lv).mean()),
            q_pc_p05=float(np.quantile(q[k], .05)), q_pc_p95=float(np.quantile(q[k], .95)),
            g_mean=float(g.mean()), g_p05=float(np.quantile(g, .05)), g_p50=float(np.quantile(g, .5)), g_p95=float(np.quantile(g, .95)),
            applied_correction_to_reference_power_mean=float(meas["applied_residual_to_reference_ratio"][k].mean()),
            nmse_db=float(db(meas["nmse"][k].mean())), ls_nmse_db=float(db(meas["ls_nmse"][k].mean())),
            gain_vs_ls_db=float(db(meas["ls_nmse"][k].mean()) - db(meas["nmse"][k].mean()))))
    macro = float(db(np.mean([meas["nmse"][snr == l].mean() for l in levels])))
    macro_ls = float(db(np.mean([meas["ls_nmse"][snr == l].mean() for l in levels])))

    def run_with_g(gfun, batch=512):
        outs = []
        with torch.inference_mode():
            for i in range(0, len(x), batch):
                xb = torch.as_tensor(x[i:i + batch])
                base = torch.stack([(xb[:, 0] + xb[:, 2]) * .5, (xb[:, 1] + xb[:, 3]) * .5], 1)
                g = gfun(xb, i, batch).reshape(-1, 1, 1)
                feats = model.bn_out(model.blocks(model.stem(xb)))
                delta = model.head(torch.cat([feats, g * base], 1))
                outs.append((base + (1 - g) * delta).numpy())
        o = np.concatenate(outs)
        pred = (o[:, 0] + 1j * o[:, 1]) * rms[:, None]
        mask = np.asarray(ds["mask"], bool)
        ref = ds["href"]
        return np.sum(np.abs(pred[:, mask] - ref[:, mask]) ** 2, 1) / np.sum(np.abs(ref[:, mask]) ** 2, 1)

    variants = {
        "actual_pc_gate": lambda xb, i, b: torch.sigmoid((reliability_db(xb, "pc") - model.mu) / (F.softplus(model.s_raw) + 0.1)),
        "g=0 (full correction, head input g*base=0)": lambda xb, i, b: torch.zeros(len(xb)),
        "g=0.5": lambda xb, i, b: torch.full((len(xb),), 0.5),
        "g=1 (pure LS)": lambda xb, i, b: torch.ones(len(xb)),
        "true packet-SNR gate (same mu, width)": lambda xb, i, b: torch.sigmoid(
            (torch.as_tensor(snr[i:i + b], dtype=torch.float32) - model.mu) / (F.softplus(model.s_raw) + 0.1)),
    }
    var = {}
    for name, f in variants.items():
        err = run_with_g(f)
        var[name] = dict(per_snr_db={f"{l:g}": float(db(err[snr == l].mean())) for l in levels},
                         macro_db=float(db(np.mean([err[snr == l].mean() for l in levels]))))
    result = dict(checkpoint=str(args.checkpoint), mu_db=mu, gate_width_db=width, max_slope_per_db=1 / (4 * width),
                  macro_nmse_db=macro, macro_ls_nmse_db=macro_ls, per_snr=rows, frozen_weight_gate_replacements=var,
                  note="Frozen-weight replacements are diagnostics, not retrained ablations. SNR labels used only in the true-SNR row.")
    args.out.mkdir(parents=True)
    (args.out / "gate_diag_tgnb_v3.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("mu_db", "gate_width_db", "macro_nmse_db", "macro_ls_nmse_db")}))
    for r in rows:
        print(r["snr_db"], round(r["q_pc_mean_db"], 2), round(r["q_pc_std_db"], 2), round(r["g_mean"], 4), round(r["nmse_db"], 3))
    for n, v in var.items():
        print(n, round(v["macro_db"], 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
