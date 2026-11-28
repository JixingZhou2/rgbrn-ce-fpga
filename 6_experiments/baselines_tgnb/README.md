# Realizable estimators on the TGn-B test set: smoother, DFT, PCA, learned linear map and an estimated-covariance LMMSE next to RG-BRN

Paper claim supported (protocol of Sec. VI-A; Sec. VI-B, Table I, Fig. 6): on the 13,824-pair TGn-B test set RG-BRN (macro NMSE **-22.57 dB**) is lower than the four other tuned or fitted estimators of Table I that use only the two
L-LTF observations and fixed processing: the validation-tuned smoother by 3.18 dB, the DFT denoiser by 2.84 dB, the rank-4 PCA denoiser by 0.96 dB and the learned linear map by 0.52 dB, and it is 10.66 dB below
LS (-11.91 dB) and 6.23 dB below the openwifi L-LTF smoother (-16.34 dB). An LMMSE built from training-split statistics (channel mean and 52 x 52 covariance of the training targets, per-packet
noise variance estimated from the two L-LTF symbols themselves) reaches -22.75 dB: RG-BRN is within 0.19 dB of it over 0:5:40 dB (paired interval 0.10-0.26 dB) and within 0.12 dB over 0-20 dB, and 0.18 dB lower at 0 dB.

Every number below is read from a file of this folder (the file is named next to it); `claim_numbers.py` prints them from the recorded tables.

## 1. What is tracked here

| Path | Content |
|---|---|
| `tgnb_practical_baselines.py` | the experiment: fits on the train split, selects every hyper-parameter on the validation split, scores the test split, bootstrap confidence intervals, writes the five result files |
| `compare_to_recorded.py` | the reproduction check: compares a re-run directory with `recorded/` (tolerance 1e-9 dB) |
| `claim_numbers.py` | prints the numbers quoted in this README from `recorded/` (or from a re-run with `--dir`) |
| `recorded/macro_summary_practical_baselines.csv` | per estimator: macro NMSE with 95 % bootstrap interval, high-SNR (>= 25 dB) macro, gain over LS, paired difference to RG-BRN with its interval, what the estimator knows, selected hyper-parameters |
| `recorded/nmse_by_snr_practical_baselines.csv` | NMSE per SNR level and estimator with 95 % intervals (10 estimators x 9 SNR levels) |
| `recorded/retained_reference_methods.csv` | macro and per-SNR values of LS, openwifi L-LTF smoother and RG-BRN V3 of the paper data (`7_paper_results/data/nmse_by_snr.csv`), copied, not recomputed |
| `recorded/selection_and_diagnostics.json` | every validation search, training-covariance spectrum, ratio of estimated to injected noise variance per SNR |
| `recorded/run_info.json` | split sizes, SNR levels, bootstrap size and seed |
| `recorded/v3_test_per_sample_nmse.csv` | per-sample NMSE of LS and of RG-BRN V3 on the 13,824 test pairs (columns `split, sample_id, snr_db, ls:nmse, tgnb_adapted:nmse`), extracted from the per-sample errors of the recorded V3 evaluation; input of the RG-BRN row |

The recorded tables are the tables of the original run (2026-11-25, CPU, 41 s) restricted to the methods of this folder; the `source` column of `retained_reference_methods.csv` carries the scrub
placeholder `<ABS>` for the path of the table it was copied from.

## 2. The estimators and what each one knows at inference

