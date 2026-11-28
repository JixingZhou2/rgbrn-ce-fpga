# Gate diagnostics and common-phase stress of the deployed RG-BRN (V3) checkpoint on TGn-B

Paper claim supported: the reliability gate of RG-BRN is driven by a blind, phase-consistent SNR proxy that carries essentially all the information the gate can use. With the
frozen V3 weights, replacing that proxy by the true packet SNR changes the macro NMSE by 0.014 dB (-22.566 -> -22.580 dB); the gate's useful content is its SNR-dependent level
(0.27 at 0 dB to 0.93 at 40 dB); the network tolerates a proxy bias of 3 dB and removing the gate costs 6.0 dB (g = 0) to 10.7 dB (g = 1, plain LS) of macro NMSE; and the phase-consistent
proxy is invariant to a common phase error between the two L-LTF symbols (change <= 0.015 dB for rotations up to 60 degrees) while the L2 proxy is not.

Inference only: no training, no weight change. Every number below is read from a file of this folder (cited in brackets).

Where the manuscript uses it:

* **Sec. III-A:** the proxy tracks the SNR on the active tones (on average 1.0-1.1 dB above the labelled packet SNR of Sec. VI-A; column `activetone_snr_mean_db` of `results/proxy_vs_snr.csv`) within **0.12 dB** mean bias and 0.6-1.1 dB root-mean-square error up to 25 dB (the last two columns of the proxy table below; derived basis, see "Boundary"); rotating the second L-LTF symbol by 5 to 60 degrees (4.3-52.1 kHz CFO-equivalent)
  changes the phase-consistent proxy by at most 0.015 dB per packet, whereas the L2 proxy drifts by 19.7 dB on average at 60 degrees; there the deployed RG-BRN keeps a 10.62 dB macro gain over LS (10.66 dB at 0 degrees).
* **Sec. III-B and VI-B:** the gate rises from 0.27 at 0 dB to 0.93 at 40 dB while the applied correction falls from 0.37 to 3.7 x 10^-5 of the channel power; from 25 dB the mean weight `1 - g` of the correction is 0.07-0.21 (`results/gate_vs_snr.csv`).
* **Sec. I and VI-B:** the active-tone effective-SNR costs at 10-dB packet SNR (1.77 dB for LS, 0.72 dB for the openwifi smoother, 0.24 dB for RG-BRN) use the mean active-tone SNR of that level, 11.05 dB (printed 11.1 dB), with the NMSE values of `7_paper_results/data/nmse_by_snr.csv`.
* **Sec. VI-B (frozen deployed weights):** the blind proxy is as good as the true packet SNR (macro NMSE within 0.014 dB), tolerates an offset of +-3 dB (at most 0.24 dB), and at 60 degrees beats an L2-proxy gate by 1.9 dB (-21.25 against -19.38 dB). These frozen-weight replacements have no row in Table II; the retrained variants of Table II are in [`../ablation/`](../ablation/README.md), and the 60-degree column of its deployed row is the phase stress below.

## Boundary of the claim

* **Frozen-weight diagnostics, not retrained ablations.** The gate enters the head input (`g * base`) and the residual scale (`1 - g`); each replacement changes both with the weights kept at the
  trained values. The retrained rows of Table II (a network trained without the gate, the FP32 twin, the seed spread, a retrained L2-proxy network) are a different experiment: [`../ablation/`](../ablation/).
* Data: the 13,824-pair TGn-B test split (1,536 pairs per SNR level, 0:5:40 dB), the approximate receiver-domain data of `docs/REPRODUCIBILITY_NOTES.md` (claim boundary 9). SNR is the received
  active-packet time-domain signal power over the injected AWGN variance. NMSE is the linear per-level mean over the 52 active tones; "macro" is the dB value of the equal-weight mean over the nine levels.
* The true-SNR variant uses the dataset's SNR label in the gate with the deployed `mu`, `width`; it shows what a perfect proxy would add, it is not a deployable receiver.
* **Common-phase stress** multiplies the second L-LTF observation by `exp(j*phi)` and rebuilds the target in the pair-average plane (the data store only the noiseless pair mean, so the two noiseless
  observations are taken as equal, as at `phi = 0`). The equivalent frequency offset for the 3.2 us spacing of the two L-LTF symbols is `phi / (360 deg x 3.2 us)` (60 deg = 52.08 kHz). It is a controlled
  constant rotation, **not** a CFO simulation: no intra-symbol rotation, no inter-carrier interference, no receiver CFO tracking.
