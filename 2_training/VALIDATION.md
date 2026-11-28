# Validation — 2_training

Records commands actually executed while packaging this part. All runs were made
from the repository root with the shipped sources; generated output went to the
root-level `work/` scratch directory and was deleted afterwards (not shipped).

Host/toolchain used: Windows, Python 3.12.14 (conda environment with numpy 2.5.2 /
scipy 1.18.1 / torch 2.14.0+cu130; CUDA available but all runs below forced CPU).
A miniature genuine TGn-B dataset was produced by part 1 in the same packaging
session (MATLAB R2026a Update 5, WLAN Toolbox 26.1); see
`../1_dataset_generation/VALIDATION.md`.

## 1. Entry points (`--help` and import)

All commands exited 0:

```text
python -B 2_training/run_smoke.py --help
python -B 2_training/run_train.py --help
python -B -m training.train --help           # cwd = 2_training
python -B -m training.smoke_test --help      # cwd = 2_training
```

Import check from the part directory:

```text
python -B -c "import sys; sys.path.insert(0, '2_training');
  import paper_experiments.models, paper_experiments.data,
         paper_experiments.receiver_data, paper_experiments.receiver_training,
         paper_experiments.training, paper_experiments.metrics,
         paper_experiments.export_cpp, paper_experiments.system_stimuli,
         paper_experiments.tgnb_receiver_data, training.train,
         training.smoke_test; print('OK')"
```

Exit 0. The three dataset-generation modules in `paper_experiments/` are the
shared copies used by part 1; they import cleanly here as well.

## 2. CPU smoke test (required)

```text
python -B 2_training/run_smoke.py --out work/smoke
```

Exit 0. `work/smoke/smoke_result.json`:

```json
{
  "passed": true,
  "forward_shape": [2, 2, 64],
  "training_epochs": 1,
  "scope": "ARTIFICIAL smoke fixture only; no scientific result or hardware claim"
}
```

One CPU training epoch from `checkpoints/warm_start/model.pt` on two artificial
samples per split; `one_epoch/summary.json` status `completed`, finite
`best_linear_nmse`. Wall time 7.2 s on a warm repeat (44.8 s on the first cold run;
the training epoch itself was 0.24-4.96 s across the two runs). An identical run
into `2_training/work/smoke` also passed. The fixture is artificial and must not be
reported as a paper result.

## 3. Checkpoint identity re-verification

SHA-256 of the copied files was recomputed and matches each `provenance.json`
(`portable_checkpoint_sha256`, `data_identity_sha256`):

| File | SHA-256 |
|---|---|
| `checkpoints/paper_model/model.pt` | `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` |
| `checkpoints/paper_model/data_identity.npz` | `cd00cacecc1d5a2ddf8afbaf9dae413c30a1baa9efea224e34c5dc5de8f3428b` |
| `checkpoints/warm_start/model.pt` | `6c91310c5af6acf434a83524fdea26310331134b43e45275a1b16c15bb6ed763` |
| `checkpoints/warm_start/data_identity.npz` | `2e82d46991508943cace117754a248bbc06fa9e4373bf19490c934a822d4780a` |

Both checkpoints also loaded and ran (smoke/test fine-tune), confirming the
adjacent `data_identity.npz` files are found and accepted by the trainer. The
source-checkpoint hashes are recorded in `README.md` from the preserved
`provenance.json`; tensors are unchanged (249/249 per provenance).

## 4. One-epoch CPU fine-tune on a miniature genuine TGn-B dataset

Data from part 1: 6 accepted training pairs and 6 validation pairs at 20/30 dB
(generated from 96 real MATLAB waveforms and a 90/90/90 genuine TGn-B bank).

```text
python -B 2_training/run_train.py \
  --train work/data/train/dataset.npz --val work/data/val/dataset.npz \
  --pretrained 2_training/checkpoints/warm_start/model.pt \
  --out work/rgbrn_finetune_smoke \
  --epochs 1 --batch-size 2 --device cpu --threads 2 --seed 11
```

Exit 0, wall 8.8 s, epoch 0.52 s, summary `status: completed`,
`best_linear_nmse` = 0.0021996695, validation `by_profile: tgn_b_nlos`,
`by_snr: {20, 30}`. As expected for a 1-epoch, 6-sample packaging fixture, the
validation comparison reports `model_disposition:
candidate_no_overall_validation_improvement` and `original_weights_replaced:
false`; this validates the pipeline and the fail-closed checkpoint policy only and
is **not** a scientific result.

## 5. Path and hygiene checks

- Workspace-absolute path scan (ripgrep search for the local workspace root
  prefix over `1_dataset_generation/` and `2_training/`) -> no matches.
- `python -B -m py_compile` over all 23 Python files: exit 0.
- Generated `work/` output and `__pycache__/` were removed from the repository.
- Cross-part path fix: `paper_experiments/receiver_data.py` locates the quantized
  frontend in the sibling part (`../1_dataset_generation/data_generation/frontend`)
  when no co-located copy exists; the part-1 dataset runs above exercised this path
  successfully.

## 6. Not executed (claim boundary)

- The 40-epoch CUDA fine-tune on the full 54,000-pair training set (the paper
  recipe). Expected runtime in `README.md` is an estimate, not a measurement.
- Full-scale evaluation on the 13,824-pair test set, baseline curves, C++/RTL
  paths — these belong to `3_simulation/` and are not part of this part.
- Training from random initialization (`paper_experiments.training` generic route
  without `--pretrained`); this is a different experiment from the reported model.
- `--resume` / `PAUSE_REQUESTED` pause-resume flows.
- CPU bit-equality with the recorded CUDA run; CPU training is supported but is not
  claimed bit-identical.

## 7. TCAS-I repository pass (additions after the sanitized base)

- `python -B 2_training/run_smoke.py --out <new dir>` repeated after all edits of this pass: exit 0, `"passed": true`, 9.8 s wall
  (12.4 s on the first repetition of the pass; the first cold run of the base package took 44.8 s).
- `python -B 2_training/tgn_af/run_training.py --dry-run` prints the two arm commands (recorded recipe, repository-relative paths).
- Portable TGn A-F checkpoints made with `tgn_af/make_portable_checkpoint.py` from the two finished campaign runs: 249 of 249 tensors
  bit-identical to the source, loadable with `paper_experiments.models.load_checkpoint`; the `b_only_control` tensors equal
  `checkpoints/paper_model/model.pt` (`compare_checkpoints.py`: 249 identical), the `mixed_af` tensors differ in all 249.
- `python -B -m py_compile` over all 40 Python files of `1_dataset_generation/` and `2_training/`: 0 failures.
- Not executed: any 40-epoch training (the paper run and the two TGn A-F arms are finished experiments and were not repeated).