| Method id (table) | Estimator | Uses at inference | Fitted on |
|---|---|---|---|
| `ls` | dual-L-LTF least squares (pair mean, known LTS sign) | the two noisy L-LTF observations | nothing |
| `ws_smooth` | frequency smoother, window renormalised at the band edges | two observations | span 7 (of 3/5/7) chosen on val |
| `ws_dft_taps0` | partial DFT, taps 0..L-1 (library baseline) | two observations | L = 16, ridge 1e-4 chosen on val |
| `dft_window` | DFT denoiser on a fixed circular tap window | two observations | 6 taps, window start -2 (taps -2..3), ridge 0.01 chosen on val (L in 4..32, start 0..-12, ridge grid) |
| `lowrank_pca` | projection on the leading eigenvectors of the training covariance | two observations; no noise estimate | rank 4 (of 2..24) chosen on val; mean and eigenbasis of `href` from train |
| `linear_wiener` | one fixed ridge-regularised linear map [h1, h2] -> `href` | two observations; no per-packet noise estimate | ridge 1e-6 chosen on val |
| `lmmse_est_cov_est_noise` | LMMSE with training mean/covariance and a per-packet noise variance estimated from the two L-LTF symbols (`noise_var_phasepc = (P - 2\|C\|)/(2K)`, P = sum(\|h1\|^2 + \|h2\|^2), C = sum(h1 conj h2)) | two observations; no SNR label, no true noise, no true covariance | mean and covariance of `href` from train; noise estimator (phase-compensated vs L2) and scale (0.25..4) chosen on val: phasepc, scale 1.0 |
| `lmmse_est_cov_est_noise_lowrank` | the same LMMSE restricted to the r dominant eigen-directions | as above | r = 24 chosen on val |
| `gate_dft_phasepc` | DFT estimate blended with LS by an estimated-SNR logistic gate | two observations | gate centre 15 dB, width 5 dB chosen on val |
| `rgbrn_v3` | RG-BRN V3 (deployed checkpoint) | two observations; blind SNR proxy inside the network | TGn-B train split, epoch chosen on val |

All estimators use the same information as RG-BRN, the two L-LTF observations, plus training-split statistics. No estimator sees the test labels, the SNR label, `href`, `cir` or the true noise
at inference. The LMMSE assumes a common channel in both symbols and independent equal-variance AWGN in the two symbols (`_covariance_lmmse` of `3_simulation/paper_experiments/baselines.py`).
The estimators are computed by the repository's own copy of the library modules (`3_simulation/paper_experiments/baselines.py`, `metrics.py`, `data.py`), imported unchanged.

## 3. Results (13,824 test pairs; dB; 95 % bootstrap interval)

Macro = 10 log10 of the equal-weight mean of the nine per-SNR linear means (0:5:40 dB, 1,536 test pairs each); high-SNR = the same over 25/30/35/40 dB
(`recorded/macro_summary_practical_baselines.csv`). "RG-BRN gain" = estimator macro minus RG-BRN macro (positive: RG-BRN is lower).
Table I of the manuscript prints LS, the openwifi smoother, the tuned smoother, the DFT denoiser, the PCA denoiser, the learned linear map, the covariance LMMSE and RG-BRN;
the partial-DFT, rank-24 LMMSE and DFT / LS gate rows below are recorded for completeness.

| Method | Macro NMSE | 95 % interval | High-SNR (>= 25 dB) | RG-BRN gain (paired interval) |
|---|---:|---|---:|---|
| LS (dual L-LTF) | -11.906 | [-11.928, -11.886] | -33.181 | +10.660 [10.58, 10.74] |
| Smoother, span 7 (val) | -19.383 | [-19.429, -19.338] | -30.484 | +3.183 [3.11, 3.24] |
| Partial DFT, taps 0..15 (library) | -14.051 | [-14.137, -13.957] | -17.199 | +8.515 |
| DFT denoiser, 6 taps, window -2..3 (val) | -19.724 | [-19.786, -19.653] | -25.364 | +2.842 [2.79, 2.89] |
| Low-rank PCA denoiser, rank 4 (val) | -21.601 | [-21.722, -21.459] | -28.444 | +0.964 [0.87, 1.06] |
| Learned linear map | -22.049 | [-22.165, -21.911] | -29.194 | +0.517 [0.43, 0.61] |
| LMMSE, train covariance + noise from the L-LTF pair | -22.754 | [-22.871, -22.609] | -39.866 | -0.189 [-0.26, -0.10] |
| same, rank 24 | -22.755 | [-22.871, -22.609] | -39.889 | -0.189 |
| DFT / LS gate | -15.709 | [-15.773, -15.649] | -33.082 | +6.856 |
| **RG-BRN V3 (deployed)** | **-22.566** | [-22.651, -22.483] | -35.266 | 0 |
| openwifi L-LTF smoother (`retained_reference_methods.csv`) | -16.336 | | | |

