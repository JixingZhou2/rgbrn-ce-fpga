# Training seeds of the TGn A-F weight sets: seeds 11, 12, 13 of the Model-B arm and of the mixture arm

Paper claim supported: **Sec. VI-G of the manuscript (TGn A-F): the printed A-F numbers are those of the first of three final-stage seeds, and the standard deviation of the A-F macro over the three seeds is at most 0.05 dB.**
The seed spread of the TGn-B single-stage retrainings of Table II (Sec. VI-B) lives in [`../ablation/`](../ablation/README.md).

Every number below is read from a file of this folder or of `../tgn_af/runs/` (cited in brackets) or printed by `check_seed_runs.py`.

## A-F test-set result, seeds 11 / 12 / 13 [`recorded/af_test/seed_summary.csv`, `per_seed_table.csv`]

13,824 A-F test pairs (2,304 per profile). Macro = equal-SNR mean of per-SNR linear means, then dB; A-F = mean over all six profiles; "high SNR" = the mean over 25-40 dB. Mean +/- sample SD (n - 1 = 2) in dB.

| Profile | Model-B arm, macro | Mixture arm, macro | Model-B arm, high SNR | Mixture arm, high SNR |
|---|---:|---:|---:|---:|
| A | -23.167 +/- 0.015 | -24.478 +/- 0.116 | -34.011 +/- 0.018 | -33.838 +/- 0.053 |
| B | -22.543 +/- 0.013 | -21.609 +/- 0.038 | -35.253 +/- 0.030 | -34.933 +/- 0.034 |
| C | -19.617 +/- 0.007 | -20.663 +/- 0.039 | -33.301 +/- 0.023 | -34.606 +/- 0.073 |
| D | -17.647 +/- 0.012 | -19.809 +/- 0.014 | -31.119 +/- 0.059 | -34.292 +/- 0.075 |
| E | -15.455 +/- 0.062 | -18.656 +/- 0.025 | -28.092 +/- 0.049 | -33.961 +/- 0.073 |
| F | -14.103 +/- 0.072 | -17.640 +/- 0.018 | -25.908 +/- 0.036 | -32.502 +/- 0.108 |
| **A-F** | **-17.534 +/- 0.044** | **-19.975 +/- 0.005** | -29.962 +/- 0.032 | -33.949 +/- 0.055 |

Per seed (A-F macro, [`recorded/af_test/macro_summary.csv`]): Model-B arm -17.581 / -17.528 / -17.494, mixture arm -19.970 / -19.980 / -19.974, LS -11.921. The seed-11 values are the printed ones (-17.58 and -19.97 dB).

* **Paired gain of the mixture arm over the Model-B arm** (same seed, macro): A-F +2.441 +/- 0.047 dB; per profile A +1.311, B -0.934, C +1.046, D +2.162, E +3.201, F +3.537 dB; the sign is the same for all three seeds on every profile [`recorded/af_test/paired_gain_summary.csv`].
* **Rise of NMSE from profile B to profile F** (macro): Model-B arm 8.440 +/- 0.064 dB (per seed 8.386 / 8.424 / 8.511; the manuscript prints 8.4 dB), mixture arm 3.968 +/- 0.042 dB [`recorded/af_test/degradation_summary.csv`].

## Validation NMSE of the selected epoch [`recorded/training_runs.csv`; seed 11 from `../tgn_af/runs/<arm>/summary.json`]

Validation split of each arm, 6,912 pairs (Model-B arm: the TGn-B validation split; mixture arm: the mixed A-F validation split, 128 pairs per profile and SNR cell). The epoch is selected by this very quantity, so these numbers are slightly optimistic by that selection.

| Arm | Warm start (validation) | Seed 11 | Seed 12 | Seed 13 | Mean | SD (n - 1) |
|---|---:|---:|---:|---:|---:|---:|
| Model-B arm (`b_only_control`) | -20.2444 | -22.5059 (epoch 40) | -22.5129 (epoch 40) | -22.4958 (epoch 40) | -22.5049 | 0.0086 |
| mixture arm (`mixed_af`) | -19.5337 | -20.1005 (epoch 36) | -20.0942 (epoch 37) | -20.0996 (epoch 33) | -20.0981 | 0.0034 |

Run times (sum of the committed epoch seconds, `elapsed_seconds` of `summary.json`): seeds 12 and 13 took 4,106.7 s and 3,697.1 s (Model-B arm) and 4,256.6 s and 3,454.1 s (mixture arm) on a machine shared with other jobs; seed 11 took 1,229.9 s and 1,208.0 s
(`../../2_training/tgn_af/README.md`). All four runs ended with return code 0 (`recorded/logs/progress.jsonl`).

## Boundary of the claim

