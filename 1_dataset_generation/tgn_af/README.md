# 1_dataset_generation/tgn_af — TGn A-F banks, datasets and the mixed split

Question of this study: does the **same** RG-BRN, without architectural change, work on all six IEEE 802.11 TGn delay
profiles (Model-A ... Model-F)? Every profile is generated with exactly the receiver-facing configuration of the
TGn-B paper data (same 96 transmit templates, same front-end replay, same SNR grid); only `DelayProfile` changes. The
mixed A-F training set has the same size as the TGn-B training set, so the two training arms of
[`../../2_training/tgn_af/`](../../2_training/tgn_af/README.md) differ in the channel distribution only.

## Contents

| Path | Purpose |
|---|---|
| `probe_tgn_models.m` | MATLAB probe of `info(wlanTGnChannel(...))` for Model-A ... Model-F (path delays, average gains, filter geometry). |
| `_probe_tgn_models.json` | The probe result recorded for the paper (file hash in `../reference_hashes.json`). `tgn_profiles.py` reads it; nothing in Python is typed by hand. |
| `tgn_profiles.py` | Profile table, quotas, seed intervals, channel parameters. `RGBRN_TGN_PROBE` selects another probe file. |
| `bank/gen_multiprofile_bank.py`, `bank/matlab/tgn_multiprofile_bank.m` | MATLAB bank of complete fractional-delay FIRs per profile + independent Python verification. |
| `data/gen_multiprofile_dataset.py`, `data/multiprofile_receiver_data.py` | Receiver-domain datasets per profile (profile-parameterised sibling of `2_training/paper_experiments/tgnb_receiver_data.py`). |
| `data/build_combined_datasets.py` | Concatenation of the six per-profile datasets into the mixed A-F train / val / test split, with the disjointness proof. |

## Profiles (from `_probe_tgn_models.json`)

| Model | Paths | RMS delay spread | Max delay | FIR (paths x taps) | Filter delay |
|---|---|---|---|---|---|
| TGn-A | 1 | 0.0 ns | 0 ns | 1 x 1 | 0 |
| TGn-B | 9 | 15.648 ns | 80 ns | 9 x 17 | 7 |
| TGn-C | 14 | 33.433 ns | 200 ns | 14 x 19 | 7 |
| TGn-D | 18 | 49.953 ns | 390 ns | 18 x 23 | 7 |
| TGn-E | 18 | 98.990 ns | 730 ns | 18 x 30 | 7 |
| TGn-F | 18 | 148.918 ns | 1050 ns | 18 x 33 | 7 |

Channel parameters (all profiles): 20 Msps, 1x1, NLOS 10 m, static (environmental speed 0), 5.25 GHz,
`NormalizePathGains` on, `NormalizeChannelOutputs` off, `mt19937ar with seed`, no per-realisation normalisation.

## Counts and seeds

| Quantity | Value |
|---|---|
| Accepted pairs per profile | 9,000 / 1,152 / 2,304 (train / val / test) = 1,000 / 128 / 256 per SNR at 0, 5, ..., 40 dB |
| Mixed split (6 profiles) | 54,000 / 6,912 / 13,824, i.e. the size of the TGn-B split |
| Candidate bank per profile | 5x the quota: 45,000 / 5,760 / 11,520 CIRs (longer delay spreads reject more candidates) |
| MATLAB seed starts | train 610000001 + 1,000,000 x i, val 620000001 + 1,000,000 x i, test 630000001 + 1,000,000 x i, i = 0 (A) ... 5 (F); chunk size 8,192 |
| Dataset seed | 20261123 |
| Acceptance | 67.45 % to 72.54 % per profile and split (`../reference_hashes.json`) |

## Commands (run from the repository root; MATLAB needed for the probe and the banks)

```powershell
# 0. (optional) re-record the profile probe; the shipped _probe_tgn_models.json is the paper run's
matlab -batch "addpath('1_dataset_generation/tgn_af'); probe_tgn_models('work/tgn_af/probe_regenerated.json')"
#    $env:RGBRN_TGN_PROBE = 'work/tgn_af/probe_regenerated.json' would make the Python side use it

# 1. the 96 published transmit templates (same as TGn-B step 1; skip if work/training_waveforms exists)
python -B 1_dataset_generation/run_generate_waveforms.py --out work/training_waveforms `
  --request 1_dataset_generation/data_generation/training_waveforms.json --seed 20261009

