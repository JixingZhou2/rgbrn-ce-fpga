# Validation — 1_dataset_generation

Records commands actually executed while packaging this part. All runs were made
from the repository root with the shipped sources; generated output went to the
root-level `work/` scratch directory and was deleted afterwards (not shipped).

Host/toolchain used: Windows, Python 3.12.14 (conda environment with numpy 2.5.2 /
scipy 1.18.1 / torch 2.14.0), MATLAB R2026a Update 5 (`26.1.0.3346908`) with WLAN
Toolbox 26.1. MATLAB executable passed with `--matlab`. Only the documented
Miniature counts were used; full-scale counts were not executed.

## 1. Entry points (`--help` and import)

All commands exited 0:

```text
python -B 1_dataset_generation/run_generate_waveforms.py --help
python -B 1_dataset_generation/run_generate_channel_bank.py --help
python -B 1_dataset_generation/run_generate_dataset.py --help
python -B -c "import sys; sys.path += [r'1_dataset_generation', r'2_training']; import data_generation.generate_waveforms, data_generation.generate_channel_bank, data_generation.generate_dataset; print('OK')"
```

The third wrapper imported `paper_experiments` from `2_training/` successfully,
confirming the documented `sys.path` bridge.

## 2. Genuine miniature end-to-end generation (MATLAB executed)

### 2.1 Waveforms — 96 packets (the shipped full request)

```text
python -B 1_dataset_generation/run_generate_waveforms.py --out work/training_waveforms \
  --matlab <MATLAB-executable> \
  --request 1_dataset_generation/data_generation/training_waveforms.json --seed 20261009
```

Result: exit 0, `manifest.json` `status: completed`, all 96 packet ids
(`rxtgnb_{train,val,test}_000..031`), `elapsed_seconds` 14.5 (16.2 s wall);
`matlab.stderr.log` empty; 1420 samples per packet; output ~10.8 MB.

### 2.2 TGn-B channel bank — full verifier at reduced counts

```text
python -B 1_dataset_generation/run_generate_channel_bank.py --out work/channel_bank \
  --counts 90 90 90 --seed-starts 310000001 320000001 330000001 --chunk-size 64 \
  --matlab <MATLAB-executable>

python -B 1_dataset_generation/run_generate_channel_bank.py --out work/channel_bank_600 \
  --counts 600 600 600 --chunk-size 256 --matlab <MATLAB-executable>

python -B 1_dataset_generation/run_generate_channel_bank.py --out work/channel_bank_1200 \
  --counts 1200 1200 1200 --chunk-size 256 --matlab <MATLAB-executable>
```

All three exited 0 with `status: completed`. The accepted manifest records
`model: TGn-B`, 9x17 fractional-delay filter shape, 7-sample filter delay,
MATLAB/Python validation `passed: true`, and
`source_sha256` keys `matlab/tgnb_channel_bank.m` +
`data_generation/generate_channel_bank.py` (confirming the relocated MATLAB
script is the file actually hashed and run).

| counts (T/V/T) | CIRs | `data_sha256` | generator elapsed | wall |
|---|---|---|---|---|
| 90/90/90 | 270 | `c6db960684ec5d2ed741c65b9632fbeafd51c063bc8311d8569ecf24d89f1dca` | 38.9 s | 40.7 s |
| 600/600/600 | 1,800 | `b9b111e9a073b5ab4aa5c7ce7b5fa14832adf5043e8deee7bc6c98bf884fa080` | 16.3 s | 18.4 s |
| 1200/1200/1200 | 3,600 | `759a175befc3673b6065e2359a5a3a4089bb315d7e77db7fb0c760d01823bedb` | 19.6 s | 21.9 s |

### 2.3 Receiver-domain datasets

```text
python -B 1_dataset_generation/run_generate_dataset.py \
  --waveform-manifest work/training_waveforms/manifest.json \
  --channel-bank work/channel_bank/manifest.json --out work/data \
  --split all --counts 6 6 6 --seed 20261009 --snrs 20 30 --batch-size 128
```

Exit 0. All three splits `status: completed` with 6 accepted pairs each and
disjoint train/val/test channel identities (`assert_disjoint` ran as part of the
CLI). `wall` ~5 s. Per-split `dataset.npz` contained `h1`/`h2` complex128 `(6,64)`,
`href`/`cir` complex64, `snr_db` float32, `mask` bool, and the documented TGn-B
metadata.

