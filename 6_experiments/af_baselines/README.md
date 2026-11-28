# Covariance estimators on TGn A-F versus RG-BRN (zero-shot and profile-blind classes)

Paper claim supported (Sec. VI-G, Fig. 8): on the six TGn profiles A-F (6 profiles x 9 SNR points x 256 test pairs = 13,824 pairs), the RG-BRN channel estimator is compared
with the classical covariance estimator (linear minimum-mean-square-error, LMMSE, with an estimated covariance and a per-packet noise estimate) **in the
same information class**, so that a difference comes from the estimator and not from what it was told. Fig. 8a is the zero-shot class (estimators fitted on TGn-B), Fig. 8b the
profile-blind class (estimators without profile information):

| class | RG-BRN | covariance LMMSE | A-F macro NMSE (dB), RG-BRN / LMMSE | difference, 95 % CI |
|---|---|---|---|---|
| zero-shot (both fitted on TGn-B only) | TGn-B-trained weights | covariance of the TGn-B training set | -17.58 / -11.68 | -5.90 dB [-5.96, -5.83] |
| profile-blind (one fit on the mixed A-F training set, no profile label at inference) | one mixed-trained weight set | one pooled covariance | -19.97 / -18.62 | -1.35 dB [-1.40, -1.29] |

* Zero-shot class: RG-BRN is ahead on the A-F macro by 5.90 dB, at every SNR point of the A-F pool (from 2.51 dB at 0 dB to 17.67 dB at 40 dB) and on every profile C-F
  (2.32 dB on C to 7.25 dB on F); on A the two tie (-0.04 dB, CI contains 0) and on B, the training profile, the covariance estimator is 0.16 dB ahead.
* Profile-blind class: RG-BRN is ahead on **every** profile (0.36 dB on E to 5.19 dB on A, all intervals exclude 0), by 1.35 dB on the A-F macro and 0.95 dB on B-F. The
  advantage is a 0-15 dB SNR advantage (0.84-1.53 dB); from 20 dB upward the pooled covariance is ahead (A-F, SNR >= 25 dB: 2.05 dB [1.99, 2.11]).
* From TGn-B to F the macro NMSE rises by 8.39 dB for RG-BRN with TGn-B weights and by 15.80 dB for the TGn-B-fitted LMMSE (`recorded/macro_by_profile.csv`, column `macro_db`, rows B and F; the manuscript prints 8.4 and 15.8 dB).
  RG-BRN with TGn-B weights is ahead of LS on all six profiles at 0 dB and at 5 dB (`recorded/nmse_by_snr_with_ci.csv`).
* The A-F macro difference of the profile-blind class is 1.3454 dB unrounded (`macro_db` of `lmmse_pooled` minus `rgbrn_mixed`, scope A-F); the manuscript prints 1.35 dB (1.3 dB at one decimal). Differences are computed from the unrounded values and rounded once.
* LS, the openwifi L-LTF smoother and a mixed-fitted PCA projection are scored on the same pairs for reference (A-F macro -11.92 / -16.00 / -16.67 dB).

Every number below is read from the tracked files in [`recorded/`](recorded/) (`macro_by_profile.csv`, `class_comparison.csv`, `nmse_by_snr_with_ci.csv`, `summary.json`).
Recorded run: 2026-11-25 (research workstation, CPU only); reproduced from this repository by the check at the end.

## Results (NMSE dB; lower is better)

Macro NMSE per profile (equal-SNR mean of the nine per-SNR linear means, then dB) [`recorded/macro_by_profile.csv`, column `macro_db`]:

| method | A | B | C | D | E | F | A-F | B-F |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| LS | -11.85 | -11.86 | -11.90 | -11.94 | -11.99 | -11.99 | -11.92 | -11.93 |
| openwifi L-LTF smoother | -16.23 | -16.32 | -16.30 | -16.28 | -16.05 | -14.98 | -16.00 | -15.95 |
| PCA, mixed-fitted (rank 16) | -16.86 | -16.91 | -16.83 | -16.92 | -16.81 | -15.81 | -16.67 | -16.63 |
| LMMSE zero-shot (TGn-B-fitted) | -23.13 | -22.72 | -17.30 | -13.13 | -8.98 | -6.92 | -11.68 | -10.94 |
| LMMSE pooled (profile-blind) | -19.36 | -19.63 | -19.45 | -19.38 | -18.32 | -16.53 | -18.62 | -18.49 |
| RG-BRN TGn-B-trained, zero-shot | -23.17 | -22.56 | -19.61 | -17.66 | -15.53 | -14.17 | -17.58 | -16.99 |
| RG-BRN mixed A-F trained | -24.55 | -21.58 | -20.64 | -19.79 | -18.67 | -17.62 | -19.97 | -19.44 |

A-F macro with 95 % interval [`macro_ci_low`, `macro_ci_high`]: LMMSE zero-shot -11.68 [-11.74, -11.63]; RG-BRN zero-shot -17.58 [-17.64, -17.52]; LMMSE pooled -18.62 [-18.70, -18.56];
RG-BRN mixed -19.97 [-20.03, -19.92].

High-SNR (>= 25 dB) macro [column `high25_db`]:

| method | A | B | C | D | E | F | A-F | B-F |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| LS | -32.43 | -33.17 | -33.22 | -33.33 | -33.41 | -33.38 | -33.14 | -33.30 |
| openwifi L-LTF smoother | -33.74 | -36.01 | -35.12 | -32.97 | -25.98 | -20.29 | -26.52 | -25.87 |
| PCA, mixed-fitted (rank 16) | -35.56 | -36.48 | -35.97 | -35.03 | -28.86 | -21.87 | -28.30 | -27.65 |
| LMMSE zero-shot | -37.41 | -39.93 | -26.56 | -18.65 | -12.26 | -9.66 | -15.14 | -14.35 |
| LMMSE pooled | -34.84 | -36.23 | -36.28 | -36.45 | -36.50 | -35.66 | -35.95 | -36.22 |
| RG-BRN zero-shot | -34.01 | -35.27 | -33.30 | -31.10 | -28.14 | -25.93 | -29.98 | -29.49 |
| RG-BRN mixed | -33.90 | -34.92 | -34.54 | -34.22 | -33.90 | -32.40 | -33.90 | -33.90 |

### Class comparison (RG-BRN minus LMMSE, dB, paired 95 % bootstrap interval; negative = RG-BRN ahead) [`recorded/class_comparison.csv`]

Profile-blind class (RG-BRN mixed against LMMSE pooled):

| scope | macro RG-BRN / LMMSE | difference | SNR >= 25 dB RG-BRN / LMMSE | difference |
|---|---|---|---|---|
| A | -24.55 / -19.36 | -5.19 [-5.39, -4.98] | -33.90 / -34.84 | +0.94 [+0.53, +1.38] |
| B | -21.58 / -19.63 | -1.95 [-2.09, -1.83] | -34.92 / -36.23 | +1.31 [+1.24, +1.38] |
| C | -20.64 / -19.45 | -1.19 [-1.29, -1.11] | -34.54 / -36.28 | +1.74 [+1.67, +1.82] |
| D | -19.79 / -19.38 | -0.42 [-0.56, -0.29] | -34.22 / -36.45 | +2.23 [+2.13, +2.34] |
| E | -18.67 / -18.32 | -0.36 [-0.51, -0.22] | -33.90 / -36.50 | +2.59 [+2.46, +2.73] |
| F | -17.62 / -16.53 | -1.10 [-1.22, -0.97] | -32.40 / -35.66 | +3.27 [+3.14, +3.41] |
| **A-F** | **-19.97 / -18.62** | **-1.35 [-1.40, -1.29]** | -33.90 / -35.95 | +2.05 [+1.99, +2.11] |
| B-F | -19.44 / -18.49 | -0.95 [-1.00, -0.89] | -33.90 / -36.22 | +2.31 [+2.26, +2.37] |

Zero-shot class (RG-BRN TGn-B-trained against LMMSE TGn-B-fitted):