* "Phase-consistent proxy" (PC) is `q = 10 log10(2|C| / (P - 2|C|))`, `C` the correlation of the two observations, `P` their total power; the L2 proxy is `10 log10(|mean|^2 / |H1 - H2|^2)`.
  The +1.1 dB offset of the PC proxy against the *labelled* packet SNR is a definition offset: against the per-tone SNR derived from the simulator quantities (`proxy_vs_snr.csv`, last two columns; derived,
  not independently measured) the bias is -1.36 ... +0.12 dB. The physical cause of the drop at 35-40 dB was not isolated.
* RMSE of the proxies: the ranges 1.01-1.54 dB (PC) and 1.02-3.59 dB (L2) (`results/summary.json`) are the **zero-phase** errors against the labelled SNR. Under rotation the PC range stays
  1.014-1.541 dB at every phase up to 60 degrees; the L2 range grows to 3.73-41.25 dB at 60 degrees (`results/cpu_check/proxy_full/phase_feature_drift.csv`, columns `q_*_rmse_min_db` / `q_*_rmse_max_db`;
  CPU re-computation on the full test split, columns added by the portable script, not part of the recorded GPU run).

## Results (recorded run: GPU, 13,824 pairs, 110.7 s wall, `results/summary.json`)

Checkpoint: `2_training/checkpoints/paper_model/model.pt` (SHA-256 `3d531722...2a83d`, exact-tensor copy of the V3 checkpoint `b329c62f...74876ca`); the recorded run used the original serialisation. Gate:
`g = sigmoid((q - mu) / width)`, mu = 11.676 dB, width = 10.762 dB (`results/summary.json`, `gate`).

**Gate replacement at inference, frozen V3 weights** [`results/gate_swap_frozen.csv`]

| Gate used with the V3 weights | Macro NMSE (dB) | vs deployed (dB) | High-SNR (>= 25 dB) (dB) | 40 dB (dB) |
|---|---:|---:|---:|---:|
| deployed blind PC-proxy gate | -22.566 | +0.000 | -35.266 | -40.557 |
| true packet SNR in the gate (same mu, width) | -22.580 | -0.014 | -35.333 | -40.819 |
| L2 proxy instead of PC proxy | -22.500 | +0.065 | -35.160 | -39.798 |
| g fixed to the per-SNR-level mean of the deployed gate | -22.589 | -0.023 | -35.302 | -40.750 |
| g shuffled across samples within the SNR level | -22.575 | -0.009 | -35.296 | -40.742 |
| proxy shifted by -6 dB | -22.089 | +0.477 | -34.747 | -38.860 |
| proxy shifted by -3 dB | -22.450 | +0.116 | -35.164 | -39.812 |
| proxy shifted by +3 dB | -22.326 | +0.240 | -35.150 | -41.084 |
| proxy shifted by +6 dB | -21.695 | +0.871 | -34.917 | -41.419 |
| g = 0 (full correction) | -16.542 | +6.024 | -18.050 | -18.089 |
| g = 0.5 | -20.881 | +1.685 | -29.119 | -29.191 |
| g = 1 (pure LS) | -11.906 | +10.660 | -33.181 | -41.631 |

The blind proxy is as good as the true SNR (0.014 dB). The per-level mean gate and the within-level shuffled gate are not worse than the deployed gate (-0.023 / -0.009 dB): the information in the gate is
its SNR-dependent level, not its per-packet fluctuation. A proxy bias of 3 dB costs 0.12-0.24 dB, 6 dB costs 0.48-0.87 dB; the L2 proxy costs 0.065 dB on nominal data and fails under phase error (below).

**Gate by SNR level** [`results/gate_vs_snr.csv`]

| SNR (dB) | g mean | g std | g p05 | g p95 | share of pairs worse than LS | RG-BRN NMSE (dB) | LS NMSE (dB) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 0.2732 | 0.0194 | 0.242 | 0.306 | 0.001 | -15.27 | -4.01 |
| 5 | 0.3746 | 0.0168 | 0.347 | 0.403 | 0.000 | -19.54 | -9.01 |
| 10 | 0.4880 | 0.0152 | 0.463 | 0.513 | 0.000 | -23.45 | -14.05 |
| 15 | 0.6023 | 0.0139 | 0.580 | 0.626 | 0.001 | -26.72 | -19.04 |
| 20 | 0.7061 | 0.0117 | 0.686 | 0.726 | 0.001 | -29.34 | -24.06 |
| 25 | 0.7921 | 0.0095 | 0.777 | 0.809 | 0.005 | -32.05 | -28.95 |
| 30 | 0.8570 | 0.0077 | 0.844 | 0.870 | 0.073 | -34.94 | -33.71 |
| 35 | 0.9021 | 0.0069 | 0.891 | 0.912 | 0.396 | -38.04 | -38.08 |
| 40 | 0.9307 | 0.0084 | 0.915 | 0.940 | 0.858 | -40.56 | -41.63 |

