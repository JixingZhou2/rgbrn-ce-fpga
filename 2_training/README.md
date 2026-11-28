# 2_training — RG-BRN fine-tuning

This part trains the Reliability-Gated Binary Residual Network (RG-BRN) on the
receiver-domain TGn-B channel-estimation dataset produced by
[`1_dataset_generation/`](../1_dataset_generation/README.md). It contains the model,
the training algorithm and losses, the dataset I/O and identity code, the two
portable checkpoints with provenance, and thin command-line wrappers.

Evaluation, C++ reference checks, and model-to-RTL export are separate tasks in
[`3_simulation/`](../3_simulation/README.md); no C++ source is duplicated here.

## Contents

| Path | Purpose |
|---|---|
| `paper_experiments/models.py` | RG-BRN architecture, binary layers, SNR-proxy gate, checkpoint loading. |
| `paper_experiments/data.py` | Dataset validation/saving/loading, observation normalization, synthetic dataset generator. |
| `paper_experiments/receiver_training.py` | The reported fine-tuning algorithm (losses, optimizer, checkpoint selection, resume/pause). |
| `paper_experiments/training.py` | Shared trainer utilities, data identity/provenance, generic baseline trainer. Its random-initialization route is a different experiment. |
| `paper_experiments/metrics.py` | NMSE metric helpers shared with the evaluation part. |
| `paper_experiments/export_cpp.py` | Only its `require_supported` checkpoint guard is imported by the trainer. Floating C++ export and evaluation live in `3_simulation/`. |
| `paper_experiments/receiver_data.py`, `system_stimuli.py`, `tgnb_receiver_data.py` | Dataset-generation modules shared with part 1 (the part-1 dataset CLI imports them). Not used by `run_train.py`. |
| `training/train.py` | Thin CLI alias for the fine-tuning algorithm. |
| `training/smoke_test.py` | CPU plumbing smoke test on explicitly artificial fixtures. |
| `checkpoints/warm_start/` | Preceding synthetic receiver-domain checkpoint required by the fine-tuning recipe. |
| `checkpoints/paper_model/` | Selected TGn-B fine-tuned model (epoch 40), with the training summary, per-epoch history and warm-start validation of the paper run (`summary.json`, `history.json`, `baseline_validation.json`). |
| `checkpoints/tgn_af/{b_only_control,mixed_af}/` | The two arms of the TGn A-F study (portable `best.pt`, identity file, provenance, summary, history). |
| `tgn_af/` | Launcher for the two TGn A-F arms and the run-directory-to-portable-checkpoint converter ([README](tgn_af/README.md)). |
| `compare_checkpoints.py` | Tensor-by-tensor comparison of two checkpoints (reproduction check). |
| `run_train.py`, `run_smoke.py` | Convenience wrappers that forward all CLI arguments. |
| `VALIDATION.md` | Commands actually executed while packaging and their results. |

Run commands from the repository root. Generated runs go to the root-level
`work/` directory, which is git-ignored.

## Where the paper model comes from

| Stage | Data | Recipe | Measured time |
|---|---|---|---|
| parent `binary_pc_s1` (not shipped) | Python-synthetic six profiles, 108,000 / 13,824 / 54,000 | from scratch, 80 epochs, lr 5e-4, seed 1 | 4,748 s |
| warm start = `checkpoints/warm_start` | receiver-domain synthetic six profiles, 54,000 / 6,912 / 13,824, seed 20261007 | fine-tune of the parent, 40 epochs, lr 5e-5, seed 7 | 2,545 s |
| **paper model** = `checkpoints/paper_model` | TGn-B receiver-domain data of stage 1, 54,000 / 6,912 / 13,824, seed 20261009 | fine-tune of the warm start, 40 epochs, lr 5e-5, **seed 11** | **1,283 s (21.4 min)** |

Only the last row is reproduced by this repository: the warm start is shipped as a fixed starting point and no runner for the two
earlier rows ships. The paper model is therefore a 40-epoch fine-tune of a shipped checkpoint, not a 40-epoch training from scratch.
Times are the committed train + validation epoch seconds of the original runs (`checkpoints/paper_model/summary.json` for the last row).

## Prerequisites

- **Python 3.11 or newer** (recorded: Python 3.12.14) and the root
  [`requirements.txt`](../requirements.txt): `numpy>=1.26`, `scipy>=1.11`,
  `torch>=2.1`, `matplotlib>=3.8`, `h5py>=3.9`. Install a PyTorch CPU or CUDA
  wheel appropriate for the machine.
- The recorded paper run used PyTorch 2.14.0+cu130 / CUDA runtime 13.0 with a CUDA
  GPU; `--device cpu` is supported but slower and is not bit-identical to the
  recorded CUDA training.
