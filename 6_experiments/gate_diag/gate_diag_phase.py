#!/usr/bin/env python3
"""Gate diagnostics and common-phase stress test of the deployed RG-BRN (V3) checkpoint on the TGn-B test set.

Inference only: no training, no weight change.  One run writes six files to a NEW output directory:

  proxy_vs_snr.csv          bias / spread / RMSE of the SNR proxy q (phase-consistent "PC" and L2) against the labelled packet SNR
  gate_vs_snr.csv           distribution of the gate g = sigmoid((q - mu) / width) per SNR level, NMSE, fraction worse than LS
  gate_swap_frozen.csv      macro NMSE with the gate replaced at inference (true packet SNR, per-level mean, shuffled, L2 proxy,
                            proxy shifted by -6 / -3 / +3 / +6 dB, g = 0, 0.5, 1); frozen weights, NOT retrained ablations
  phase_stress.csv          NMSE under a common phase rotation of the second L-LTF symbol (0 ... 60 degrees)
  phase_feature_drift.csv   change of the two proxies and of the gate under that rotation
  summary.json              headline numbers of all of the above plus the run identity (checkpoint / data hashes, device, subset)

The gate depends on the observations only (q is a function of the two L-LTF observations), so the proxy and gate statistics
(proxy_vs_snr.csv, the g columns, phase_feature_drift.csv) need no forward pass of the network: ``--proxy-only`` computes just
those on the full test set in seconds.

Inputs (all resolved relative to the repository root, never absolute):
  --data        TGn-B test split ``dataset.npz`` (13,824 pairs, 1,536 per SNR level of 0:5:40 dB), part of the release asset
                ``data_tgnb_v3`` (extract with ``python -B tools/fetch_assets.py --extract --only data_tgnb_v3``; it unpacks to
                ``work/data/test/dataset.npz``).  Default: $RGBRN_GATE_DIAG_DATA, else ``work/data/test/dataset.npz``.
  --checkpoint  default ``2_training/checkpoints/paper_model/model.pt`` (portable copy of the V3 checkpoint, identical tensors).
Output: --out (default ``work/gate_diag``); the directory must not exist yet, recorded results are never overwritten.

Examples (repository root)::

    python -B 6_experiments/gate_diag/gate_diag_phase.py --proxy-only                      # full test set, seconds
    python -B 6_experiments/gate_diag/gate_diag_phase.py --subset-per-snr 64 --phases 0 30 60 --out work/gate_diag_subset  # ~90 s, CPU
    python -B 6_experiments/gate_diag/gate_diag_phase.py --device cuda --out work/gate_diag_full         # paper run (GPU, ~2 min)

Method notes
  * The frozen-weight forward pass replicates ``models.BinaryResidualEstimator.forward`` with a supplied gate:
    out = base + (1 - g) * head([features, g * base]); the same g enters the head input and the residual scaling.
  * The common-phase test multiplies the second L-LTF observation by exp(j*phi) and rebuilds the target in the pair-average
    plane, href_phi = href (1 + exp(j*phi)) / 2 (the data store only the noiseless pair mean, so the two noiseless
    observations are treated as equal, the same approximation that defines the phi = 0 target).  Equivalent frequency offset
    for the 3.2 us spacing of the two L-LTF symbols: f = phi / (360 deg * 3.2 us).  It is a controlled constant rotation, not a
    CFO simulation (no intra-symbol rotation, no inter-carrier interference, no re-simulated receiver CFO correction).
  * "per-tone SNR" columns of proxy_vs_snr.csv are derived: mean |href|^2 over the 52 tones / (injected variance / 256); 256 is
    the front-end noise gain implied by the measured ratio of estimated to injected noise variance.

Attribution: the gate-diagnostic module (``measure_model``) and the model / data / metric modules are the repository's own
``3_simulation/paper_experiments`` package (Apache-2.0); this file is the portable form of the analysis script of the
2026-11-25 campaign, with the workstation paths replaced by arguments.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
_ROOT = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())
sys.path.insert(0, str(_ROOT / "tools"))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root(HERE)
sys.path.insert(0, str(ROOT / "3_simulation"))

DEFAULT_CHECKPOINT = ROOT / "2_training" / "checkpoints" / "paper_model" / "model.pt"
DEFAULT_DATA = ROOT / "work" / "data" / "test" / "dataset.npz"
DEFAULT_OUT = ROOT / "work" / "gate_diag"
SOURCE_CHECKPOINT_SHA256 = "b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca"   # original serialisation of the V3 model
T_SYM_US = 3.2          # the two L-LTF symbols are 64 samples apart at 20 Msps
NOISE_GAIN_FRONTEND = 256.0
SUBSET_SEED = 20261125
SHUFFLE_SEED = 20261125
VARIANT_TRUE_SNR = "true packet SNR in the gate (same mu,width)"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def rel(path: Path) -> str:
    """Repository-relative POSIX path when possible, else the bare file name (no absolute path in any output)."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return Path(path).name