Per-SNR NMSE (dB; `recorded/nmse_by_snr_practical_baselines.csv`, intervals in the file):

| SNR (dB) | LS | smoother | DFT denoiser | PCA denoiser | learned linear map | covariance LMMSE | RG-BRN V3 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | -4.01 | -11.72 | -12.86 | -14.41 | -14.83 | -15.09 | -15.27 |
| 5 | -9.01 | -16.69 | -17.50 | -19.28 | -19.67 | -19.77 | -19.54 |
| 10 | -14.05 | -21.36 | -21.26 | -23.54 | -23.91 | -24.18 | -23.45 |
| 15 | -19.04 | -25.52 | -23.79 | -26.31 | -26.83 | -28.53 | -26.72 |
| 20 | -24.06 | -28.54 | -25.07 | -27.51 | -28.15 | -32.46 | -29.34 |
| 25 | -28.95 | -30.01 | -25.37 | -27.98 | -28.78 | -36.53 | -32.05 |
| 30 | -33.71 | -30.47 | -25.40 | -29.12 | -29.76 | -39.94 | -34.94 |
| 35 | -38.08 | -30.89 | -25.52 | -29.53 | -30.18 | -42.75 | -38.04 |
| 40 | -41.63 | -30.61 | -25.17 | -27.47 | -28.32 | -44.51 | -40.56 |

Reading of the tables:

1. RG-BRN is 3.18 dB (smoother), 2.84 dB (DFT denoiser), 0.96 dB (PCA denoiser) and 0.52 dB (learned linear map) lower than the other estimators at macro level. At 0 dB it is the lowest
   estimator of the table; at 20, 25 and 30 dB only the covariance LMMSE is lower. The fixed-subspace denoisers saturate at high SNR (DFT denoiser between -25.07 and -25.52 dB from 20 dB on),
   RG-BRN keeps improving to -40.56 dB at 40 dB.
2. The covariance LMMSE (training mean/covariance, noise from the L-LTF pair) is a strong realizable reference: macro -22.754 dB against -22.566 dB for RG-BRN (paired difference -0.189 dB, interval
   [-0.26, -0.10]). Over 0-20 dB the gap is 0.121 dB (`claim_numbers.py`: equal-weight mean of the five per-SNR linear means). RG-BRN is 0.18 dB lower than it at 0 dB; the LMMSE is lower from 5 dB
   upward (by 0.24 dB at 5 dB, 0.73 dB at 10 dB, 1.82 dB at 15 dB, 3.12 dB at 20 dB, 4.48 dB at 25 dB, 5.00 dB at 30 dB, 4.71 dB at 35 dB, 3.95 dB at 40 dB; differences of the unrounded per-SNR values, rounded once),
   and its high-SNR macro is -39.87 dB against -35.27 dB. All nine per-SNR values are in Table I of the manuscript and Fig. 6a draws the LMMSE curve.
3. The estimated noise variance tracks the injected one with one fixed factor: the ratio of the mean phase-compensated estimate to the injected time-domain variance is 0.00385-0.00393 from 0 to 30 dB
   and 0.00414 / 0.00475 at 35 / 40 dB (`selection_and_diagnostics.json`, `noise_estimate_vs_injected`); the scale selected on val is 1.0.
4. The training covariance is strongly low-rank: the top-4 eigenvalues carry 99.88 % of the trace, the top-8 99.993 % (`train_covariance`). The validation NMSE of the LMMSE is -22.604 dB at rank 24,
   -22.591 dB at rank 8, -22.545 dB at rank 6 and -21.913 dB at rank 4 (`lmmse_est_cov_est_noise_lowrank`, `validation_search`).
