# Single-stage ablation of RG-BRN on TGn-B: FP32 twin, no gate, L2-proxy gate, seed spread, common-phase stress

Paper claim supported: **Table II (the retrained rows), Fig. 6(c) and Sec. VI-B of the manuscript, and the matching sentences of the introduction, abstract and conclusion.** Under one shared recipe (single stage, 80 epochs from scratch) on the TGn-B split of the deployed model, four variants are retrained and scored on the same
13,824 test pairs: the 1-bit-body network with the phase-consistent reliability gate (the *single-stage reference*), its real-valued twin with the same topology and gate (FP32 twin), the same network without the gate, and with a two-symbol L2 proxy in the gate.

Related folders: the zero-shot TGn A-F column of Table II is [`../ablation_af/`](../ablation_af/README.md); the two dense-baseline rows are [`../lsdnn_baseline/`](../lsdnn_baseline/README.md); the frozen-weight gate replacements that Sec. VI-B quotes for the deployed weights
(true packet SNR, shifted proxy, L2 proxy at 60 degrees) are [`../gate_diag/`](../gate_diag/README.md); the integer-model value is [`../fixedpoint/`](../fixedpoint/README.md).

Every number below is read from a file of this folder (cited in brackets) or of `../ablation_af/recorded/`, and `check_ablation.py` recomputes the table and the Sec. VI-B statements.

## Recorded state: complete

All eight runs of the queue are finished [`recorded/STATUS.json`; source files written 2026-11-26 06:04:51 UTC]: reference seeds 1, 2, 3; FP32 twin seeds 1, 2; no gate seeds 1, 2; L2 proxy seed 1.
Two runs (`fp32_pc_s2`, `bin_nogate_s2`) were interrupted during training (some time after 04:10 UTC on 2026-11-26) and were **resumed from their `last.pt`** with the same seed, at 04:46:36 and 04:49:07 UTC (`resumed_after_interrupt` = true in `recorded/runs/<run>/result.json`, `restarts` in `job_meta.json`).
Both finished their 80 epochs; the epoch-time sums exclude offline time and discarded partial epochs. No run was repeated or dropped.

## What Table II takes from these records

Seed means; macro = equal-SNR mean of the nine per-SNR linear means, in dB; "60 degrees" = macro NMSE with the second L-LTF symbol rotated by 60 degrees; A-F = zero-shot TGn A-F macro; KiB = packed parameters.

| Row of Table II | n | TGn-B macro | 40 dB | TGn-B 60 degrees | Zero-shot A-F | KiB |
|---|---:|---:|---:|---:|---:|---:|
| 1-bit reference | 3 | -22.86 | -40.08 | -21.41 | -15.76 | 61.34 |
| FP32 twin | 2 | -23.37 | -42.28 | -19.25 | -15.64 | 708.8 |
| No gate | 2 | -22.78 | -34.96 | -21.36 | -13.86 | 61.34 |
| L2 proxy | 1 | -22.84 | -40.22 | -20.53 | -15.72 | 61.34 |
| RG-BRN deployed (three stages, not retrained here) | 1 | -22.57 | -40.56 | -21.25 | -17.58 | 61.34 |

Table note: the largest standard deviation over seeds is **0.62 dB** (FP32 twin, 60 degrees).

## What Sec. VI-B takes from these records

| Statement | Value | Basis |
|---|---|---|
| The gate lowers the high-SNR floor of the ungated network at 40 dB on TGn-B | **5.1 dB** (-40.08 against -34.96 dB) | means of 3 and 2 seeds |
| The gate keeps a macro-NMSE lead over that network zero-shot on A-F | **1.9 dB** | `../ablation_af/` |
| The phase-consistent proxy matches the L2 proxy at 0 degrees and leads it at 60 degrees | **0.88 dB** macro; **13.0 dB** at 40 dB (-39.10 against -26.13 dB) | L2 proxy: one seed |
| The 1-bit-body network leads its FP32 twin at 60 degrees | **2.2 dB** (-21.41 against -19.25 dB) | |
| ... is level with it zero-shot on A-F | -15.76 against -15.64 dB | `../ablation_af/` |
| ... and trades TGn-B macro NMSE for packed size | **0.51 dB** for **11.6 times** smaller packed parameters (725,856 against 62,816 B) | |

## Results per run [`recorded/ablation_summary.csv`]

NMSE (dB) on the 13,824 TGn-B test pairs; ">= 25 dB" = the same mean over 25-40 dB. Packed bytes follow `3_simulation/paper_experiments/complexity.py` (1 bit per binary weight, FP32 for everything else; FP32 twin: all FP32).