- Training data: `train/dataset.npz` and `val/dataset.npz` from part 1 (regenerated with MATLAB in about 5 minutes, or the release
  asset `data_tgnb_v3`; the test split is not needed for training). Only training and validation data are accepted by the trainer.

## Quick check (no dataset, no GPU)

```powershell
python -B 2_training/run_smoke.py --out work/smoke_quick
```

This builds two tiny **artificial, non-TGn-B** samples per split, runs a forward
pass, one CPU training epoch from the warm-start checkpoint, and writes
`work/smoke_quick/smoke_result.json`. It checks the installation and code plumbing; its
numbers must never be reported as experiment results. Measured on the packaging
host: `"passed": true`, forward shape `[2, 2, 64]`, 1 epoch; about 45 s wall on
the first cold run (7 s when repeated with warm caches), with the training epoch
itself 0.2-5 s. Re-measured for the TCAS-I repository on the same host: `"passed": true`, 12.4 s wall with warm caches.

`python -B 2_training/run_train.py --help` lists the fine-tuning options.

## Full fine-tuning command (paper recipe)

The reported model is a **40-epoch fine-tune from the bundled warm start**, Adam
with a cosine learning-rate schedule, sample-linear NMSE plus an
equalization-sensitivity proxy and a high-SNR excess-residual penalty. Run from
the repository root after part 1 has produced `work/data/`:

```powershell
# PowerShell (Windows)
python -B 2_training/run_train.py `
  --train work/data/train/dataset.npz --val work/data/val/dataset.npz `
  --pretrained 2_training/checkpoints/warm_start/model.pt `
  --out work/rgbrn_finetuned --epochs 40 --batch-size 128 --lr 0.00005 --seed 11 `
  --device cuda --threads 2 --eq-weight 0.1 --stable-weight 0.05 `
  --eq-tau 0.05 --high-snr-db 25 --residual-factor 2
```

```bash
# bash
python -B 2_training/run_train.py \
  --train work/data/train/dataset.npz --val work/data/val/dataset.npz \
  --pretrained 2_training/checkpoints/warm_start/model.pt \
  --out work/rgbrn_finetuned --epochs 40 --batch-size 128 --lr 0.00005 --seed 11 \
  --device cuda --threads 2 --eq-weight 0.1 --stable-weight 0.05 \
  --eq-tau 0.05 --high-snr-db 25 --residual-factor 2
