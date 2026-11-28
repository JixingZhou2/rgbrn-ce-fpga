# Dense real-valued networks on the LS average, trained on the RG-BRN data

Paper claim supported: **Table II, rows "Dense, 1 layer" and "Dense, 2 layers", the corresponding sentence of Sec. VI-B and the introduction.** Two dense networks whose input is the LS average (one 52-unit or two 104-unit hidden layers, sized as in the LSDNN of Haq et al.) are trained from scratch with the data, loss and
recipe of the single-stage RG-BRN retrainings of [`../ablation/`](../ablation/README.md) and scored on the same test sets. The experiment was **pre-registered**: [`PROTOCOL.md`](PROTOCOL.md) fixes variants, recipe, evaluation and reporting rule; it was written before the first training run
(file times, checked by a second script of the campaign, `recorded/verify/verify_report.json`); no variant, recipe, evaluation or reporting rule changed afterwards, and its only amendment (2026-11-26) concerns this public copy. These are baselines of this work, adapted to this data (input normalisation, SNR mix, epochs differ from the cited design; PROTOCOL.md Sec. 4), not a reproduction of published results.

The folder name, the run ids (`lsdnn1`, `lsdnn2`) and the protocol keep the campaign's working name "LS-DNN"; the recorded files are bound by hash and are not renamed.

| Id | Name in Table II | Layers (all with bias) | Parameters | Real MACs per estimate | FP32 storage |
|---|---|---|---:|---:|---:|
| A `lsdnn1` | Dense, 1 layer | 104 - ReLU(52) - linear 104 | 10,972 | 10,816 | 43,888 B (42.86 KiB) |
| B `lsdnn2` | Dense, 2 layers | 104 - ReLU(104) - ReLU(104) - linear 104 | 32,760 | 32,448 | 131,040 B (128.0 KiB) |

Input: the normalised average of the two L-LTF LS observations on the 52 active tones (104 real values); output: the estimate itself (no residual connection, gate or SNR input). RG-BRN for scale: 179,544 parameters, 62,816 B packed, 11,010,048 binary products and 124,160 real MACs per estimate
(binary products and real MACs are different units). Cost figures of A and B are operation and storage counts; no fixed-point or FPGA version of them exists.

## Results [`recorded/mlp_baseline_results.csv`, `recorded/all_runs_values.csv`]

NMSE in dB, lower is better; means of the dB values over seeds 1, 2, 3 for A, B and the 1-bit single-stage reference (`bin_pc`); V3 is the deployed three-stage checkpoint. "Macro" as in Table I; "60 degrees" = common-phase stress of the second L-LTF symbol; "A-F" = zero-shot TGn A-F macro.

| Item | A | B | 1-bit single stage | deployed V3 | LS |
|---|---:|---:|---:|---:|---:|
| TGn-B macro | -22.018 | -22.542 | -22.859 | -22.566 | -11.906 |
| 0 dB | -14.396 | -14.947 | -15.424 | -15.269 | -4.013 |
| 5 dB | -19.404 | -20.005 | -19.861 | -19.537 | -9.010 |
| 10 dB | -24.109 | -24.693 | -24.019 | -23.455 | -14.049 |
| 15 dB | -28.003 | -28.478 | -27.691 | -26.717 | -19.037 |
| 20 dB | -30.036 | -30.101 | -30.559 | -29.342 | -24.057 |
| 25 dB | -31.542 | -31.479 | -32.927 | -32.049 | -28.952 |
| 30 dB | -33.793 | -33.834 | -35.456 | -34.937 | -33.708 |
| 35 dB | -34.231 | -34.136 | -38.090 | -38.042 | -38.080 |
| 40 dB | -31.047 | -30.877 | -40.079 | -40.557 | -41.631 |
| 25-40 dB | -32.436 | -32.351 | -35.817 | -35.266 | -33.181 |
| 60 degrees, macro | -20.666 | -21.162 | -21.413 | -21.248 | -10.630 |
| A-F zero-shot macro | -10.227 | -10.174 | -15.764 | -17.581 | -11.921 |