| Run | Variant | Seed | Best epoch (of 80) | Macro | >= 25 dB | 40 dB | Packed bytes | Checkpoint SHA-256 (first 16) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `bin_pc_s1` | reference | 1 | 74 | -22.893 | -35.833 | -40.043 | 62,816 | `463517557f4e2c04` |
| `bin_pc_s2` | reference | 2 | 75 | -22.826 | -35.700 | -40.049 | 62,816 | `e8a0926decd3f98a` |
| `bin_pc_s3` | reference | 3 | 77 | -22.857 | -35.919 | -40.144 | 62,816 | `87f54ad503f541f3` |
| `fp32_pc_s1` | FP32 twin | 1 | 43 | -23.352 | -38.214 | -42.223 | 725,856 | `53a8ef3c30255c77` |
| `fp32_pc_s2` | FP32 twin | 2 | 41 | -23.382 | -38.383 | -42.343 | 725,856 | `03f127c31d567cd2` |
| `bin_nogate_s1` | no gate | 1 | 70 | -22.779 | -34.743 | -35.222 | 62,816 | `4f2befad115f7f09` |
| `bin_nogate_s2` | no gate | 2 | 78 | -22.775 | -34.381 | -34.706 | 62,816 | `7da44fab5aedac5c` |
| `bin_l2gate_s1` | L2 proxy | 1 | 77 | -22.845 | -35.745 | -40.223 | 62,816 | `7747c9d85c0d9ebc` |

All eight networks have 179,544 parameters. The checkpoints are not shipped (their hashes are recorded; a repeat regenerates them).

Seed means per SNR [`recorded/ablation_variant_aggregate.csv`]; deployed V3 and dual-L-LTF LS are re-scored by the same code path (`recorded/ablation_per_snr_curves.csv`, which also holds the paired channel-bootstrap 95 % intervals of each fixed network):

| Variant (seeds) | 0 dB | 5 | 10 | 15 | 20 | 25 | 30 | 35 | 40 | Macro, mean +/- SD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| reference (3) | -15.42 | -19.86 | -24.02 | -27.69 | -30.56 | -32.93 | -35.46 | -38.09 | -40.08 | -22.859 +/- 0.034 |
| FP32 twin (2) | -15.81 | -20.27 | -24.70 | -28.92 | -32.67 | -35.64 | -37.84 | -40.19 | -42.28 | -23.367 +/- 0.021 |
| no gate (2) | -15.33 | -19.83 | -23.97 | -27.86 | -31.30 | -33.58 | -34.69 | -35.20 | -34.96 | -22.777 +/- 0.003 |
| L2 proxy (1) | -15.40 | -19.90 | -23.99 | -27.61 | -30.46 | -32.80 | -35.37 | -38.11 | -40.22 | -22.845 |
| deployed V3 | -15.27 | -19.54 | -23.45 | -26.72 | -29.34 | -32.05 | -34.94 | -38.04 | -40.56 | -22.566 |
| LS | -4.01 | -9.01 | -14.05 | -19.04 | -24.06 | -28.95 | -33.71 | -38.08 | -41.63 | -11.906 |

Observations on the same files:

* The FP32 twin has the lower NMSE in the rotation-free case (0.51 dB in the macro mean, 2.2 dB at 40 dB). Under the shared 80-epoch recipe its best validation epoch comes early (43 and 41); all numbers use the best-validation checkpoint of each run.
* Without the gate the network is better at 15-25 dB than the reference and flattens at about -35 dB from 30 dB upwards.
* The from-scratch reference is 0.29 dB lower in TGn-B macro NMSE than the deployed three-stage weights (-22.859 against -22.566 dB); zero-shot on A-F the deployed weights are 1.8 dB ahead (Table II). The numbers of this folder are not a replica of the three-stage curriculum.

## Common-phase stress [`recorded/ablation_phase_stress.csv`, per run also `recorded/runs/<run>/phase_stress.csv`]

The second L-LTF observation is multiplied by `exp(j*phi)` and the target is rebuilt in the pair-average plane (`href_phi = href (1 + exp(j*phi)) / 2`), phi = 0, 5, 10, 15, 20, 30, 40, 50, 60 degrees; with the 3.2 us spacing of the two L-LTF symbols
60 degrees correspond to 52.1 kHz. Macro NMSE (dB):