The gate rises monotonically from 0.27 to 0.93; the within-level spread (std 0.007-0.019) is an order of magnitude smaller than the spread across levels. The file also holds the applied-correction to
reference-power ratio per level.

**Proxy error against the labelled packet SNR** [`results/proxy_vs_snr.csv`]

| SNR (dB) | PC mean | PC bias | PC std | PC RMSE | L2 bias | L2 RMSE | PC bias, active-tone SNR | PC RMSE, active-tone SNR |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 1.12 | +1.12 | 1.06 | 1.54 | -0.63 | 1.02 | +0.12 | 1.05 |
| 5 | 6.15 | +1.15 | 0.77 | 1.39 | -1.49 | 1.65 | +0.11 | 0.77 |
| 10 | 11.16 | +1.16 | 0.65 | 1.33 | -1.82 | 1.94 | +0.11 | 0.65 |
| 15 | 16.15 | +1.15 | 0.63 | 1.31 | -1.90 | 2.01 | +0.09 | 0.62 |
| 20 | 21.12 | +1.12 | 0.61 | 1.27 | -1.92 | 2.01 | +0.06 | 0.60 |
| 25 | 26.08 | +1.08 | 0.62 | 1.25 | -1.96 | 2.06 | +0.03 | 0.61 |
| 30 | 30.96 | +0.96 | 0.67 | 1.17 | -2.09 | 2.20 | -0.09 | 0.65 |
| 35 | 35.61 | +0.61 | 0.81 | 1.01 | -2.45 | 2.58 | -0.45 | 0.90 |
| 40 | 39.70 | -0.30 | 1.29 | 1.33 | -3.35 | 3.59 | -1.36 | 1.84 |

PC RMSE 1.01-1.54 dB (bias -0.30 ... +1.16 dB); L2 RMSE 1.02-3.59 dB.

**Common-phase stress, macro NMSE (dB) against the phase-adjusted target** [`results/phase_stress.csv`]

| phi (deg) | equivalent CFO (kHz) | LS | RG-BRN V3 (deployed) | V3 weights + L2-proxy gate (frozen) | V3 + observation-only phase alignment (diagnostic) |
|---:|---:|---:|---:|---:|---:|
| 0 | 0.00 | -11.906 | -22.566 | -22.500 | -22.562 |
| 5 | 4.34 | -11.897 | -22.547 | -22.404 | -22.559 |
| 10 | 8.68 | -11.871 | -22.521 | -22.215 | -22.549 |
| 15 | 13.02 | -11.828 | -22.480 | -21.960 | -22.533 |
| 20 | 17.36 | -11.769 | -22.422 | -21.670 | -22.511 |
| 30 | 26.04 | -11.596 | -22.233 | -21.053 | -22.446 |
| 40 | 34.72 | -11.352 | -21.985 | -20.473 | -22.351 |
| 50 | 43.40 | -11.032 | -21.658 | -19.918 | -22.221 |
| 60 | 52.08 | -10.630 | -21.248 | -19.382 | -22.051 |

At 60 degrees the deployed model loses 1.32 dB macro (LS loses 1.28 dB for the same change of target) and keeps a 10.6 dB advantage over LS; at >= 25 dB it is -34.241 dB against -35.266 dB at 0 degrees and
-31.969 dB for LS, while the L2-gated variant is at -22.785 dB. The PC proxy is invariant to the phase (mean change |q| <= 1.9e-5 dB, largest single-sample change 0.0147 dB, the gate changes by < 8e-5), whereas the
L2 proxy drops by 4.6 dB (5 deg) to 19.7 dB (60 deg) on average and by up to 40.5 dB for single samples (`results/phase_feature_drift.csv`), which is why the L2-gated variant degrades.
The observation-only phase alignment (diagnostic front-end fix, not part of the deployed design) restores the zero-phase result to within 0.52 dB at 60 degrees.

## Inputs