```

Every recorded hyperparameter is passed explicitly above (the recorded
`training_config` in `checkpoints/paper_model/provenance.json` is epochs 40, batch
128, lr 5e-5, seed 11, CUDA, 2 threads, eq-weight 0.1, stable-weight 0.05,
eq-tau 0.05, high-SNR 25 dB, residual factor 2). The CLI defaults are the same
recipe except `--seed 7`; use `--seed 11` to repeat the reported run. Switch
`--device cpu` only for a plumbing check — it is much slower and not
bit-identical to the recorded CUDA run.

Expected output: a new `work/rgbrn_finetuned/` directory with `best.pt`
(minimum validation mean-linear NMSE), `last.pt`, `summary.json`, `history.json`,
`run_config.json`, `model_config.json`, `data_identity.npz`,
`baseline_validation.json`, `progress.json`, and per-epoch checkpoints. The test
split is never used to select a checkpoint. A run is completed only once; use a
new `--out` directory for a new experiment. To pause gracefully, create
`PAUSE_REQUESTED` inside the run directory: the trainer stops at the next epoch
boundary and exits with code 75. Delete the file and resume with `--resume` and
the identical recipe (with the entry point: `.\run.ps1 train -- --resume`).

**Runtime (paper scale):** 54,000 training pairs at batch 128 are 422 optimizer
steps per epoch (16,880 for 40 epochs). The original run took **1,283.4 s (21.4
min)** for the 40 committed train + validation epochs (about 32 s per epoch) on a
CUDA GPU, 1,393 s (23.2 min) for the whole runner including data generation,
evaluation and C++ export. The V3 run log records only the device type `cuda`; the
TGn A-F runs of the same recipe state one NVIDIA Quadro RTX 8000 (48 GB) on the same
i7-12700K host (`tgn_af/README.md`: 1,229.9 s). CPU-only training was not timed
(expect hours). The full 40-epoch run was **not** repeated for this repository; the
control arm of the TGn A-F study repeated it with the same recipe on the published
data and reproduced all 249 tensors bit for bit on the original machine.
After a run, compare it with the shipped model:

```powershell
python -B 2_training/compare_checkpoints.py work/rgbrn_finetuned/best.pt 2_training/checkpoints/paper_model/model.pt
```

The training actually executed while packaging was the CPU smoke test and a
1-epoch CPU fine-tune on a miniature genuine TGn-B dataset (see `VALIDATION.md`).

## Checkpoint identity

Each portable checkpoint stores exact copies of all **249** saved state tensors,
the architecture configuration, and minimal training-domain metadata, plus an
adjacent `data_identity.npz`. Workstation paths and unrelated historical metadata
were removed, so the portable file SHA-256 differs from the original
serialization SHA-256; `provenance.json` records both and `tensors_unchanged` is
true.

| Artifact | SHA-256 |
|---|---|
| `paper_model/model.pt` (portable, selected TGn-B model, epoch 40) | `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` |
| `paper_model` source checkpoint (original serialization) | `b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca` |
| `paper_model/data_identity.npz` | `cd00cacecc1d5a2ddf8afbaf9dae413c30a1baa9efea224e34c5dc5de8f3428b` |
| `warm_start/model.pt` (portable, 40-epoch warm start) | `6c91310c5af6acf434a83524fdea26310331134b43e45275a1b16c15bb6ed763` |
| `warm_start` source checkpoint (original serialization) | `2d4eedd8d70181b103690041112d6ca6326a540cd9f7958c9ff2b51f9f062076` |
| `warm_start/data_identity.npz` | `2e82d46991508943cace117754a248bbc06fa9e4373bf19490c934a822d4780a` |
| `tgn_af/b_only_control/best.pt` (portable; tensors identical to `paper_model/model.pt`) | `d41039f53481bd0e43cf8198d373eab1b5cf882df6ccce52299f4f982ac3793b` |
| `tgn_af/b_only_control` source checkpoint (original serialization) | `fe9398ab66b7e8da51b8eeb75298133807574962b23b285e58295e0c430692e1` |
| `tgn_af/mixed_af/best.pt` (portable, mixed A-F model, epoch 36) | `11c5b841163fe8793057a991a4578dea3d90e178fe7edc35fbb00f5c89f9b627` |
| `tgn_af/mixed_af` source checkpoint (original serialization) | `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480` |
| `tgn_af/mixed_af/data_identity.npz` | `849620749345dbf496fbc831ef8858626d8dacdafaf51f804a3cce02de99a39e` |

Do not remove or rename the `data_identity.npz` files: validation/test overlap and
domain checks use them. The checkpoints are trusted artifacts; the research
loader uses PyTorch checkpoint deserialization.

## Data, seeds and release assets of this stage

| Item | Value |
|---|---|
| Training / validation data | 54,000 / 6,912 accepted pairs (6,000 / 768 per SNR, SNR 0, 5, ..., 40 dB), dataset seed 20261009, from `1_dataset_generation` |
| Training seed | 11 (the CLI default 7 belongs to the warm start); `torch.manual_seed`, shuffle generator seeded, `cudnn.deterministic`, TF32 off, 2 CPU threads, no data-loader workers |
| Release assets | `data_tgnb_v3` (train + val + test `dataset.npz`, 60.8 MB; only train and val are needed here) or regenerate in about 5 minutes with MATLAB; `tgn_af_data_mixed` for `tgn_af/` |
| Not an asset | the checkpoints (0.79 MB each) and the identity files (7.6 MB, 4.2 MB) are tracked by git |

`../1_dataset_generation/reference_hashes.json` lists the array digests of the datasets behind the paper checkpoint. The checkpoint
identity files bind each model to the channel identities it was fitted on, so the evaluator can refuse a test set that overlaps them.

## Claim boundaries

- The bundled paper model is the **fine-tuned** V3 checkpoint, not a model trained
  from scratch on TGn-B. Training from random initialization
  (`paper_experiments.training`, or omitting `--pretrained`) is a **different
  experiment** and does not reproduce the paper's model selection.
- The equalization term is a regularized reference-channel sensitivity proxy, not
  BER, PER, or an implementation of the receiver equalizer.
- Training consumes the approximate receiver-domain dataset from part 1
  (conditional CE pairs, approximate frontend, no full-PHY packet trials). It does
  not produce PER or hardware measurements.
- The evaluation/baseline curves and C++/RTL comparisons are reproduced by
  `3_simulation/`; the test split there is used for reporting, never for
  checkpoint selection here.
- Portable checkpoint file hashes differ from the original serialization; only
  tensor values and the recorded architecture/data identity are claimed equal.

## What was verified during packaging

All entry points answer `--help` and import cleanly; the CPU smoke test passed;
checkpoint file and `data_identity.npz` hashes were re-verified against
`provenance.json`; and a 1-epoch CPU fine-tune on a miniature genuine TGn-B
dataset (generated by part 1 in the same run) completed. For the TCAS-I repository
the CPU smoke test was repeated (passed, 12.4 s warm), the portable TGn A-F
checkpoints were derived from the finished campaign runs (tensors bit-identical,
loadable by `paper_experiments.models.load_checkpoint`), and the TGn A-F launcher
was dry-run. The 40-epoch CUDA run and the full-scale evaluation were **not**
executed in either packaging pass. See
[`VALIDATION.md`](VALIDATION.md) for the exact commands, outputs, and timings.