Sample standard deviation over seeds (A / B): TGn-B macro 0.013 / 0.045 dB, 40 dB 0.179 / 0.112 dB, 60 degrees 0.012 / 0.036 dB, A-F macro 0.032 / 0.033 dB (`check_lsdnn.py`).

What the manuscript takes from this: A and B trail the 1-bit-body network of the same recipe by **0.84 and 0.32 dB** in TGn-B macro NMSE, by **9.0 and 9.2 dB at 40 dB** (printed "at least 9 dB") and by **5.5 and 5.6 dB** zero-shot on A-F (printed "at least 5.5 dB"), where both fall **behind LS**;
from 10 dB upward the A-F NMSE of every seed stays within **0.2 dB of -10.4 dB** (largest distance 0.196 dB, `recorded/af_per_snr.csv`, written by `check_independent.py` after the campaign and checked by `check_lsdnn.py`).

Also recorded, as the protocol's reporting rule requires: **the dense networks are better than RG-BRN at some SNR points.** B has a lower NMSE than the 1-bit single-stage mean at 5, 10 and 15 dB (by 0.14, 0.67 and 0.79 dB), A at 10 and 15 dB (by 0.09 and 0.31 dB);
against the deployed V3, B is better at 5 to 20 dB (0.47 to 1.76 dB) and A at 10 to 20 dB. B is 0.02 dB behind V3 in TGn-B macro NMSE. All per-metric differences: `recorded/differences_vs_comparators.csv`.

## Boundary of the claim

* One pair of layer sizes, adapted as listed in PROTOCOL.md Sec. 4: per-sample RMS input scaling, TGn-B receiver-domain data with 0-40 dB training SNR, 80 epochs. No tuning of learning rate, batch size or epochs for these networks.
* Best epochs are 78 to 80 (`recorded/mlp_baseline_results.csv`): validation NMSE was still improving slowly at the end of the budget; a longer budget was not tested.
* The 60-degree stress is a constant rotation of the second L-LTF observation, not a CFO simulation. Three seeds; NMSE only, no PER.
* Not trained: the low-complexity LSDNN of the second source, the residual MLP of `paper_experiments/models.py`, and the estimator of Sharma et al.

## Commands (repository root)

The scripts that read datasets (all below except `check_lsdnn.py`) accept only the research files or the assets `data_tgnb_v3` /
`tgn_af_data_mixed` (file SHA-256); datasets regenerated by stage 1 are refused (their file hashes differ, also when their array
digests match `1_dataset_generation/reference_hashes.json`).

Checks without a GPU:

```powershell
python -B 6_experiments/lsdnn_baseline/check_lsdnn.py              # standard library, about 1 s
python -B tools/fetch_assets.py --extract --only data_tgnb_v3
python -B tools/fetch_assets.py --extract --only tgn_af_data_mixed
python -B 6_experiments/lsdnn_baseline/check_independent.py        # NumPy re-scoring of the six shipped checkpoints on TGn-B test and A-F, seconds
```

Repeat the experiment (CUDA GPU; outputs below `work/lsdnn_baseline/`, git-ignored):

```powershell
python -B 6_experiments/lsdnn_baseline/train_mlp.py --preflight    # data, source and parameter-count checks
python -B 6_experiments/lsdnn_baseline/train_mlp.py --queue        # A s1, B s1, A s2, B s2, A s3, B s3
python -B 6_experiments/lsdnn_baseline/eval_mlp.py                 # harness checks, then work/lsdnn_baseline/results
python -B 6_experiments/lsdnn_baseline/eval_mlp.py --source recorded --out work/lsdnn_baseline/results_recorded   # the shipped checkpoints
```