* **Final stage only.** Both arms fine-tune the same warm-start checkpoint; a seed changes the mini-batch order and the random state of this last 40-epoch stage. The variability of the earlier stages of the training chain is not included.
* **Same recipe, different seed.** The `training_config`, model, loss, optimiser, scheduler, trainer-source hashes, data hashes and warm start of the four new runs equal those of the seed-11 runs; only the seed (and the paths) differ (`check_seed_runs.py`, check 3).
* Three seeds give a rough SD; no significance test is made.
* **No hardware claim.** A new weight set needs a re-synthesis; none was built for seeds 12 and 13, and no PER or board result exists for them. The covariance-LMMSE comparison of Sec. VI-G ([`../af_baselines/`](../af_baselines/README.md)) uses seed 11.

## How to repeat

Without a GPU (about 1 s, standard library only):

```powershell
python -B 6_experiments/seeds/check_seed_runs.py          # RECORDED.sha256, per-run consistency, recipe equal to seed 11, progress log, the tables above
```

The trainings (CUDA GPU; both arms, seeds 12 and 13; outputs below `work/af_seeds/`, git-ignored; an existing run directory is never overwritten):

```powershell
python -B tools/fetch_assets.py --extract --only data_tgnb_v3           # work/data
python -B tools/fetch_assets.py --extract --only tgn_af_data_mixed      # work/tgn_af/data/mixed
python -B 6_experiments/seeds/run_af_seed_training.py --dry-run         # prints the four commands; they equal recorded/logs/training_plan.json up to the paths
python -B 6_experiments/seeds/run_af_seed_training.py                   # the four trainings, one after another (Windows RAM wait: 6 GB free before each launch)
```

The test-set evaluation (44 s on the GPU in the recorded run): the campaign evaluator `../tgn_af/scripts/eval/run_eval_campaign.py` with one `--checkpoint RG-BRN-Bonly-s<seed>=<run>/best.pt` / `RG-BRN-MixedAF-s<seed>=...` per checkpoint (seed 11: `2_training/checkpoints/tgn_af/`; the run directories keep
`data_identity.npz` next to `best.pt`, which its identity audit needs) on the asset `tgn_af_data_mixed`, then `../tgn_af/scripts/analysis/build_paper_tables.py` for `table1_macro_nmse.csv`, then
`python -B 6_experiments/seeds/aggregate_seeds.py --table <table1_macro_nmse.csv> --out work/af_seeds/summary`.

What a repeat needs: a CUDA GPU (the recorded runs: Quadro RTX 8000, torch 2.14.0+cu130, 2 CPU threads), about 1 h per run on a shared machine, the two dataset assets (61 MB and 62 MB).

## Files

| File | Content |
|---|---|
| `run_af_seed_training.py` | wrapper of `2_training/tgn_af/run_training.py` for further seeds (only `--seed` and `--out` replaced); `--dry-run` prints the commands |
| `aggregate_seeds.py` | mean, SD (ddof 1), min, max over seeds of the A-F table (`per_seed_table.csv`, `seed_summary.csv`, `degradation_summary.csv`, `paired_gain_summary.csv`, `seed_summary.json`); unchanged from the campaign |
| `check_seed_runs.py` | the CPU check; `--write-table` writes the derived validation table |
| `recorded/af_test/` | the A-F test evaluation of the six checkpoints (`macro_summary.csv`, `campaign_eval_manifest.json` with the data and checkpoint hashes, `table1_macro_nmse.csv`) and the seed aggregates |
| `recorded/runs/<arm>_s<seed>/` | `summary.json` (validation results by SNR and profile, selected epoch, checkpoint SHA-256, timing), `baseline_validation.json` (warm start), `run_config.json` (recipe, data and source hashes), `model_config.json`, `history.json` (per epoch) |
| `recorded/training_runs.csv` | derived table of the validation results of seeds 11, 12, 13 |
| `recorded/logs/progress.jsonl`, `recorded/logs/training_plan.json` | start / end events with wall seconds and free RAM; the four commands as launched |
| `recorded/eval_seed11_check/` | a first evaluation of the seed-11 checkpoints alone by the same evaluator (pre-test of the chain) |
| `RECORDED.sha256` | SHA-256 of every file below `recorded/` |

Not recorded: the four checkpoints (`best.pt`, 0.84-0.85 MB each; their SHA-256 values are in `training_runs.csv`), `last.pt`, `data_identity.npz` (7.6 MB each), the per-sample error table (3.9 MB), the trainer's stdout / stderr logs. Workstation paths inside the recorded JSON appear as `<WS>/...` placeholders.

## Differences to the scripts of the campaign

`run_af_seed_training.py`: the campaign imported its own launcher from the research workspace (`scripts/train/run_training.py`: `ARMS`, a flag list `RECIPE`, `PYTHON`); this copy imports `2_training/tgn_af/run_training.py` (`arm_specs`, a flag dictionary `RECIPE`, `command`), builds the same command lines
(checked against `recorded/logs/training_plan.json`: same flag sequence and values), takes the data and output locations from options and no longer overwrites an existing `training_plan.json`. `aggregate_seeds.py` is the campaign's file after path scrubbing.

## Not verified

The trainings and the test-set evaluation were not repeated for this repository; the dry-run command lines and the recorded files were compared. `aggregate_seeds.py` was not re-run here; the check recomputes its means and SDs from the per-seed table.