def stratified_subset(snr, per_level: int, seed: int):
    """Sorted indices of `per_level` randomly chosen samples of every SNR level (deterministic for a seed)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    idx = []
    for lv in np.unique(snr):
        pool = np.flatnonzero(snr == lv)
        if per_level > len(pool):
            raise ValueError("--subset-per-snr %d exceeds the %d samples of SNR %g dB" % (per_level, len(pool), lv))
        idx.append(np.sort(rng.choice(pool, size=per_level, replace=False)))
    return np.sort(np.concatenate(idx))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("RGBRN_GATE_DIAG_DATA", DEFAULT_DATA)),
                    help="TGn-B test dataset.npz (default: $RGBRN_GATE_DIAG_DATA or work/data/test/dataset.npz)")
    ap.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="new output directory (default: work/gate_diag)")
    ap.add_argument("--phases", nargs="+", type=float, default=[0, 5, 10, 15, 20, 30, 40, 50, 60],
                    help="common-phase rotations in degrees (default: 0 5 10 15 20 30 40 50 60)")
    ap.add_argument("--subset-per-snr", type=int, default=0,
                    help="evaluate a stratified random subset of N pairs per SNR level (0 = all 1,536 per level)")
    ap.add_argument("--subset-seed", type=int, default=SUBSET_SEED)
    ap.add_argument("--proxy-only", action="store_true",
                    help="only the quantities that need no network forward pass: proxy_vs_snr.csv, gate_g_vs_snr.csv, "
                         "phase_feature_drift.csv, summary.json (seconds on the full test set)")
    ap.add_argument("--per-sample", action="store_true", help="also write per_sample.csv (q, g and per-sample NMSE of every variant)")
    ap.add_argument("--device", default="cpu", choices=["cpu", "cuda", "auto"], help="default cpu; auto = cuda when available")
    ap.add_argument("--threads", type=int, default=3, help="CPU threads (default 3)")
    ap.add_argument("--batch", type=int, default=512)
    a = ap.parse_args(argv)

    if not a.data.is_file():
        ap.error("test dataset not found: %s\n  extract the release asset first:  python -B tools/fetch_assets.py --extract --only data_tgnb_v3"
                 % a.data)
    if not a.checkpoint.is_file():
        ap.error("checkpoint not found: %s" % a.checkpoint)
    if a.out.exists():
        print("ERROR: --out exists already (recorded or earlier results are never overwritten): %s" % a.out, file=sys.stderr)
        return 2
    if a.threads < 1 or a.batch < 1 or a.subset_per_snr < 0:
        ap.error("--threads / --batch must be positive and --subset-per-snr non-negative")

    import numpy as np
    import torch
    import torch.nn.functional as F
    from paper_experiments.data import load_dataset, normalize_observations, subset as subset_dataset
    from paper_experiments.gate_diagnostics import measure_model
    from paper_experiments.metrics import db, nmse_per_sample
    from paper_experiments.models import load_checkpoint, reliability_db

    torch.set_num_threads(a.threads)
    dev = "cuda" if (a.device == "cuda" or (a.device == "auto" and torch.cuda.is_available())) else "cpu"
    if dev == "cuda" and not torch.cuda.is_available():
        ap.error("--device cuda requested but CUDA is not available")
    torch.backends.cudnn.allow_tf32 = False
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False

    t0 = time.time()
    out = a.out
    ds = load_dataset(str(a.data))
    if ds["metadata"].get("split") not in ("test", "historical_test"):
        ap.error("gate diagnostics require the test split (metadata split = %r)" % ds["metadata"].get("split"))
    n_full = len(ds["h1"])
    if a.subset_per_snr:
        ds = subset_dataset(ds, stratified_subset(np.asarray(ds["snr_db"], float), a.subset_per_snr, a.subset_seed))
    model, cfg, _ck = load_checkpoint(str(a.checkpoint))
    model.to(dev).eval()
    mask = np.asarray(ds["mask"], bool)
    snr = np.asarray(ds["snr_db"], float)
    levels = np.unique(snr)
    mu = float(model.mu.item())
    width = float(F.softplus(model.s_raw).item() + 0.1)
    out.mkdir(parents=True, exist_ok=False)

    def write(name, rows):
        with (out / name).open("x", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    def run(dataset, gfun=None, network=True):
        """Frozen-weight forward pass.  gfun(x_batch, start) -> gate [B]; None = the model's own gate.
        network=False skips the network (proxies and gate only)."""
        x, _, rms = normalize_observations(dataset)
        outs, gates, qs = [], [], {"pc": [], "l2": []}
        with torch.inference_mode():
            for i in range(0, len(x), a.batch):
                xb = torch.as_tensor(x[i:i + a.batch]).to(dev)
                for m in qs:
                    qs[m].append(reliability_db(xb, m).cpu().numpy())
                g = model.gate_value(xb) if gfun is None else gfun(xb, i).to(xb.device).reshape(-1, 1, 1)
                gates.append(g.reshape(-1).cpu().numpy())
                if network:
                    base = torch.stack([(xb[:, 0] + xb[:, 2]) * .5, (xb[:, 1] + xb[:, 3]) * .5], 1)
                    feats = model.bn_out(model.blocks(model.stem(xb)))
                    delta = model.head(torch.cat([feats, g * base], 1))
                    outs.append((base + (1 - g) * delta).cpu().numpy())
        pred = None
        if network:
            o = np.concatenate(outs)
            pred = np.zeros(dataset["h1"].shape, np.complex128)
            pred[:] = (o[:, 0] + 1j * o[:, 1]) * rms[:, None]
        return pred, np.concatenate(gates).astype(float), {m: np.concatenate(v).astype(float) for m, v in qs.items()}

    def per_snr(err):
        return {float(l): float(db(err[snr == l].mean())) for l in levels}

    def macro(err):
        return float(db(np.mean([err[snr == l].mean() for l in levels])))

    def rmse_range(qv):
        r = [float(np.sqrt(np.mean((qv[snr == l] - l) ** 2))) for l in levels]
        return min(r), max(r)

    def highsnr(err):
        return float(db(np.mean([err[snr == l].mean() for l in levels if l >= 25])))

    network = not a.proxy_only
    pred0, g0, q0 = run(ds, network=network)
    per_sample = {}
    err0 = ls0 = None
    if network:
        err0 = nmse_per_sample(pred0, ds["href"], mask)
        ls0 = nmse_per_sample((ds["h1"] + ds["h2"]) / 2, ds["href"], mask)
        per_sample["nmse_deployed"] = err0
        per_sample["nmse_ls"] = ls0
        print("macro NMSE: RG-BRN %.5f dB, LS %.5f dB (%d pairs)" % (macro(err0), macro(ls0), len(snr)), flush=True)

    # ---- 1) SNR proxy bias / RMSE against the labelled packet SNR
    inj = np.asarray(ds["injected_noise_variance"], float)
    sig_tone = np.mean(np.abs(np.asarray(ds["href"])[:, mask]) ** 2, axis=1)
    snr_tone = 10 * np.log10(sig_tone / (inj / NOISE_GAIN_FRONTEND))
    proxy_rows = []
    for lv in levels:
        k = snr == lv
        row = dict(snr_db=float(lv), n=int(k.sum()))
        for m in ("pc", "l2"):
            e = q0[m][k] - lv
            row.update({f"q_{m}_mean_db": float(q0[m][k].mean()), f"q_{m}_bias_db": float(e.mean()), f"q_{m}_std_db": float(e.std()),
                        f"q_{m}_rmse_db": float(np.sqrt(np.mean(e ** 2))), f"q_{m}_p05_db": float(np.quantile(q0[m][k], .05)),
                        f"q_{m}_p95_db": float(np.quantile(q0[m][k], .95))})
        e2 = q0["pc"][k] - snr_tone[k]
        row.update(activetone_snr_mean_db=float(snr_tone[k].mean()), q_pc_minus_activetone_bias_db=float(e2.mean()),
                   q_pc_minus_activetone_rmse_db=float(np.sqrt(np.mean(e2 ** 2))))
        proxy_rows.append(row)
    write("proxy_vs_snr.csv", proxy_rows)

    # ---- 2) gate distribution against SNR
    gate_rows = []
    if network:
        meas = measure_model(model, ds, batch_size=256, device=dev)
        assert np.allclose(meas["gate"], g0, atol=1e-6), "measure_model gate differs from the gate of the forward pass"
    for lv in levels:
        k = snr == lv
        g = g0[k]
        row = dict(snr_db=float(lv), n=int(k.sum()), g_mean=float(g.mean()), g_std=float(g.std()), g_p05=float(np.quantile(g, .05)),
                   g_p50=float(np.quantile(g, .5)), g_p95=float(np.quantile(g, .95)), g_min=float(g.min()), g_max=float(g.max()))
        if network:
            row.update(applied_correction_to_reference_power=float(meas["applied_residual_to_reference_ratio"][k].mean()),
                       nmse_db=float(db(meas["nmse"][k].mean())), ls_nmse_db=float(db(meas["ls_nmse"][k].mean())),
                       fraction_worse_than_ls=float(np.mean(meas["nmse"][k] > meas["ls_nmse"][k])))
        gate_rows.append(row)
    write("gate_vs_snr.csv" if network else "gate_g_vs_snr.csv", gate_rows)

    # ---- 3) frozen-weight gate replacement
    sigmoid_arg = lambda feat: torch.sigmoid((feat - model.mu) / (F.softplus(model.s_raw) + 0.1))  # noqa: E731
    swap_macro = {}
    if network:
        snr_t = torch.as_tensor(snr, dtype=torch.float32).to(dev)
        g_level = np.zeros(len(snr))
        for lv in levels:
            g_level[snr == lv] = g0[snr == lv].mean()
        rng = np.random.default_rng(SHUFFLE_SEED)
        g_shuf = g0.copy()
        for lv in levels:
            idx = np.flatnonzero(snr == lv)
            g_shuf[idx] = g0[rng.permutation(idx)]
        variants = {
            "actual blind PC-proxy gate (deployed)": None,
            VARIANT_TRUE_SNR: lambda xb, i: sigmoid_arg(snr_t[i:i + len(xb)]),
            "L2 proxy instead of PC proxy": lambda xb, i: sigmoid_arg(reliability_db(xb, "l2")),
            "g fixed to the per-SNR-level mean of the deployed gate": lambda xb, i: torch.as_tensor(g_level[i:i + len(xb)], dtype=torch.float32),
            "g shuffled across samples within the SNR level": lambda xb, i: torch.as_tensor(g_shuf[i:i + len(xb)], dtype=torch.float32),
            "proxy shifted by -6 dB": lambda xb, i: sigmoid_arg(reliability_db(xb, "pc") - 6.0),
            "proxy shifted by -3 dB": lambda xb, i: sigmoid_arg(reliability_db(xb, "pc") - 3.0),
            "proxy shifted by +3 dB": lambda xb, i: sigmoid_arg(reliability_db(xb, "pc") + 3.0),
            "proxy shifted by +6 dB": lambda xb, i: sigmoid_arg(reliability_db(xb, "pc") + 6.0),
            "g = 0 (full correction)": lambda xb, i: torch.zeros(len(xb), device=xb.device),
            "g = 0.5": lambda xb, i: torch.full((len(xb),), 0.5, device=xb.device),
            "g = 1 (pure LS)": lambda xb, i: torch.ones(len(xb), device=xb.device),
        }
        swap_rows = []
        for vi, (name, fn) in enumerate(variants.items()):
            pred = pred0 if fn is None else run(ds, fn)[0]
            e = nmse_per_sample(pred, ds["href"], mask)
            per_sample["nmse_v%02d" % vi] = e
            d = per_snr(e)
            swap_macro[name] = macro(e)
            row = dict(variant=name, macro_nmse_db=macro(e), delta_vs_deployed_db=macro(e) - macro(err0), highsnr_ge25_macro_db=highsnr(e))
            row.update({f"nmse_db_snr{int(l)}": d[float(l)] for l in levels})
            swap_rows.append(row)
            print("%-58s macro %8.3f" % (name, row["macro_nmse_db"]), flush=True)
        write("gate_swap_frozen.csv", swap_rows)

    # ---- 4) common-phase stress
    stress_rows, feat_rows = [], []
    for phi in a.phases:
        rot = np.exp(1j * np.deg2rad(phi))
        sh = dict(ds)
        sh["h2"] = ds["h2"] * rot
        sh["href"] = ds["href"] * (1 + rot) / 2
        _, g, q = run(sh, network=False) if not network else (None, None, None)
        if network:
            ls_e = nmse_per_sample((sh["h1"] + sh["h2"]) / 2, sh["href"], mask)
            pred, g, q = run(sh)
            e_v3 = nmse_per_sample(pred, sh["href"], mask)
            pred_l2 = run(sh, lambda xb, i: sigmoid_arg(reliability_db(xb, "l2")))[0]
            e_l2 = nmse_per_sample(pred_l2, sh["href"], mask)
            # observation-only phase alignment (diagnostic front-end fix, not part of the deployed design)
            corr = np.sum(sh["h1"][:, mask] * np.conj(sh["h2"][:, mask]), axis=1)
            r_hat = np.exp(1j * np.angle(corr))
            al = dict(sh)
            al["h2"] = sh["h2"] * r_hat[:, None]
            pred_al = run(al)[0]
            e_al = nmse_per_sample(pred_al * ((1 + np.conj(r_hat)) / 2)[:, None], sh["href"], mask)
            meth = {"LS (pair average)": ls_e, "RG-BRN V3 (deployed PC gate)": e_v3, "V3 weights, L2-proxy gate (frozen)": e_l2,
                    "V3 + observation-only phase alignment (diagnostic)": e_al}
            for key, e in zip(("ls", "v3", "l2gate", "aligned"), meth.values()):
                per_sample["nmse_phi%g_%s" % (phi, key)] = e
            for mname, e in meth.items():
                d = per_snr(e)
                stress_rows.append(dict(phase_deg=phi, equivalent_cfo_khz=phi / 360.0 / (T_SYM_US * 1e-6) / 1e3, method=mname,
                                        macro_nmse_db=macro(e), highsnr_ge25_macro_db=highsnr(e),
                                        **{f"nmse_db_snr{int(l)}": d[float(l)] for l in levels}))
            print("phi %5.1f deg (%.2f kHz): LS %.3f  V3 %.3f  V3-L2gate %.3f  V3-aligned %.3f"
                  % (phi, phi / 360 / 3.2e-6 / 1e3, macro(ls_e), macro(e_v3), macro(e_l2), macro(e_al)), flush=True)
        feat_rows.append(dict(phase_deg=phi, equivalent_cfo_khz=phi / 360.0 / (T_SYM_US * 1e-6) / 1e3,
                              q_pc_mean_change_db=float(np.mean(q["pc"] - q0["pc"])), q_pc_max_abs_change_db=float(np.max(np.abs(q["pc"] - q0["pc"]))),
                              g_pc_mean=float(g.mean()), g_pc_max_abs_change=float(np.max(np.abs(g - g0))),
                              q_l2_mean_change_db=float(np.mean(q["l2"] - q0["l2"])), q_l2_max_abs_change_db=float(np.max(np.abs(q["l2"] - q0["l2"]))),
                              # proxy RMSE against the labelled SNR under the rotation, min / max over the SNR levels (columns added by
                              # this portable script; at phi = 0 they equal the RMSE ranges of summary.json)
                              q_pc_rmse_min_db=rmse_range(q["pc"])[0], q_pc_rmse_max_db=rmse_range(q["pc"])[1],
                              q_l2_rmse_min_db=rmse_range(q["l2"])[0], q_l2_rmse_max_db=rmse_range(q["l2"])[1]))
    if stress_rows:
        write("phase_stress.csv", stress_rows)
    write("phase_feature_drift.csv", feat_rows)

    if a.per_sample:
        names = list(per_sample)
        with (out / "per_sample.csv").open("x", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["sample_id", "snr_db", "q_pc_db", "q_l2_db", "g"] + names)
            for i in range(len(snr)):
                w.writerow([str(ds["sample_id"][i]), float(snr[i]), repr(float(q0["pc"][i])), repr(float(q0["l2"][i])), repr(float(g0[i]))]
                           + [repr(float(per_sample[nm][i])) for nm in names])
        if network:
            (out / "per_sample_columns.json").write_text(json.dumps(
                {"nmse_deployed": "RG-BRN V3, deployed gate", "nmse_ls": "LS (pair average)",
                 **{"nmse_v%02d" % i: nm for i, nm in enumerate(variants)},
                 "nmse_phi<deg>_<key>": "common-phase test; key = ls | v3 | l2gate | aligned (see phase_stress.csv methods)"},
                indent=1), encoding="utf-8")

    summary = dict(
        mode="proxy_only" if a.proxy_only else "full_network",
        checkpoint=rel(a.checkpoint), checkpoint_sha256=sha256_file(a.checkpoint), checkpoint_source_sha256=SOURCE_CHECKPOINT_SHA256,
        test_split=rel(a.data), test_split_sha256=ds["metadata"].get("file_sha256"), n=len(snr), n_test_split=n_full,
        subset_per_snr=a.subset_per_snr, subset_seed=a.subset_seed if a.subset_per_snr else None,
        device=dev, torch_threads=a.threads, torch=torch.__version__,
        gate=dict(mu_db=mu, width_db=width), symbol_spacing_us=T_SYM_US,
        cfo_formula="equivalent_CFO_kHz = phi_deg/360 / 3.2 us / 1e3  (60 deg -> 52.08 kHz; 1 deg -> 0.868 kHz)",
        proxy_rmse_range_pc_db=[min(r["q_pc_rmse_db"] for r in proxy_rows), max(r["q_pc_rmse_db"] for r in proxy_rows)],
        proxy_bias_range_pc_db=[min(r["q_pc_bias_db"] for r in proxy_rows), max(r["q_pc_bias_db"] for r in proxy_rows)],
        proxy_rmse_range_l2_db=[min(r["q_l2_rmse_db"] for r in proxy_rows), max(r["q_l2_rmse_db"] for r in proxy_rows)],
        proxy_vs_activetone_bias_range_db=[min(r["q_pc_minus_activetone_bias_db"] for r in proxy_rows),
                                           max(r["q_pc_minus_activetone_bias_db"] for r in proxy_rows)],
        gate_mean_by_snr={r["snr_db"]: r["g_mean"] for r in gate_rows}, gate_std_by_snr={r["snr_db"]: r["g_std"] for r in gate_rows},
        wall_seconds=round(time.time() - t0, 1),
        stress_scope="controlled constant frequency-domain rotation of the second L-LTF symbol (common phase error); not a full CFO simulation "
                     "(no intra-symbol rotation/ICI, receiver CFO correction not re-simulated); target = pair-average plane")
    if network:
        summary["reproduced_macro_v3_db"] = macro(err0)
        summary["reproduced_macro_ls_db"] = macro(ls0)
        summary["gate_swap_macro_db"] = swap_macro
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=float), encoding="utf-8")
    print("done %.1f s -> %s" % (time.time() - t0, rel(out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
