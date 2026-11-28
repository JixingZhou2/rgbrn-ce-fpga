# PROTOCOL: small real-valued LS-augmented DNN baseline on the RG-BRN data

Written 2026-11-26 02:31 (UTC-05:00), before any training. No training or evaluation had been run in this
directory when this text was fixed. Later changes are appended as dated amendments at the end, before the run they
affect; the text above the amendment section is not edited.

## 1. Question

How does a small real-valued learned estimator of the FPGA literature (the LS-augmented DNN of Haq et al. for
IEEE 802.11p preambles), retrained on the same data and with the same recipe as the single-stage RG-BRN
retrainings, compare on the same test sets?

## 2. Source of the topology

Read on 2026-11-26 from the arXiv author copies, through the HTML renderings and a text-extraction tool
(arxiv.org/html and, for the first work, also ar5iv). The IEEE publisher versions were not read.

| Key in `TCAS1_NEW/paper/refs.bib` | Author copy |
|---|---|
| `haq2023lsdnn` (IEEE TVLSI 31(7), 2023) | arXiv:2209.02213v2 |
| `haq2024lclsdnn` (VLSID 2024) | arXiv:2311.08689v1 |

Content of arXiv:2209.02213v2 (paraphrased; Sec. IV-A, Table I, Sec. IV-B, Sec. V-A):

- Input: the LS estimate on the active subcarriers (K_on), real and imaginary parts stacked into one real vector
  (104 real values). The real output vector is converted back to a complex vector.
- LSDNN1: one hidden layer of K_on neurons. LSDNN2: two hidden layers of 2 K_on neurons each.
- ReLU at the end of each hidden layer.
- Input standardised to zero mean and unit standard deviation with training-set statistics; output de-normalised.
- Training: SNR 10 dB, 30,000 samples from a MATLAB 802.11p PHY (24,000 train, 6,000 validation), MSE loss, Adam,
  500 epochs.
- The authors report that LSDNN1 performs better than LSDNN2.

Cross-check in arXiv:2311.08689v1 (Tables I and II), which cites the work above as its reference [9]:

- Network of [9]: 2 K_on - K_on - 2 K_on, 10,972 parameters, 10,816 MACs. This equals 104-52-104 (LSDNN1).
- Hidden activation ReLU. A linear output layer is stated for that paper's own LC-LSDNN.
- LC-LSDNN: two separate K_on - K_on/2 - K_on networks (real and imaginary parts), 5,564 parameters.

Derived values and own choices:

- K_on = 52 follows from the 104 real inputs of the first work and from the parameter counts of the second work.
- A linear output is used here (regression; the second work states a linear output for its own network).
- The extraction tool returns short quotes and paraphrase. The layer sizes were consistent between the two
  renderings of the first work and, for LSDNN1, with Table II of the second.

## 3. Variants (fixed; no other variant is trained)

| Id | Source configuration | Layers (all with bias) | Parameters | MACs per estimate | FP32 storage (bytes) |
|---|---|---|---:|---:|---:|
| A `lsdnn1` | LSDNN1 | 104 - ReLU(52) - linear 104 | 10,972 | 10,816 | 43,888 |
| B `lsdnn2` | LSDNN2, the larger published configuration | 104 - ReLU(104) - ReLU(104) - linear 104 | 32,760 | 32,448 | 131,040 |

For scale, RG-BRN (run `bin_pc_s1`): 179,544 parameters (172,032 binary), 62,816 bytes packed, 11,010,048 logical
binary products and 124,160 real convolution MACs per estimate. Binary products and real MACs are not
interchangeable units.

Common model definition (adaptation to this data):

- `x, y, rms = paper_experiments.data.normalize_observations(ds)`; `x` is (N,4,64).
- `base = (x[:, :2] + x[:, 2:]) * 0.5` (normalised average of the two L-LTF LS observations).
- Network input `base[:, :, mask]` flattened to 104 values: 52 real parts, then 52 imaginary parts, FFT bins
  1..26 and 38..63.
- The 104 outputs are the estimate itself in the same normalised units, scattered into (N,2,64) with zeros on
  inactive tones; `predict()` multiplies by the per-sample `rms`.
- No residual connection from the LS input, no gate, no SNR input, no batch norm, no dropout. FP32. PyTorch
  default `nn.Linear` initialisation.

Not part of this experiment: LC-LSDNN (smaller than A; the scope allows one optional wider variant only), the
`optcomnet` model in `paper_experiments/models.py` (a different residual MLP, 104-128-128-104), fixed-point or FPGA
versions of A and B, and the estimator of Sharma et al. (`sharma2024lsidnn`).

Name used in reports: "LSDNN topology of Haq et al., retrained on the TGn-B receiver-domain data". It is an
adaptation, not a reproduction of the published results.