| Run | phi = 0 | 15 | 30 | 60 | loss 0 to 60 degrees (macro) | loss over >= 25 dB | 40 dB at 60 degrees | mean gate at 0 / 60 degrees |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `bin_pc_s1` | -22.893 | -22.798 | -22.531 | -21.432 | 1.461 | 1.239 | -39.06 | 0.632 / 0.632 |
| `bin_pc_s2` | -22.826 | -22.739 | -22.471 | -21.379 | 1.447 | 1.172 | -39.11 | 0.639 / 0.639 |
| `bin_pc_s3` | -22.857 | -22.769 | -22.512 | -21.429 | 1.428 | 1.263 | -39.14 | 0.633 / 0.633 |
| `fp32_pc_s1` | -23.352 | -22.969 | -22.044 | -18.809 | 4.544 | 6.921 | -37.36 | 0.676 / 0.676 |
| `fp32_pc_s2` | -23.382 | -23.047 | -22.297 | -19.686 | 3.696 | 6.377 | -38.21 | 0.678 / 0.678 |
| `bin_nogate_s1` | -22.779 | -22.690 | -22.442 | -21.364 | 1.416 | 1.590 | -33.56 | 0 / 0 |
| `bin_nogate_s2` | -22.775 | -22.681 | -22.430 | -21.355 | 1.420 | 1.400 | -33.30 | 0 / 0 |
| `bin_l2gate_s1` | -22.845 | -22.551 | -21.971 | -20.532 | 2.313 | 9.586 | -26.13 | 0.601 / 0.227 |
| deployed V3 | -22.566 | -22.480 | -22.233 | -21.248 | 1.318 | 1.025 | -39.80 | 0.658 / 0.658 |
| LS | -11.906 | -11.828 | -11.596 | -10.630 | 1.276 | 1.212 | -40.56 | - |

The phase-consistent gate does not move under the rotation (checked by `check_ablation.py`); the L2-proxy gate closes (mean gate 0.601 to 0.227). The 1-bit-body networks with the phase-consistent gate lose 1.43-1.46 dB at 60 degrees, against 1.28 dB for LS (a pure target effect) and 1.32 dB for the deployed V3. None of the networks saw a phase offset in training.

## Boundary of the claim

* **Single stage, from scratch.** Every variant (reference included) is trained once for 80 epochs from random initialisation with the loss of the nominal trainer (masked MSE). The deployed V3 is the end of a three-stage curriculum
  (80 + 40 + 40 epochs on three data sets, the last two stages with a receiver loss; `2_training/checkpoints/paper_model/provenance.json`), so absolute numbers of this folder are not V3 numbers; the PER, board and A-F-trained evidence belongs to V3 and its A-F sibling, not to these checkpoints.
* **Seeds.** Three for the reference, two for the FP32 twin and the no-gate network, one for the L2 proxy. The bootstrap intervals in `ablation_per_snr_curves.csv` are paired intervals over the test *channels* for a fixed trained network; they do not contain training-seed variance.
* **Data and metric.** One TGn-B test set (13,824 pairs, 1,536 per SNR at 0:5:40 dB) of the approximate receiver-domain data (`docs/REPRODUCIBILITY_NOTES.md`); NMSE against the noiseless dual-L-LTF mean on the 52 active tones, conditional on the receiver-model detection; not PER or BER. The `eq_mismatch_proxy` column is a channel-mismatch proxy, not EVM.
* **Common phase** is a constant rotation of the second L-LTF observation, not a CFO simulation (no intra-symbol rotation, no inter-carrier interference, no re-simulated receiver CFO correction).
* **Epoch times** come from a shared machine and are not a speed comparison. `bin_pc_s2` and `bin_nogate_s1` were suspended together for about 6 minutes by the campaign's RAM guard (2026-11-26 01:12-01:19 UTC); a suspension freezes the process and does not change the numerics, but the wall seconds of the epochs that were running include it.

## Design

| Ingredient | Variant | Trainer arguments | Seeds |
|---|---|---|---|
| reference | 1-bit body, phase-consistent (PC) gate | `--model binary --gate pc` | 1, 2, 3 |
| precision | FP32 twin: same topology and gate, real weights and activations | `--model fp32 --gate pc` | 1, 2 |
| reliability gate | no gate (`g = 0`, the head gets the unscaled LS average) | `--model binary --gate none` | 1, 2 |
| gate proxy | two-symbol L2 proxy gate (not invariant to the phase between the two L-LTF symbols) | `--model binary --gate l2` | 1 |