Recorded cost (Quadro RTX 8000, shared machine; PROTOCOL.md environment Python 3.12.14, torch 2.14.0+cu130, NumPy 2.5.2): training queue 12.4 min, one run 113.5-118.9 s of epoch time, evaluation 84 s; about 1.6 GB of host RAM per training job. No run was interrupted, resumed or repeated.
On a CPU, `eval_mlp.py --source recorded --device cpu` took 494 s in the repository check of 2026-11-26 (two BLAS threads), 412 s of it in the check of the deployed network.

## Checks recorded by the campaign

`recorded/pipeline_check.csv` / `check.json` (16 harness checks, all passed): the re-scored deployed V3 TGn-B macro differs by 1.6e-7 dB from -22.565856 dB; on A-F the per-sample linear NMSE of LS and V3 differ from the tracked table of [`../tgn_af/`](../tgn_af/README.md) by 1.0e-16;
for each checkpoint the 0-degree stress value equals the test macro and the checkpoint hash at evaluation equals the one written at the end of training. `recorded/independent_check.csv`: a NumPy-only recomputation of 66 values (largest difference 6.5e-7 dB).
`recorded/verify/verify_report.json` is the report of an additional verification script of the campaign (not shipped, its per-value comparison tables are large).

## Files

| File | Content |
|---|---|
| `PROTOCOL.md` | the pre-registered protocol. In this public copy the workstation path is replaced by `<WS>` and the reading notes of Sec. 2 are reworded (dated amendment at its end), the rest is verbatim; its SHA-256 therefore differs from `protocol_sha256` of `recorded/check.json`. Sec. 2 holds the notes of the reading of the cited works before training: the reference keys named there belong to the manuscript's bibliography (not part of this repository), the protocol fixes its own choices in Sec. 3-5, and the notes describe that reading only |
| `mlp_model.py` | the two networks (unchanged) |
| `train_mlp.py`, `eval_mlp.py`, `check_independent.py`, `lsdnn_common.py` | runner, evaluation, NumPy re-scoring, locations and data hashes |
| `check_lsdnn.py` | CPU check of the recorded files and of the printed numbers |
| `recorded/*.csv`, `check.json`, `preflight.json`, `recipe_diff.json` | the result files of the campaign (the 12 CSV files that `check.json` hashes are byte-identical to the evaluation outputs); `af_per_snr.csv` was added after the campaign from the shipped checkpoints and the research copy of the A-F test set |
| `recorded/runs/<run>/` | `job_meta.json`, `train/summary.json`, `run_config.json`, `model_config.json` |
| `recorded/checkpoints/<run>/model.pt`, `provenance.json` | exact tensor copies of the six selected checkpoints (46 KB and 134 KB each; the run record with workstation paths is omitted), with source and copy SHA-256 |
| `RECORDED.sha256` | SHA-256 of every file below `recorded/` |

Not shipped: `last.pt`, `data_identity.npz`, per-epoch `history.json` (the curves are in `recorded/training_curves.csv`) and the logs.

## Differences to the scripts of the campaign

Repository locations instead of workstation paths (`lsdnn_common.py`); a dataset is accepted with the SHA-256 of the research copy or of the release-asset copy; `--device` options; `eval_mlp.py` can read the shipped checkpoints (`--source recorded`), takes the comparator values from `../ablation/recorded` and
`../ablation_af/recorded`, records the dataset-metadata protocol check as skipped when the generation sources are not in the checkout, and uses a wider tolerance on the per-sample check of the deployed network on a CPU. Model, training loop, metric and prediction functions are unchanged.

## Verification done for this folder, and not verified

* Run for this folder: `check_lsdnn.py` (pass); `check_independent.py` on the shipped checkpoint copies, with the research copies of the two test files and again with the release-asset datasets (66 values, largest difference 6.5e-7 dB); `eval_mlp.py --source recorded --device cpu` (dB columns within 2.4e-3 dB of the GPU record).
* Not run: training and `eval_mlp.py` on a GPU.