5. DFT taps 0..L-1 (window anchored at delay 0) gives -14.05 dB on the receiver-domain data because the receiver timing window puts channel energy at small negative delays; the shifted window
   (start -2) gives -19.72 dB. The DFT row of the comparison is therefore `dft_window`, not `ws_dft_taps0`.
6. Operation counts for context (derived arithmetic, not synthesised, no fixed-point study): the LMMSE in eigenbasis form needs one noise estimate from P and |C|, a projection onto r eigenvectors, r scalar
   weights lambda / (lambda + nu / 2) and a back-projection, 2 x r x 52 complex MACs: 2,496 for r = 24 and 832 for r = 8. RG-BRN needs 124,160 real MACs and 11,010,048 binary products per 64-tone estimate
   (`3_simulation/results/complexity_checkpoint_paper_model.json`).

## 4. Boundary of the claim

* Conditional on a valid modelled detection: the test pairs are the receiver-domain TGn-B data of `data_tgnb_v3` (approximate receiver front end, INT16 ADC, NumPy replay of the receiver), NMSE over the
  52 active tones. All estimators, RG-BRN included, are fitted on the same TGn-B train split and scored on the same test split, so they are in-distribution comparisons; none was evaluated on TGn A-F here
  (the covariance LMMSE on TGn A-F is in [`../af_baselines/`](../af_baselines/README.md)).
* The comparison is NMSE of the channel estimate. It makes no statement about packet error rate, hardware cost, latency or power of the estimators; the operation counts in point 6 are arithmetic, not
  an implementation, and the manuscript makes no hardware claim against the covariance LMMSE.
* Confidence intervals: 1,000 bootstrap resamples of the test observations inside each SNR level (seed 20261009; every observation is a distinct channel), common resample indices for all methods so that
  the paired interval to RG-BRN is paired.
* The RG-BRN row is the recorded per-sample NMSE of the V3 model (`recorded/v3_test_per_sample_nmse.csv`), not a new evaluation of the network by this script (see section 6 for the optional re-evaluation).

## 5. Inputs

| Input | Where | Release asset (`release/assets.json`) |
|---|---|---|
| TGn-B splits, 54,000 / 6,912 / 13,824 pairs | `work/data/{train,val,test}/dataset.npz` (or `--data-dir`, `$RGBRN_TGNB_DATA`) | `data_tgnb_v3` (`data_tgnb_v3.zip`, SHA-256 `1284226b6e4948fed45713f524fd8eed45c14fab5e9afe0498894c8f8b76783c`, 58.2 MiB, extracts to `work/data`) |
| RG-BRN V3 per-sample NMSE | `recorded/v3_test_per_sample_nmse.csv` (tracked) | none; regenerable from the shipped checkpoint `2_training/checkpoints/paper_model/model.pt` (section 6) |
| LS / openwifi / RG-BRN V3 per-SNR reference rows | `7_paper_results/data/nmse_by_snr.csv` (tracked; only the rows `ls`, `openwifi_lltf`, `tgnb_adapted` are read) | none |
| Estimator library | `3_simulation/paper_experiments/{baselines,metrics,data}.py` (tracked) | none |

Software: Python 3.11 or newer and NumPy only (tested with Python 3.12.14, NumPy 2.5.2, see `requirements-tested.txt`). No PyTorch, no GPU, no MATLAB, no Vivado, no board. Peak working set 735 MB in the measured run; `--threads` 1..4.

## 6. Commands

From the repository root (PowerShell):

```powershell
python -B tools\fetch_assets.py --extract --only data_tgnb_v3              # once: work\data\{train,val,test}\dataset.npz
python -B 6_experiments\baselines_tgnb\tgnb_practical_baselines.py --out work\baselines_tgnb
python -B 6_experiments\baselines_tgnb\compare_to_recorded.py --run work\baselines_tgnb
python -B 6_experiments\baselines_tgnb\claim_numbers.py --dir work\baselines_tgnb
```