## 4. Deviations from the source (all fixed in advance)

| Item | Source | Here |
|---|---|---|
| Input normalisation | training-set zero mean, unit std | per-sample RMS of the LS average (floor 1e-6), identical to RG-BRN |
| Data | MATLAB 802.11p PHY, vehicular channels | TGn-B receiver-domain splits (Sec. 6) |
| Training SNR | 10 dB | 0 to 40 dB in 5 dB steps, 6,000 samples each |
| Training samples | 24,000 | 54,000 |
| Loss | MSE | masked MSE on the 52 active tones in RMS-normalised units |
| Optimiser | Adam | Adam, lr 5e-4, cosine schedule |
| Epochs | 500 | 80 |

Measured on the training split (inputs only): after the RMS normalisation the 104 features have global mean
-0.0041 and standard deviation 0.7071; per-feature means lie in [-0.0126, 0.0072] and standard deviations in
[0.674, 0.767]. Training-set standardisation would therefore be close to a constant gain of about 1.41. It is not
applied.

## 5. Training recipe (that of `tcas1_new_ablation_20261125`)

- From scratch. Train 54,000 samples, validation 6,912 samples. The test and A-F sets are never opened by training.
- Adam (PyTorch default betas, no weight decay), lr 5e-4;
  `CosineAnnealingLR(T_max=80, eta_min=1e-5)`, stepped once per epoch.
- Batch 128, shuffled by `torch.Generator().manual_seed(seed)`, last batch kept (422 batches per epoch).
- 80 epochs, no early stopping.
- Loss `mse_loss(prediction[:, :, mask], target[:, :, mask])`.
- Checkpoint selection: `best.pt` is the epoch with the minimum validation sample-linear-mean NMSE on the 52 tones.
- Seeds 1, 2, 3 for both variants (6 runs). Run order: A s1, B s1, A s2, B s2, A s3, B s3.
- `--device cuda --threads 3`; Python, NumPy and torch seeded; cuDNN deterministic, benchmark off, TF32 off.
- Environment recorded now: Python 3.12.14, torch 2.14.0+cu130, NumPy 2.5.2.
- Implementation: a runner in this directory calls the unchanged loop `paper_experiments.training.train()` and
  substitutes only the model configuration and constructor. Nothing outside this directory is written
  (`python -B`). The runner records its own source hash, and before training it checks the data hashes of Sec. 6
  and the parameter counts of Sec. 3.
- Machine: one training process at a time, below 4 GB RAM.
- Interruption (crash, reboot, stop): resume the same run with `--resume` from `last.pt`, same seed, and log it.
  No seed is replaced and no completed run is repeated to obtain another result.

## 6. Data and code identity (SHA-256, computed 2026-11-26)

Paths are relative to `<WS>`.

| File | Content | SHA-256 |
|---|---|---|
| `results/receiver_tgnb_v3_20261008/data/train/dataset.npz` | 54,000; 6,000 per SNR | `e5f87c1e143fdae25dcc45b976aecd875643b0864ef65af227dd0fe31ccfff17` |
| `results/receiver_tgnb_v3_20261008/data/val/dataset.npz` | 6,912; 768 per SNR | `a71ce914841036c4d5a7df6974fb43e99604b135407cb8f3cb7bc6cfde6f5657` |
| `results/receiver_tgnb_v3_20261008/data/test/dataset.npz` | 13,824; 1,536 per SNR | `ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d` |
| `results/tgn_generalization_20261123/data/mixed/test/dataset.npz` | A-F, 6 x 2,304; 1,536 per SNR | `642b973a7949c915f4cfb8352851920fea9ab73cc811e69d9e91686fb5ed943e` |
| `results/tgn_generalization_20261123/eval/af_test/per_sample_errors.csv` | retained A-F errors (harness check) | `88e35436c797b2caf43dc7244e4196e66c64ecf225e41bfffe3f65f10db585a9` |
| `results/receiver_tgnb_v3_20261008/model/best.pt` | deployed V3 checkpoint | `b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca` |
| `paper_experiments/data.py` | | `322cb3fb8756a55f87f3075591d9d435eac628ecfb1cfde43d6fad86ac479fa0` |
| `paper_experiments/models.py` | | `0475eb4b3b4b52f38ca702e1998c81b89f858c6b2419effebe5012ec6d16e2fb` |
| `paper_experiments/training.py` | | `8c86038a0ec325a810a01e70e762c5ed259d14bd1e71871749ca1fe46416789d` |
| `paper_experiments/metrics.py` | | `4baee067f63db39d4cbb6db2862c7b241e1ff9951d0a679bec6a084772653a68` |
| `scripts/evaluate_tgnb_receiver_model.py` | frozen evaluator | `54212922ada4151511ce4da55d370d32cb82eb2cb2d9dff7759e48be25a9d300` |
| `verification/tcas1_new_ablation_20261125/scripts/run_job.py` | | `309c81d664d4a8b635526273448dfe4741d827b9bf9976c9a343b3c522312f3a` |
| `verification/tcas1_new_ablation_20261125/scripts/evaluate_ckpt.py` | | `87622f5d270a187f16a070f4cd92627340f0fbdf7f5de0ce30ad725d484db8f1` |
| `verification/tcas1_new_ablation_20261125/scripts/stress_phase.py` | | `cd8f9c4e839daa02454d6911dd9d9c884eb23b66c62b43c730a3fad82c96f3c2` |
| `verification/tcas1_new_ablation_af_20261126/eval_af_zero_shot.py` | | `42162a8dba80af85020f14359c180cc0087562312ef81027ff33ae1fbc04cf16` |