```text
python -B 1_dataset_generation/run_generate_dataset.py \
  --waveform-manifest work/training_waveforms/manifest.json \
  --channel-bank work/channel_bank_1200/manifest.json --out work/data_1200 \
  --split all --counts 1000 1000 1000 --seed 20261009 --snrs 20 30 --batch-size 128
```

Exit 0 (3,000 accepted pairs), wall 6.8 s; per split `generator_elapsed`
1.42-1.49 s for 1,001-1,002 candidates, i.e. ~1.4 ms/candidate — the basis for the
full-scale runtime estimate in `README.md`.

### 2.4 Observed guard behaviour (expected, not a defect)

With `--counts 600 600 600` run against the 600/600/600 bank, the train split
accepted 599 of 600 candidates at the first SNR cell, then reported
`RuntimeError: Independent channel candidate bank exhausted`. This is the
documented fail-closed guard: the candidate bank must exceed the accepted quota
because invalid detections are rejected. Use the full 3x-headroom candidate counts
from `README.md` for a real run.

## 3. Path and hygiene checks

- Workspace-absolute path scan (ripgrep search for the local workspace root
  prefix over `1_dataset_generation/` and `2_training/`) -> no matches.
- No `.m` reference to the pre-split `paper_experiments/` location remains in the
  Python sources; the relocated files were proven used by the successful runs
  above (bank manifest source hashes and generated waveforms).
- `python -B -m py_compile` over all 23 Python files: exit 0.
- Generated `work/` output and `__pycache__/` were removed from the repository.

## 4. Not executed (claim boundary)

- Full-scale channel bank (`--counts 162000 20736 41472`, 224,208 candidates) and
  full-scale dataset (`--counts 54000 6912 13824` over nine SNRs). Runtime numbers
  for these in `README.md` are extrapolated, not measured.
- `--resume` flows for interrupted/interrupted-completed generators.
- MATLAB versions other than R2026a Update 5 / WLAN Toolbox 26.1, and non-Windows
  MATLAB executable paths.
- The mini datasets above are plumbing/validation fixtures only; they are not the
  paper dataset and must not be used for scientific results.

## 5. TCAS-I repository pass (additions after the sanitized base)

Commands run from the repository root with Python 3.12.14 (numpy 2.5.2, scipy 1.18.1, torch 2.14.0). The
finished banks, waveform libraries and datasets of the paper run were only **read** (never modified); every output went to a
scratch directory. MATLAB was not started.

- `python -B -m py_compile` over every Python file of `1_dataset_generation/` and `2_training/` (40 files): 0 failures.
  Every command line interface (`run_generate_*.py`, `dataset_tools.py`, `tgn_af/bank|data/*.py`, `system_iq/prepare_*.py`) answers `--help`.
- TGn-B dataset generator (`run_generate_dataset.py`) against the finished paper bank and waveform library, counts 450/450/450 at the nine
  SNR points, seed 20261009 (32.0 s). Rows with the same candidate and SNR as a row of the paper dataset: 150 of 150 bit-identical
  (`h1`, `h2`, `href`, `snr_db`, `cir`, `win0`, `ltf`, `det`).
- TGn A-F dataset generator (`tgn_af/data/gen_multiprofile_dataset.py`): TGn-A and TGn-F at 9/9/9 (37.6 s), TGn-C at 450/9/9 (26.6 s);
  comparable rows 6 of 6 and 52 of 52 bit-identical to `data/per_profile` of the paper run.
- `tgn_af/data/build_combined_datasets.py` on the six per-profile datasets of the paper run (28.5 s): the three mixed datasets
  (54,000 / 6,912 / 13,824) are array-identical to the paper files (`dataset_tools.py compare`).
- `system_iq` stimulus builders on the paper run's waveform records and channel banks: nine stimulus files (three per library: MCS 7, MCS 3, dense)
  have the SHA-256 recorded in the paper run's `cases.json`.
- Measured full-scale generation times of the paper run (from its manifests, see `reference_hashes.json`): waveforms 35.4 s, TGn-B bank 169.6 s
  MATLAB loop (about 179 s wall), datasets 54.1 + 7.2 + 14.2 s; TGn A-F banks 342.5 s and datasets 88.2 s. They replace the extrapolation of section 2.3.
- Not executed: all MATLAB steps of this pass; a clean-machine full-scale regeneration (bit-identity unverified).