Runtime about 45-55 s on a CPU with 2-4 threads; outputs `nmse_by_snr_practical_baselines.csv`, `macro_summary_practical_baselines.csv`, `retained_reference_methods.csv`,
`selection_and_diagnostics.json`, `run_info.json` (same names as in `recorded/`). The script refuses an `--out` directory that already holds one of these files and never writes into `recorded/`.
`compare_to_recorded.py` exits 0 only if every number is within `--tol-db` (default 1e-9 dB).

Optional: re-evaluate the RG-BRN row from the shipped checkpoint instead of the recorded per-sample errors (about 85 s on a CPU with 2 threads, then the 50 s run):

```powershell
python -B 3_simulation\run_eval.py --data work\data\test\dataset.npz --method-name tgnb_adapted --out work\ce_evaluation --threads 2 --bootstrap 0 --no-plots
python -B 6_experiments\baselines_tgnb\tgnb_practical_baselines.py --v3-errors work\ce_evaluation\per_sample_errors.csv --out work\baselines_tgnb_fresh_v3
python -B 6_experiments\baselines_tgnb\compare_to_recorded.py --run work\baselines_tgnb_fresh_v3 --tol-db 1e-3
```

## 7. Reproduction check

Executed from the repository copy (cwd = repository root) on the real test asset (`data_tgnb_v3` extracted from the staged archive with `tools/fetch_assets.py --extract`, SHA-256 verified), CPU, 2 threads:

```powershell
python -B 6_experiments\baselines_tgnb\tgnb_practical_baselines.py --data-dir <extracted work\data> --out <new dir>
python -B 6_experiments\baselines_tgnb\compare_to_recorded.py --run <new dir>
```

| Run | Wall time | Largest deviation from `recorded/` | Verdict |
|---|---:|---|---|
| final script, 2 threads | 51.1 s (script-reported 49.9 s) | 1.3e-12 dB (macro and per-SNR CSV, intervals included); selection JSON: 0 | PASS (tolerance 1e-9 dB) |
| 4 threads (first run) | 48.1 s | 1.8e-10 dB | PASS (tolerance 1e-9 dB) |
| RG-BRN row from a fresh CPU evaluation of `paper_model/model.pt` (`run_eval.py`, 83 s) instead of the recorded per-sample errors | 83 s for the evaluation, then a run of about 50 s | RG-BRN macro differs by 2.7e-6 dB; largest table entry 2.2e-4 dB (bootstrap intervals of the RG-BRN row); all other rows 0 | PASS at tolerance 1e-3 dB (per-sample linear NMSE differs by at most 2.9e-5) |

The 10 macro values, the 90 per-SNR values with intervals, the three reference rows, all 1,368 numbers of the selection / diagnostics file and the run information equal the recorded ones. In addition
`python -B 3_simulation\baselines\check_macro_nmse.py --data <test dataset.npz>` recomputes LS -11.906135 dB and the openwifi L-LTF smoother -16.336392 dB from the data (difference 0 to six decimals of
`3_simulation/baselines/expected_macro_nmse.json`).

## 8. Not verified

* Bit-exact hardware or fixed-point behaviour of any estimator here, and any complexity beyond the arithmetic count of point 6 (no synthesis, no word-length study).
* Behaviour under CFO, other delay profiles (TGn A, C-F) or non-static channels; all estimators are fitted and scored on TGn-B only.
* Only the grids of the final run are shipped (all in the script and, with their validation scores, in `selection_and_diagnostics.json`); earlier development passes are not part of the record.
* The recorded RG-BRN per-sample errors come from the original evaluation of the V3 model; the optional re-evaluation above reproduces them to 2.9e-5 in linear NMSE (CPU against the original run),
  not bit for bit.
* A run on another NumPy / BLAS build may deviate from `recorded/` by more than 1e-9 dB in the last digits (the check above used NumPy 2.5.2 on Windows x64).