| scope | macro RG-BRN / LMMSE | difference | SNR >= 25 dB RG-BRN / LMMSE | difference |
|---|---|---|---|---|
| A | -23.17 / -23.13 | -0.04 [-0.16, +0.07] (tie) | -34.01 / -37.41 | +3.40 [+3.27, +3.55] |
| B | -22.56 / -22.72 | +0.16 [+0.03, +0.29] | -35.27 / -39.93 | +4.65 [+4.55, +4.77] |
| C | -19.61 / -17.30 | -2.32 [-2.51, -2.14] | -33.30 / -26.56 | -6.74 [-7.10, -6.38] |
| D | -17.66 / -13.13 | -4.53 [-4.66, -4.38] | -31.10 / -18.65 | -12.46 [-12.79, -12.13] |
| E | -15.53 / -8.98 | -6.55 [-6.67, -6.43] | -28.14 / -12.26 | -15.88 [-16.14, -15.61] |
| F | -14.17 / -6.92 | -7.25 [-7.36, -7.15] | -25.93 / -9.66 | -16.27 [-16.44, -16.08] |
| **A-F** | **-17.58 / -11.68** | **-5.90 [-5.96, -5.83]** | -29.98 / -15.14 | -14.84 [-14.98, -14.69] |
| B-F | -16.99 / -10.94 | -6.05 [-6.11, -5.99] | -29.49 / -14.35 | -15.13 [-15.26, -15.00] |

A-F per SNR (rows `band = snr_*` of `class_comparison.csv`), RG-BRN minus LMMSE: profile-blind 0 dB -1.42, 5 dB -1.53, 10 dB -1.36, 15 dB -0.84, 20 dB +0.29, 25 dB +1.64, 30 dB +2.48,
35 dB +2.85, 40 dB +3.02; zero-shot -2.51, -4.40, -6.99, -9.51, -11.85, -13.39, -15.29, -16.92, -17.67 (RG-BRN ahead at every SNR point).

Why the zero-shot covariance estimator falls behind: the TGn-B training covariance is essentially rank 4 (99.88 % of the trace in the top four eigenvalues,
`recorded/summary.json` -> `selection.lmmse_zs.cov_energy_fraction.top4`), so on the long-delay profiles the fixed projection removes delay content that the channel
does have; on C-F it is worse than LS at SNR >= 25 dB (-26.56 / -18.65 / -12.26 / -9.66 dB against LS -33.22 / -33.33 / -33.41 / -33.38 dB).

## What was scored

All scoring is on the single A-F test set that the RG-BRN evaluation used (`work/tgn_af/data/mixed/test`, 13,824 pairs = 6 profiles x 9 SNR x 256; every pair is a distinct channel).
RG-BRN rows use the retained per-sample errors (columns `RG-BRN-TGnB:linear_nmse` and `RG-BRN-MixedAF:linear_nmse` of
[`../tgn_af/eval/af_test/per_sample_errors.csv`](../tgn_af/eval/af_test/per_sample_errors.csv), aligned by `sample_id`). Every other estimator is computed here from the two L-LTF observations;
fitting uses the training split only and every hyper-parameter is chosen on the validation split only; the test split is only scored.

| id | what it knows at inference | fitted on / selected on |
|---|---|---|
| `ls` | two observations | nothing (sanity row; per-sample identical to the retained LS) |
| `openwifi_lltf` | two observations, fixed 3-tone smoother | nothing; `predict_openwifi_lltf` of `3_simulation/baselines/evaluate_openwifi_nominal.py`, the function behind the TGn-B openwifi column |
| `pca_mixed` | two observations; rank-r PCA projection | eigenbasis of the mixed A-F training covariance; rank 16 chosen on mixed validation (grid 2..52) |
| `lmmse_zs` | two observations + per-packet noise estimate from the pair; TGn-B covariance | TGn-B training set (54,000 pairs, release asset `data_tgnb_v3`); phase-aligned noise estimator, scale 1.0 (TGn-B validation); applied zero-shot to A-F |
| `lmmse_pooled` | as above but ONE covariance for all profiles | pooled mean / covariance of the reference channel on the mixed A-F training set (54,000 pairs); phase-aligned noise estimator, scale 1.0 (mixed validation, 6,912 pairs) |
| `rgbrn_zs` | two observations; TGn-B-trained weights | retained (`../tgn_af/`) |
| `rgbrn_mixed` | two observations; one mixed-A-F-trained weight set | retained (`../tgn_af/`) |