The train and validation hashes and the hashes of `data.py`, `models.py` and `training.py` equal those recorded in
`tcas1_new_ablation_20261125/runs/bin_pc_s1/train/run_config.json`.

## 7. Evaluation (each of the 6 `best.pt` checkpoints, once)

`paper_experiments.models.load_checkpoint` does not accept the new model configuration, so the scripts in this
directory load the checkpoint themselves. Prediction (`predict`) and metric functions are the existing ones.

- E1, TGn-B test macro NMSE: `summarize_predictions` of the frozen evaluator (high_snr_db 25, equalizer_tau 0.05,
  bootstrap 1000, seed 20261009), equal-SNR mean of the per-SNR linear means, then dB. LS and the deployed V3 are
  scored in the same call. The validation macro is listed beside it.
- E2, TGn-B test per-SNR NMSE at 0, 5, ..., 40 dB with the evaluator's confidence intervals. The >= 25 dB
  summary of the evaluator is listed as well.
- E3, the 40 dB value of E2, reported explicitly.
- E4, common-phase stress (construction of `stress_phase.py`): `h2 * exp(j phi)`,
  `href * (1 + exp(j phi)) / 2`, phi in {0, 5, 10, 15, 20, 30, 40, 50, 60} degrees. Headline: equal-SNR macro at
  60 degrees (equivalent 52.08 kHz over 3.2 us); the whole grid is saved. This is a constant rotation of the second
  L-LTF observation, not a full CFO simulation.
- E5, A-F zero-shot (definition of `eval_af_zero_shot.py`): per profile, the mean over the nine per-SNR linear
  means; A-F macro = 10 log10 of the mean of the six profile values. B-F, per-profile, >= 25 dB and 0-15 dB values
  are saved. No retraining or adaptation.
- E6, parameters, MACs per estimate and FP32 storage (Sec. 3), plus best epoch and training time.

Harness checks, to pass before any number is reported:

1. The re-scored deployed V3 TGn-B test macro is within 1e-4 dB of -22.565856 dB.
2. On A-F, the per-sample linear NMSE of LS and V3 differ from the retained CSV by at most 1e-8.
3. For every new checkpoint, the E4 macro at 0 degrees is within 1e-4 dB of its E1 macro.
4. The checkpoint SHA-256 at evaluation equals the one written at the end of training.

A failed check is a harness fault: it is fixed and logged, and the models are not changed.

## 8. Reporting rule

- Both variants and all three seeds are reported on E1 to E6 whatever the outcome, including any metric on which
  A or B is better than RG-BRN. A diverged or failed run is reported as such.
- Per variant: every seed value, plus the arithmetic mean of the dB values, the sample standard deviation, minimum
  and maximum (convention of the ablation summary). A best seed is never reported alone.
- Differences are computed from unrounded values.
- Comparators are read from existing result files, not retrained: LS; deployed V3 (warm-started chain, a different
  training history); the single-stage runs `bin_pc_s1..s3` (primary like-for-like comparator, same recipe and
  seeds); `fp32_pc_s1..s2` and `bin_nogate_s1..s2` as context. Sources: `tcas1_new_ablation_20261125/runs/` and
  `tcas1_new_ablation_af_20261126/results/`. Missing comparator values on any item are marked as missing.
- No tuning on test data: no change to variants, recipe, selection rule or evaluation list after any test or A-F
  number of these models has been seen. Anything added afterwards is labelled post hoc.

## Amendments

2026-11-26, added after all runs and evaluations were complete: in this public copy the reading notes of Sec. 2 were
reworded (an exception to the rule that the text above this section is not edited). No variant, recipe, evaluation or
reporting rule changed. The `protocol_sha256` recorded in `recorded/check.json` (`ece4ae75...faac90`) refers to the
text of the research copy, which differs from this copy by the `<WS>` placeholder of Sec. 6, by the reworded notes of
Sec. 2 and by this amendment.
