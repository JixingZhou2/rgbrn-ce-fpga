# 2_training/tgn_af — the two TGn A-F training arms

The TGn A-F study ([`../../1_dataset_generation/tgn_af/`](../../1_dataset_generation/tgn_af/README.md)) trains two models with
**the same recipe, budget, seed and warm start** as the paper model; only the training distribution differs:

| Arm | Train / validation data | Purpose |
|---|---|---|
| `b_only_control` | the TGn-B split of the paper (54,000 / 6,912 pairs) | control: reproduces the paper model, so that a difference of the other arm is attributable to the data |
| `mixed_af` | mixed TGn A-F split (6 x 9,000 / 6 x 1,152 pairs = 54,000 / 6,912) | same weights budget, trained on all six delay profiles |

The published TGn-B model (`../checkpoints/paper_model/`) is evaluated as a frozen asset; it is not retrained here.

## Files

| Path | Purpose |
|---|---|
| `run_training.py` | Launches the two arms sequentially through `2_training/run_train.py` (recipe fixed, paths relative to the repository root). |
| `make_portable_checkpoint.py` | Converts a finished run directory into the portable checkpoint folder (tensors bit-identical, machine-specific metadata dropped). |
| `../checkpoints/tgn_af/<arm>/best.pt` | Portable checkpoint of the arm (epoch of minimum validation NMSE). |
| `../checkpoints/tgn_af/<arm>/data_identity.npz` | Channel identities of the training data (used by the evaluator's test-overlap check; keep next to `best.pt`). |
| `../checkpoints/tgn_af/<arm>/{provenance,summary,baseline_validation,history}.json` | Source hash, selection, recipe, per-epoch history of the run. |

## Commands (run from the repository root)

The inputs are the TGn-B dataset in `work/data/{train,val}/dataset.npz` (stage 1 steps 1-3, or the release asset `data_tgnb_v3`) and the
mixed dataset in `work/tgn_af/data/mixed/{train,val}/dataset.npz` (`1_dataset_generation/tgn_af`, steps 1-4, or the release asset
`tgn_af_data_mixed`).

```powershell
python -B 2_training/tgn_af/run_training.py --dry-run          # prints both commands, starts nothing
python -B 2_training/tgn_af/run_training.py                    # both arms, CUDA
python -B 2_training/tgn_af/run_training.py --arms mixed_af    # one arm
```

Another location of the data or the output is selected with `--tgnb-data`, `--mixed-data` and `--out-root` (defaults:
`work/data`, `work/tgn_af/data/mixed`, `work/tgn_af/runs`). The recorded recipe is fixed in the script: 40 epochs, batch 128,
Adam with cosine schedule, lr 5e-5, seed 11, CUDA, 2 threads, equalization weight 0.1, stable weight 0.05, equalization tau 0.05,
high-SNR threshold 25 dB, residual factor 2, warm start `checkpoints/warm_start/model.pt`; only `--epochs` and `--device` can be
overridden (for plumbing checks).

To pause, create `PAUSE_REQUESTED` in the run directory of the arm that is training (`<out-root>/<arm>/`): the trainer stops at the
next epoch boundary and the launcher exits with code 75. Delete the file and repeat the command with `--resume` (with the entry
point: `.\run.ps1 train -Profile tgn-af -- --resume`): completed arms are skipped, the paused arm resumes and an arm that has not
started is trained.

**Measured time of the paper run** (committed train + validation epochs, one NVIDIA Quadro RTX 8000, 48 GB, i7-12700K host): 1,229.9 s for
`b_only_control` and 1,208.0 s for `mixed_af` (422 optimizer steps per epoch, about 30 s per epoch), 2,437.9 s for both arms. The
`b_only_control` run reproduced all 249 tensors of the paper model bit for bit on the same machine.

Make the portable checkpoint of a finished arm and compare it:

```powershell
python -B 2_training/tgn_af/make_portable_checkpoint.py --run-dir work/tgn_af/runs/mixed_af --out work/tgn_af/portable/mixed_af --arm mixed_af
python -B 2_training/compare_checkpoints.py work/tgn_af/runs/b_only_control/best.pt 2_training/checkpoints/paper_model/model.pt
python -B 2_training/compare_checkpoints.py work/tgn_af/portable/mixed_af/best.pt 2_training/checkpoints/tgn_af/mixed_af/best.pt
```

CPU training is possible (`--device cpu`) but is not bit-identical and its duration was not measured.

## Results recorded for the shipped checkpoints

From `../checkpoints/tgn_af/*/summary.json` (validation split of the respective arm, 6,912 pairs, linear-mean NMSE over the nine SNR points):

| Arm | Best epoch | Validation NMSE of the warm start | Validation NMSE of the arm | Source checkpoint SHA-256 (first 16) |
|---|---|---|---|---|
| `b_only_control` | 40 | -20.2444 dB | -22.5059 dB | `fe9398ab66b7e8da` (tensor-identical to `paper_model`) |
| `mixed_af` | 36 | -19.5337 dB | -20.1005 dB | `127248e1db405153` |

The test-set results (per-profile and macro NMSE) are produced by `6_experiments/tgn_af/`.

## Release assets

The checkpoints and the identity files are small and tracked by git (`best.pt` 0.79 MB each; `data_identity.npz` 7.6 MB each, the
`b_only_control` file is byte-identical to `paper_model/data_identity.npz`, so git stores it once). The datasets are the release
assets `data_tgnb_v3` and `tgn_af_data_mixed`, or are regenerated by stage 1.