Metric: per-sample NMSE on the 52 active tones; per-SNR value = 10 log10(linear mean over the 256 pairs); profile macro = 10 log10(mean of the nine per-SNR linear means); **A-F macro = the same construction on
the pooled 13,824 pairs, which equals 10 log10 of the mean of the six per-profile linear macros** (the definition that gives -17.58 / -19.97 dB); B-F = the 11,520 pairs of B-F; high-SNR = mean of the four linear per-SNR
values at 25, 30, 35, 40 dB, then dB. Bootstrap: 1,000 resamples, seed 20261009, 256 pairs resampled with replacement inside each (profile, SNR) cell, common resample indices for all estimators so that every difference is paired;
intervals are the 2.5 / 97.5 percentiles and describe test-channel sampling only.

Checks asserted by the script (all pass in the re-run): the per-profile train / validation / test `sample_id` sets equal the profile slices of the mixed splits; LS reproduces the retained per-sample LS NMSE; the A-F macros of
LS / RG-BRN TGn-B / RG-BRN mixed reproduce -11.921065 / -17.580896 / -19.970233 dB to 1e-9, and each per-profile macro of these three equals
[`../tgn_af/eval/af_test_analysis/table_model_macro.csv`](../tgn_af/eval/af_test_analysis/table_model_macro.csv) to 1e-9; the TGn-B-fitted LMMSE on the TGn-B test split gives
-22.754388 dB with the selected hyper-parameters of the recorded run (`recorded/summary.json` -> `reproduction_checks`).

## Files

| File | Purpose |
|---|---|
| `af_baselines.py` | the experiment: fits the estimators, scores the A-F test set, bootstrap, writes the three CSV files and `summary.json` (and `run.log`) into `--out` |
| `compare_recorded.py` | compares a fresh output directory with `recorded/` (all numeric cells, text cells and row sets); prints the largest absolute deviation |
| `recorded/macro_by_profile.csv` | per scope (A..F, A-F, B-F) and method: macro and high-SNR NMSE with bootstrap intervals, differences to both RG-BRN rows with intervals |
| `recorded/nmse_by_snr_with_ci.csv` | per scope, method and SNR point: NMSE with bootstrap interval |
| `recorded/class_comparison.csv` | RG-BRN minus LMMSE per scope for the two classes (macro, high-SNR, every SNR), paired interval and who is ahead |
| `recorded/summary.json` | per-profile / A-F / B-F macros, selected hyper-parameters and covariance spectra, reproduction checks, SHA-256 of the input files of the recorded run (`<WS>/...` = research workspace, original unscrubbed files) |

## Inputs

| Input | Source | Release asset (`release/assets.json`) |
|---|---|---|
| TGn-B training / validation / test sets (`work/data/{train,val,test}/dataset.npz`) | fit of the zero-shot LMMSE and its reproduction check | `data_tgnb_v3` |
| A-F mixed training / validation / test sets (`work/tgn_af/data/mixed/*/dataset.npz`) | fit of the pooled LMMSE and the PCA denoiser; the scored test set | `tgn_af_data_mixed` |
| A-F per-profile sets (`work/tgn_af/data/per_profile/TGn-X/*/dataset.npz`) | only the `sample_id` consistency check against the mixed splits | `tgn_af_data_per_profile` |
| retained per-sample RG-BRN errors | tracked: `../tgn_af/eval/af_test/per_sample_errors.csv`, `../tgn_af/eval/af_test_analysis/table_model_macro.csv` | none (the asset `tgn_af_eval_predictions` is not read) |
| estimator code | tracked: `3_simulation/paper_experiments/{data,baselines,metrics}.py`, `3_simulation/baselines/evaluate_openwifi_nominal.py` | none |

The three data assets are listed in `release/ASSETS.md`; extract them with