# 2. six channel banks (MATLAB)                  measured 34.7 / 51.0 / 56.7 / 66.0 / 63.8 / 70.2 s = 342.5 s
foreach ($m in 'A','B','C','D','E','F') {
  python -B 1_dataset_generation/tgn_af/bank/gen_multiprofile_bank.py --out "work/tgn_af/banks/TGn-$m" --model "TGn-$m"
}

# 3. per-profile receiver-domain datasets (CPU)   measured 88.2 s for all 18 splits (train 59.7, val 10.7, test 17.8 s)
python -B 1_dataset_generation/tgn_af/data/gen_multiprofile_dataset.py `
  --waveform-manifest work/training_waveforms/manifest.json --bank-root work/tgn_af/banks `
  --out work/tgn_af/data/per_profile --counts 9000 1152 2304

# 4. mixed A-F split (CPU)                        measured 28.5 s on this host (loading + concatenation + disjointness proof)
python -B 1_dataset_generation/tgn_af/data/build_combined_datasets.py `
  --per-profile-root work/tgn_af/data/per_profile --out work/tgn_af/data/mixed
```

```bash
# bash
for m in A B C D E F; do
  python -B 1_dataset_generation/tgn_af/bank/gen_multiprofile_bank.py --out work/tgn_af/banks/TGn-$m --model TGn-$m
done
```

The MATLAB executable is taken from `$MATLAB` / `$MATLAB_ROOT` / `PATH` (`tools/repo_root.py`) or `--matlab <path>`. Output
directories must not exist yet; `--resume` finishes an interrupted run with identical inputs and sources. The total of the
paper run was 342.5 s (banks) + 88.2 s (datasets) = 430.7 s, plus the mixed split.

Smoke scale (about 1 minute, needs MATLAB for the waveforms and the two banks; the commands of
`.\run.ps1 data -Profile tgn-af -Scale smoke`, with their own waveforms below `work/smoke_af/`):

```powershell
python -B 1_dataset_generation/run_generate_waveforms.py --out work/smoke_af/waveforms `
  --request 1_dataset_generation/data_generation/training_waveforms.json --seed 20261009
foreach ($m in 'A','F') {
  python -B 1_dataset_generation/tgn_af/bank/gen_multiprofile_bank.py --out "work/smoke_af/banks/TGn-$m" --model "TGn-$m" `
    --counts 90 90 90 --seed-starts 610000001 620000001 630000001 --chunk-size 64
}
python -B 1_dataset_generation/tgn_af/data/gen_multiprofile_dataset.py `
  --waveform-manifest work/smoke_af/waveforms/manifest.json --bank-root work/smoke_af/banks `
  --out work/smoke_af/data --models A F --counts 9 9 9
```

(`--counts` of the dataset generator must be a multiple of the nine SNR points.)

## Checking a regenerated or downloaded dataset

```powershell
python -B 1_dataset_generation/dataset_tools.py digest work/tgn_af/data/mixed/test/dataset.npz
python -B 1_dataset_generation/dataset_tools.py compare work/tgn_af/data/mixed/test/dataset.npz <other>/test/dataset.npz
```

`../reference_hashes.json` -> `tgn_af` lists, per profile and split, the number of accepted pairs, candidates, measured
generation time and array digest, and for the mixed split the digest of the paper files (`mixed.<split>.array_digest`) and of the
published release files (`portable_asset_file_sha256`). The bank files (`bank.npz`) have an array digest as well.

## Release assets

`tgn_af_data_mixed` (mixed `train/val/test/dataset.npz`, 61.7 MB), `tgn_af_data_per_profile` (the per-profile datasets of the six
profiles, 62.3 MB) and, optionally, `tgn_af_banks` (the six channel banks with their chunk files, a 314.6 MB archive; the six `bank.npz`
are 120.1 MB); see `../README.md` for sizes and the regeneration alternative: the per-profile datasets follow from the banks in 88 s
(step 3) and the mixed split from them in about 30 s (step 4).

## What was verified here

- All scripts byte-compile and answer `--help`.
- Step 3 was run with the shipped sources against the finished banks of the paper run at miniature counts (TGn-A, F: 9/9/9; TGn-C: 450/9/9
  accepted pairs). Every row that has the same candidate and SNR as a row of the paper dataset is bit-identical in `h1`, `h2`,
  `href`, `cir`, `win0`, `ltf`, `det` (6 of 6 and 52 of 52 comparable rows).
- Step 4 was run on the six per-profile datasets of the paper run; the three mixed datasets are array-identical to the paper files
  (`dataset_tools.py compare`).
- Not executed in this pass: the MATLAB steps 0 and 2 (MATLAB was not started) and bit-identity of a clean-machine regeneration at full scale.