Recipe (the unchanged trainer `2_training/paper_experiments/training.py`): Adam, lr 5e-4, `CosineAnnealingLR(T_max=80, eta_min=1e-5)`, batch 128, 80 epochs, 64 channels, 7 blocks, loss = masked MSE over the 52 active tones
on rms-normalised inputs and targets, binary latent weights clamped to [-1, 1] after every step, selection = minimum validation sample-linear-mean NMSE, deterministic cuDNN, TF32 off, 3 CPU threads, no data-loader workers, no augmentation.
Data: `work/data/{train,val,test}/dataset.npz` (release asset `data_tgnb_v3`; 54,000 / 6,912 / 13,824 pairs). The recorded runs used the research-workspace copy of these files; the source hashes of the trainer files are in each `recorded/runs/<run>/train/run_config.json`
(`training.py` `8c86038a...`, `models.py` `0475eb4b...`, `data.py` `322cb3fb...`; the repository copies of these three files have the same hashes).

Evaluation (`evaluate_ckpt.py`): the metric functions of the frozen evaluator `3_simulation/baselines/evaluate_tgnb_receiver_model.py` are called unchanged (`summarize_predictions`: per-SNR linear mean, equal-SNR macro, paired channel-cluster bootstrap with 1,000 repetitions, seed 20261009).
Check of the wrapper: re-scoring the deployed V3 checkpoint reproduces the retained frozen-evaluator outputs with a worst absolute difference of 0 over 2,268 numbers and 12 macro values [`recorded/harness_check_v3/harness_vs_retained.json`].
The common-phase stress of the deployed V3 and of LS reproduces `../gate_diag/results/phase_stress.csv` (`recorded/harness_check_v3/phase_stress_vs_seeds_agent.json`).

## Commands (repository root, Python 3.11+)

Without a GPU (seconds):

```powershell
python -B 6_experiments/ablation/check_ablation.py             # RECORDED.sha256, per-run and aggregate values, phase stress, Table II, Sec. VI-B (standard library only)
python -B 6_experiments/ablation/check_ablation.py --headline  # the same, plus the Markdown table of the seed spread
```

Repeat the trainings (CUDA GPU; each run writes below `work/ablation/`, git-ignored; nothing in `recorded/` is touched):

```powershell
python -B tools/fetch_assets.py --extract --only data_tgnb_v3      # work/data/{train,val,test}/dataset.npz (61 MB)
python -B 6_experiments/ablation/run_job.py --name bin_pc_s1 --model binary --gate pc --seed 1    # 80 epochs, evaluation, complexity, result.json
python -B 6_experiments/ablation/run_job.py --name fp32_pc_s1 --model fp32 --gate pc --seed 1
python -B 6_experiments/ablation/run_job.py --name bin_nogate_s1 --model binary --gate none --seed 1
python -B 6_experiments/ablation/run_job.py --name bin_l2gate_s1 --model binary --gate l2 --seed 1
python -B 6_experiments/ablation/stress_phase.py --v3 --runs bin_pc_s1 fp32_pc_s1 bin_nogate_s1 bin_l2gate_s1     # common-phase stress (inference only)
python -B 6_experiments/ablation/build_summary.py                                                  # the CSV deliverables in work/ablation
python -B 6_experiments/ablation_af/eval_af_zero_shot.py                                           # the A-F column (asset tgn_af_data_mixed)
# the campaign's queue (two concurrent trainings, RAM guard, post-job hook loop; Windows); queue.json lists the eight runs:
python -B 6_experiments/ablation/scheduler.py ; python -B 6_experiments/ablation/hooks.py
```

`$env:RGBRN_ABLATION_OUT` and `$env:RGBRN_ABLATION_DATA` move the run directory and the dataset directory. `--device cpu` is accepted by the scripts; CPU training is not bit-identical and its duration was not measured. An unfinished run is resumed from `last.pt` when `run_job.py` is started again with the same name.

What a repeat needs and costs: a CUDA GPU (recorded: Quadro RTX 8000 shared with other jobs, torch 2.14.0+cu130, numpy 2.5.2, Python 3.12.14); the dataset asset; per run about 7.5 MB of checkpoints, histories and logs. Recorded training wall times (`train_seconds`): between 2,981 s and 8,059 s per run on the shared machine;
median epoch between 38 and 102 s. A repeat on another machine is expected to differ from the recorded numbers by seed-like variation; bit-identical reproduction on another GPU was not checked.

`check_harness_vs_retained.py` needs the retained evaluation outputs of the V3 run (`results/receiver_tgnb_v3_20261008/evaluation/{macro_summary,summary}.csv` below `$env:RGBRN_FROZEN`, default `work/frozen`); they are not a release asset, the recorded outcome of the check is in `recorded/harness_check_v3/`.