```powershell
python -B tools/fetch_assets.py --extract --only data_tgnb_v3,tgn_af_data_mixed,tgn_af_data_per_profile [--local <dir with the archives>] [--dest <dir>]
```

(default destination: the repository root, below `work/`; with `--dest <dir>` pass `--assets-root <dir>` or `$env:RGBRN_ASSET_ROOT = '<dir>'` to the script). The script finds the repository
through `tools/repo_root.py`; there is no workstation path in it. Python 3.12, NumPy and pandas (`requirements.txt`); no GPU, no MATLAB, no Vivado.

## Reproduce

```powershell
# from the repository root
python -B 6_experiments/af_baselines/af_baselines.py                       # writes work/af_baselines/ (new directory; refuses to overwrite files)
python -B 6_experiments/af_baselines/af_baselines.py --out <new dir> --assets-root <dir>   # other locations
python -B 6_experiments/af_baselines/compare_recorded.py --fresh work/af_baselines         # max deviation against recorded/, exit 0 when <= 1e-9
```

Expected runtime: about 20 s inside the script and 25-30 s wall on 4 CPU threads (the script sets 4 threads); memory peak below 1 GB. Outputs: `macro_by_profile.csv`, `nmse_by_snr_with_ci.csv`,
`class_comparison.csv`, `summary.json`, `run.log` (the log prints the markdown tables of the results; `*.log` is git-ignored). Existing output files are never overwritten and `recorded/` is refused as `--out`.

## Reproduction check (executed in the integration of this folder)

Command (cwd = repository root; the three assets extracted with `fetch_assets.py --extract --dest` from the staged release archives, `--assets-root` pointing at that directory):

```powershell
python -B 6_experiments/af_baselines/af_baselines.py --out <scratch>/run --assets-root <extracted assets>
python -B 6_experiments/af_baselines/compare_recorded.py --fresh <scratch>/run
```

Result (two independent executions): script time 17.5 s and 21.7 s (25.8 s and 27.3 s wall including interpreter start-up, the second measured with a 694 MB sampled working-set peak), Python 3.12.14,
NumPy 2.5.2, 4 threads. `compare_recorded.py` compared 4,794 numeric values (every numeric cell of the three CSV files plus the result leaves of `summary.json`):
**maximum absolute deviation 0.0 dB (limit 1e-9 dB); the three CSV files are byte-identical to the recorded ones; verdict PASS.** The release-asset copies of the data sets are scrubbed copies of the research files
(their file hashes differ from `recorded/summary.json` -> `input_sha256`), and the results are identical, so the outputs are unaffected by the scrub.

## Not verified / scope

* RG-BRN is scored with one training seed per weight set (the retained seed-11 checkpoints, the first of three final-stage seeds; over seeds 11-13 the A-F macro standard deviation is 0.044 dB for the TGn-B weights and 0.005 dB for the mixture weights, [`../seeds/`](../seeds/README.md)); the intervals are test-channel sampling intervals and do not contain training-seed variance.
* The covariance estimators use the same 52-tone receiver-domain data; no fixed-point arithmetic, latency, resource or power figure of the pooled or zero-shot LMMSE was evaluated, so the comparison is an accuracy comparison,
  not a hardware-cost comparison.
* The datasets are approximate receiver-domain data (`docs/REPRODUCIBILITY_NOTES.md`, claim boundary 9); the conclusions hold for these six profiles and this receiver front end.
* Hyper-parameters (noise estimator and scale, PCA rank) were selected on validation splits with the grids in the script; there was no per-profile or per-SNR tuning on the test split.
* The openwifi row is the floating-point algorithm of the retained comparison (no native quantisation or arithmetic).
* The macro of the zero-shot comparison on B (the training profile) favours the covariance estimator by 0.16 dB, and at SNR >= 25 dB the covariance estimators lead on A and B (zero-shot class) and on every profile
  (profile-blind class); the claim is the A-F macro result of each class and the ranking in macro NMSE, not a high-SNR advantage.
* Peak memory was sampled (200 ms polling), not profiled; the run was done on one machine (Windows, Python 3.12.14, NumPy 2.5.2); other library versions are not claimed to give byte-identical files.
