"""Common-phase (residual-CFO proxy) stress of retrained checkpoints on the TGn-B V3 test split.

Construction is IDENTICAL to section 4 of the diagnostic of the gate study (6_experiments/gate_diag/gate_diag_phase.py; the
2026-11-25 campaign called it tgnb_gate_and_phase_diagnostics.py and, being a script and not a module, it could not be imported,
so the three construction lines are repeated verbatim here and the reproduction of its V3 numbers is checked numerically below):
    h2   -> h2 * exp(j*phi)                       phi in {0,5,10,15,20,30,40,50,60} degrees
    href -> href * (1 + exp(j*phi)) / 2           (target in the pair-average plane)
    equivalent CFO = phi / 360 / 3.2 us           (two L-LTF symbols are 64 samples = 3.2 us apart)
This is a controlled constant frequency-domain rotation of the second L-LTF observation (common phase
error); it is NOT a full CFO simulation (no intra-symbol rotation / ICI, receiver CFO correction not re-simulated).

Difference to the gate-study script: that script re-implemented the forward pass for the PC-gated deployed
network only; here every checkpoint is run through paper_experiments.models.predict(), i.e. its own gate
(pc / l2 / none) and head input exactly as in training, so retrained no-gate and L2-gate networks are scored
correctly.  Metrics: paper_experiments.metrics.nmse_per_sample; per-SNR linear mean; macro = equal-SNR mean
of the per-SNR linear means, then 10log10 (the frozen headline definition).

Usage (repository root; run directory work/ablation, see ablation_common.py):
  python -B 6_experiments/ablation/stress_phase.py --runs bin_pc_s1 bin_nogate_s1 ...   # writes runs/<name>/phase_stress.csv
  python -B 6_experiments/ablation/stress_phase.py --v3                                 # deployed V3 + LS reference, checked against
                                                                                        # 6_experiments/gate_diag/results/phase_stress.csv
Inference only.  Each network is run over the 13,824 test pairs once per phase (9 phases); recorded run: 64.5 s for one retrained
checkpoint on the GPU (logs/hooks.log of the campaign).  --device cpu works; one pass over the test split took 73 s on two CPU
threads for the deployed network (3_simulation/baselines/README.md), i.e. roughly 11 minutes for nine phases (extrapolated, not run).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ablation_common as C  # noqa: E402

ROOT = C.OUT
DATA_TEST = C.DATA / "test" / "dataset.npz"
V3_CKPT = C.V3_CKPT
SEEDS_CSV = C.PHASE_REFERENCE_CSV

import numpy as np  # noqa: E402
import torch  # noqa: E402

from paper_experiments.data import file_sha256, load_dataset, normalize_observations  # noqa: E402
from paper_experiments.metrics import db, nmse_per_sample  # noqa: E402
from paper_experiments.models import load_checkpoint, predict  # noqa: E402

PHASES = [0, 5, 10, 15, 20, 30, 40, 50, 60]
T_SYM_US = 3.2


def rotate(ds, phi_deg):
    rot = np.exp(1j * np.deg2rad(phi_deg))
    sh = dict(ds)
    sh["h2"] = ds["h2"] * rot
    sh["href"] = ds["href"] * (1 + rot) / 2
    return sh


def summarize(err, snr, levels):
    per = {float(l): float(db(err[snr == l].mean())) for l in levels}
    macro = float(db(np.mean([err[snr == l].mean() for l in levels])))
    high = float(db(np.mean([err[snr == l].mean() for l in levels if l >= 25])))
    return per, macro, high


@torch.inference_mode()
def gate_mean(model, sh, dev, batch=1024):
    x, _, _ = normalize_observations(sh)
    out = []
    for i in range(0, len(x), batch):
        xb = torch.as_tensor(x[i:i + batch]).to(dev)
        out.append(model.gate_value(xb).reshape(-1).float().cpu().numpy())
    return float(np.concatenate(out).mean())


def evaluate_model(model, cfg, ds, dev, label, seed, run):
    mask = np.asarray(ds["mask"], bool)
    snr = np.asarray(ds["snr_db"], float)
    levels = np.unique(snr)
    rows = []
    for phi in PHASES:
        sh = rotate(ds, phi)
        pred = predict(model, sh, batch_size=128, device=dev)
        err = nmse_per_sample(pred, sh["href"], mask)
        per, macro, high = summarize(err, snr, levels)
        row = dict(run=run, variant=label, seed=seed, phase_deg=phi,
                   equivalent_cfo_khz=round(phi / 360.0 / (T_SYM_US * 1e-6) / 1e3, 4),
                   macro_nmse_db=macro, highsnr_ge25_db=high,
                   gate_mean=gate_mean(model, sh, dev) if cfg.gate in ("pc", "l2") else (0.0 if cfg.gate == "none" else ""))
        row.update({f"nmse_db_snr{int(l)}": per[float(l)] for l in levels})
        rows.append(row)
        print(f"  {run:18s} phi={phi:3d} deg  macro {macro:9.4f} dB  high-SNR {high:9.4f}  gate_mean {row['gate_mean']}", flush=True)
    return rows


def write_rows(path, rows):
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--runs", nargs="*", default=[])
    p.add_argument("--v3", action="store_true")
    p.add_argument("--device", default="cuda")
    a = p.parse_args(argv)
    torch.set_num_threads(3)
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False
    dev = a.device
    t0 = time.time()
    ds = load_dataset(C.check_data("test"))
    assert len(ds["h1"]) == 13824
    mask = np.asarray(ds["mask"], bool)
    snr = np.asarray(ds["snr_db"], float)
    levels = np.unique(snr)
    from build_summary import label as variant_label

    if a.v3:
        out = ROOT / "runs/_harness_check_v3"
        out.mkdir(parents=True, exist_ok=True)
        model, cfg, _ = load_checkpoint(V3_CKPT, device=dev)
        rows = evaluate_model(model, cfg, ds, dev, "reference_V3_deployed_warmstart_chain", 11, "_v3")
        ls_rows = []
        for phi in PHASES:
            sh = rotate(ds, phi)
            err = nmse_per_sample((sh["h1"] + sh["h2"]) * 0.5, sh["href"], mask)
            per, macro, high = summarize(err, snr, levels)
            row = dict(run="_ls", variant="reference_LS_dual_LLTF", seed="", phase_deg=phi,
                       equivalent_cfo_khz=round(phi / 360.0 / (T_SYM_US * 1e-6) / 1e3, 4),
                       macro_nmse_db=macro, highsnr_ge25_db=high, gate_mean="")
            row.update({f"nmse_db_snr{int(l)}": per[float(l)] for l in levels})
            ls_rows.append(row)
        write_rows(out / "phase_stress.csv", rows + ls_rows)
        # numerical check against the common-phase table of the gate study (same construction, independent code path)
        ref = {}
        for r in csv.DictReader(SEEDS_CSV.open(encoding="utf-8")):
            ref[(float(r["phase_deg"]), r["method"])] = r
        worst, worst_ls = 0.0, 0.0
        for rows_, method in ((rows, "RG-BRN V3 (deployed PC gate)"), (ls_rows, "LS (pair average)")):
            for r in rows_:
                s = ref[(float(r["phase_deg"]), method)]
                d = max(abs(float(s["macro_nmse_db"]) - r["macro_nmse_db"]),
                        abs(float(s["highsnr_ge25_macro_db"]) - r["highsnr_ge25_db"]),
                        *[abs(float(s[f"nmse_db_snr{int(l)}"]) - r[f"nmse_db_snr{int(l)}"]) for l in levels])
                if method.startswith("RG-BRN"):
                    worst = max(worst, d)
                else:
                    worst_ls = max(worst_ls, d)
        check = dict(seeds_agent_csv=C.rel(SEEDS_CSV), seeds_agent_csv_sha256=file_sha256(SEEDS_CSV),
                     v3_checkpoint_sha256=file_sha256(V3_CKPT), max_abs_diff_db_v3_all_columns=worst,
                     max_abs_diff_db_ls_all_columns=worst_ls, phases=PHASES, seconds=time.time() - t0)
        (out / "phase_stress_vs_seeds_agent.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
        print("V3 reproduces the gate-study common-phase table: max |diff| = %.2e dB (V3), %.2e dB (LS)" % (worst, worst_ls), flush=True)

    for name in a.runs:
        run = ROOT / "runs" / name
        res = json.loads((run / "result.json").read_text(encoding="utf-8"))
        model, cfg, _ = load_checkpoint(run / "train/best.pt", device=dev)
        assert file_sha256(run / "train/best.pt") == res["checkpoint_sha256"]
        rows = evaluate_model(model, cfg, ds, dev, variant_label(res["model_config"]), res["seed"], name)
        write_rows(run / "phase_stress.csv", rows)
    print("stress done in %.1f s" % (time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