## Files

| File | Content |
|---|---|
| `run_job.py`, `evaluate_ckpt.py`, `stress_phase.py`, `build_summary.py`, `check_harness_vs_retained.py` | the scripts of the campaign: one run, frozen-metric evaluation of one checkpoint, common-phase stress, CSV deliverables, wrapper check |
| `scheduler.py`, `hooks.py`, `queue.json` | the campaign's queue runner (RAM-gated, at most two trainings), post-job loop, and the eight queue entries |
| `ablation_common.py` | locations (repository root, run directory, datasets) and the package set-up shared by the scripts |
| `check_ablation.py` | the CPU check |
| `recorded/ablation_summary.csv` | one row per run (identity, macro / >= 25 dB / per-SNR NMSE, best epoch, parameters, packed bytes, epoch seconds, checkpoint SHA-256) |
| `recorded/ablation_per_snr_curves.csv` | per run and SNR: NMSE and paired bootstrap 95 % interval; includes the deployed V3 and LS reference rows |
| `recorded/ablation_variant_aggregate.csv` | mean, SD (n - 1), minimum, maximum over the seeds of each variant; per-SNR means |
| `recorded/ablation_phase_stress.csv` | nine-phase stress of every run, the deployed V3 and LS (the data of Fig. 6(c)) |
| `recorded/ablation_training_curves.csv`, `ablation_curves.png` | per-epoch training loss and validation NMSE; NMSE versus SNR, difference to the reference, common-phase stress |
| `recorded/runs/<run>/` | per run: `result.json`, `job_meta.json` (trainer command line, restarts), `phase_stress.csv`, `eval/` (`eval_result.json`, `macro_summary.csv`, `per_snr_nmse.csv`), `train/` (`run_config.json` with recipe, source and data hashes, `summary.json`, `model_config.json`) |
| `recorded/harness_check_v3/` | wrapper validation on the deployed V3 checkpoint |
| `recorded/STATUS.json` | which runs are complete, seeds per variant |
| `RECORDED.sha256` | SHA-256 of every file below `recorded/` |

Not recorded because they are bulky or machine-specific: the checkpoints (`best.pt` 0.8 MB, `last.pt` 3.2 MB, `data_identity.npz` 3.3 MB per run), the per-epoch `history.json`, `complexity.json`, the full `eval/summary.csv`, the job logs and the queue-runner logs. Workstation paths inside the recorded JSON files appear as `<WS>/...` placeholders (`tools/scrub_paths.py`); no script reads them.

## Differences to the scripts of the campaign

The scripts are the files of the campaign directory after `tools/scrub_paths.py`, with these edits (no computation changed): workstation paths replaced by lookups (`ablation_common.py`: repository root, run directory `work/ablation`, datasets `work/data`);
the trainer is loaded from `2_training/paper_experiments/training.py` while `paper_experiments.models`, `.data`, `.metrics`, `.complexity` come from `3_simulation/` (the trainer's `models.py` and `data.py` are byte-identical in both trees);
`run_job.py` accepts `--device` and `--threads` (defaults as recorded: `cuda`, 3) and its `--gate` list holds the gate types used here; `evaluate_ckpt.py` uses the portable copy of the retained receiver V2 (`2_training/checkpoints/warm_start/model.pt`, whose provenance names the SHA-256 of the original file) and records
`protocol_check` as skipped when the generation sources named inside the dataset metadata are not present in the checkout (the disjointness and size assertions still run); `stress_phase.py` takes V3 from `2_training/checkpoints/paper_model/model.pt` and
compares with `6_experiments/gate_diag/results/phase_stress.csv`; `build_summary.py` no longer copies to a collection folder (optional `--sync-to`); `hooks.py` no longer calls the README generator of the campaign (not shipped); `scheduler.py` and `hooks.py` use the interpreter
of `tools/repo_root.py` and keep their live files in the run directory.

## Not verified

* No training, evaluation or stress run was executed for this repository (hours on a GPU); the recorded files are those of the 2026-11-25 / 26 campaign. The scripts were compiled and their command lines and imports exercised; `build_summary.py` reproduced the CSV deliverables of an earlier recorded state from the per-run files.
* More seeds of the FP32, no-gate and L2 variants; W8A8, width and depth points; retrains with a fixed or a true-SNR gate; a three-stage chain per variant.
* Physical CFO behaviour; PER consequences of any NMSE difference.