| Input | Where | Note |
|---|---|---|
| TGn-B test split `dataset.npz` (13,824 pairs) | release asset `data_tgnb_v3` (`release/assets.json`: `data_tgnb_v3.zip`, SHA-256 `1284226b6e4948fed45713f524fd8eed45c14fab5e9afe0498894c8f8b76783c`, 61,050,937 bytes); member `test/dataset.npz` SHA-256 `e4d6aad4ec78b3dff8c7783bc07c520aaa0947b0a65e35af7ce432e51673fc05` | `python -B tools/fetch_assets.py --extract --only data_tgnb_v3` unpacks to `work/data/` (git-ignored); the scripts default to `work/data/test/dataset.npz` or `$RGBRN_GATE_DIAG_DATA` |
| Checkpoint | `2_training/checkpoints/paper_model/model.pt` (tracked) | identities in `docs/REPRODUCIBILITY_NOTES.md` |
| Model, data and metric code, `measure_model` | `3_simulation/paper_experiments/` (`models.py`, `data.py`, `metrics.py`, `gate_diagnostics.py`, `baselines.py`) | imported unchanged; the repository root is found through `tools/repo_root.py` |

## Files

| File | Content |
|---|---|
| `gate_diag_phase.py` | the generator of every file in `results/` (portable form of the analysis script of the 2026-11-25 campaign): path arguments, `--out` default `work/gate_diag` (must not exist), CPU default, `--subset-per-snr`, `--proxy-only`, `--per-sample`, `--phases`, `--device`, `--threads` |
| `check_reproduction.py` | the CPU reproduction check (below): runs the generator twice and compares with `results/` |
| `results/` | recorded results of the GPU run: `proxy_vs_snr.csv`, `gate_vs_snr.csv`, `gate_swap_frozen.csv`, `phase_stress.csv`, `phase_feature_drift.csv`, `summary.json` (workstation paths replaced by `<WS>` placeholders; only the text label of one variant of `gate_swap_frozen.csv` / `summary.json` was reworded, every number is unchanged) |
| `results/cpu_check/` | outputs of the recorded CPU check: `repro_check.json` (every compared value and verdict), `proxy_full/` (full-split proxy tables), `subset/` (64 pairs per level, all variants) |

## Commands (repository root, PowerShell 5.1 or any shell; Python 3.11+, numpy, torch (CPU build is enough))

```powershell
python -B tools/fetch_assets.py --extract --only data_tgnb_v3                       # once; 61 MB archive -> work/data/

# the reproduction check (about 100 s on 3 CPU threads, writes work/gate_diag_check/)
python -B 6_experiments/gate_diag/check_reproduction.py

# proxy and gate statistics of the full test split, no network pass (11-15 s)
python -B 6_experiments/gate_diag/gate_diag_phase.py --proxy-only --out work/gate_diag_proxy

# all variants on a stratified subset (64 pairs per level, phases 0/30/60; 63-80 s)
python -B 6_experiments/gate_diag/gate_diag_phase.py --subset-per-snr 64 --phases 0 30 60 --out work/gate_diag_subset

# the full run that produced results/ (13,824 pairs, nine phases, about 40 forward passes of the network)
python -B 6_experiments/gate_diag/gate_diag_phase.py --device cuda --out work/gate_diag_full   # GPU: 110.7 s as recorded
python -B 6_experiments/gate_diag/gate_diag_phase.py --out work/gate_diag_full_cpu            # CPU, 3 threads: about 1 h (extrapolated, not run)
```

Outputs of a full run: the six files of `results/` (a `--proxy-only` run writes `proxy_vs_snr.csv`, `gate_g_vs_snr.csv`, `phase_feature_drift.csv`, `summary.json`; `--per-sample` adds `per_sample.csv`).
`--out` must not exist; re-runs never overwrite `results/`. Memory: peak working set 0.63 GB measured for the subset run (the full test split is loaded; the full run adds only per-pass arrays of a few MB).

## Reproduction check and its result

The recorded numbers come from a GPU run of 40 forward passes over 13,824 pairs; a full CPU run is about an hour (about 88 s per pass, extrapolated from 3.7 s per pass over 576 pairs), so
`check_reproduction.py` reproduces what is cheap exactly and the rest on a stratified subset. Command: `python -B 6_experiments/gate_diag/check_reproduction.py` (cwd = repository root, test split extracted from
`data_tgnb_v3` into a scratch directory with `fetch_assets.py --extract --dest`, passed with `--data`; CPU, 3 threads, torch 2.14.0, the machine shared with other jobs). Result recorded in `results/cpu_check/repro_check.json`: **PASS, 92.3 s**
(full-split proxy run 11.4 s, subset run 74.0 s).

| Check | Compared with | Max deviation | Tolerance |
|---|---|---:|---:|
| A1 row keys (SNR level, n, phase) | recorded tables | 0 | exact |
| A2 proxy moments (mean, bias, std, RMSE) of PC and L2, full split | `proxy_vs_snr.csv` | 1.19e-4 dB | 1e-2 dB |
| A3 percentiles and single-sample extremes, full split | `proxy_vs_snr.csv`, `phase_feature_drift.csv` | 4.66e-3 dB | 1e-2 dB |
| A4 gate statistics (mean, std, quantiles, min, max), full split | `gate_vs_snr.csv` | 2.81e-5 | 1e-4 |
| A5 proxy RMSE ranges at phi = 0 | `summary.json` | 3.72e-5 dB | 1e-2 dB |
| B1 per-sample q_pc, q_l2, g of the 576-pair subset | the same samples of the full-split run | 0 | 1e-4 |
| B2 gate = sigmoid((q_pc - mu) / width), per sample | the subset itself | 8.9e-8 | 1e-4 |
| B2 g = 1 equals LS, per sample | the subset itself | 1.7e-5 dB | 1e-3 dB |
| B3 per-level gate mean, subset against recorded | `gate_vs_snr.csv` | max z = 1.94 | z <= 4 |
| B4 19 paired macro differences (11 gate replacements against the deployed gate, 4 methods x phases 30 and 60 against phase 0) | `gate_swap_frozen.csv`, `phase_stress.csv` | 0.248 dB (g = 0; SE 0.123 dB) | max(3 SE, 0.02 dB) |

Reading. The proxy and gate tables of the full split agree with the recorded GPU run to 1.2e-4 dB (moments) and 4.7e-3 dB (percentiles / extremes), the 1e-6 dB level is **not** reached for the PC proxy:
`q_PC` is a float32 quantity with a cancellation (`P - 2|C|`) whose rounding grows with SNR (per-sample difference to a float64 evaluation: 3.0e-6 dB at 0 dB, 1.3e-2 dB at 40 dB, `repro_check.json`,
`f32_vs_f64_q_pc_max_dev_db_by_snr`), and CPU and GPU reductions round differently; the L2 proxy agrees to 2.9e-6 dB. The NMSE-based entries are compared on the subset (576 of 13,824 pairs): the subset's
absolute macro values differ from the full-split ones by sampling (deployed -22.222 dB, LS -11.719 dB on the subset against -22.566 / -11.906 dB), so the comparison uses paired differences with an
SNR-stratified bootstrap standard error (1,000 resamples); all 19 differences agree within 3 SE (the largest, g = 0 with +5.775 against +6.024 dB, is 2.0 SE). The full-split deployed and LS macro NMSE
(-22.565859 / -11.906135 dB) are reproduced on CPU by `3_simulation/baselines/gate_diag_tgnb_v3.py` and `3_simulation/run_eval.py` (`docs/REPRODUCIBILITY_NOTES.md`), not by this check.
The earlier shipped file `7_paper_results/data/gate_diag_tgnb_v3.json` is the output of that other script (same quantities, per-level and frozen-weight rows; deployed macro -22.565859 dB against -22.565856 dB here);
this folder adds the proxy errors, the shuffle / per-level-mean / L2 / shift variants and the phase stress.

## Not verified

* The full-split NMSE entries (all gate replacements and all nine phases) were not re-run on the CPU (about an hour); they are reproduced on the subset within bootstrap error and as the recorded GPU run.
* Bit-level agreement of the PC proxy between devices (1e-6 dB): not reached (float32 rounding, see above); no GPU run was made for this check.
* Physical cause of the PC proxy offset at 35-40 dB (INT16 rounding / approximate FFT suspected, not isolated); the per-tone SNR and the 1/256 noise gain used to derive it are derived quantities.
* Effect of a true CFO (intra-symbol rotation, ICI, receiver CFO correction); the equal-noiseless-observations approximation of the phase target.
* Retrained (not frozen) gate variants are not part of this folder (they are in [`../ablation/`](../ablation/)); other profiles (TGn A-F) and other weight sets (mixed) were not diagnosed.
* The shipped test split was checked by SHA-256 (`e4d6aad4...3fc05`); the recorded run's input is the workspace file of the same name (identical in the packaging acceptance pass, `docs/REPRODUCIBILITY_NOTES.md`).
