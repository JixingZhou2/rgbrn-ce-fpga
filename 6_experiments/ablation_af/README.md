# Zero-shot TGn A-F scoring of the single-stage retrained variants

Paper claim supported: **Table II, column "Zero-shot A-F", and the A-F statements of Sec. VI-B.** The checkpoints of [`../ablation/`](../ablation/README.md) were trained on TGn-B only; here they are scored on the
13,824-pair TGn A-F test split (release asset `tgn_af_data_mixed`; 6 profiles x 9 SNR x 256 pairs). No sample of that split was used to train or select these checkpoints. Profile B is part of the A-F macro, so the
number is zero-shot on A and C-F only ("zero-shot except on B", Sec. VI-A). The scoring of the A-F *trained* weight sets (Sec. VI-G) is a different experiment: [`../tgn_af/`](../tgn_af/README.md).

Every number below is read from `recorded/` (or printed by `check_ablation_af.py` from those files).

## Results [`recorded/af_zero_shot_summary.csv`]

Metric: per-sample NMSE on the 52 active tones; per profile and SNR a linear mean; profile macro = 10 log10 of the mean of the nine linear means; A-F macro = 10 log10 of the mean of the six linear profile macros.
Seed means are means of the dB values.

| Variant | Seeds | A-F macro (dB) | printed in Table II | B-F macro (dB) | A-F, 25-40 dB (dB) |
|---|---|---:|---:|---:|---:|
| 1-bit reference, phase-consistent proxy | 1, 2, 3 | -15.764 | -15.76 | -15.104 | -23.743 |
| FP32 twin | 1, 2 | -15.639 | -15.64 | -14.962 | -24.968 |
| no gate | 1, 2 | -13.859 | -13.86 | -13.154 | -15.327 |
| L2-proxy gate | 1 | -15.721 | -15.72 | -15.062 | -23.782 |
| deployed weights (three-stage curriculum) | 1 checkpoint | -17.581 | -17.58 | -16.994 | -29.982 |
| LS (pair average) | - | -11.921 | - | -11.935 | -33.142 |

Per run (A-F macro): `bin_pc_s1` -15.857, `bin_pc_s2` -15.728, `bin_pc_s3` -15.707, `fp32_pc_s1` -15.752, `fp32_pc_s2` -15.526, `bin_nogate_s1` -14.049, `bin_nogate_s2` -13.670, `bin_l2gate_s1` -15.721.
Per-profile values: `recorded/af_zero_shot_per_profile.csv` (macro, 25-40 dB and 0-15 dB for every run, V3 and LS).

What Sec. VI-B takes from these files:

* the gate keeps a **1.9 dB** A-F macro lead over the ungated network (-15.76 against -13.86 dB);
* the 1-bit-body network is **level with its FP32 twin** zero-shot (-15.76 against -15.64 dB);
* the deployed three-stage weights, trained with no TGn A or C-F data, reach **-17.58 dB**, **1.8 dB** ahead of the single-stage retraining.

## Boundary of the claim

* One test split (`recorded/check.json` names its SHA-256 in the research layout, `642b973a...`; the release-asset copy has rewritten metadata and therefore another file hash, see `release/assets.json`). Static channels, receiver-domain pairs, NMSE only; no PER.
* At 25-40 dB every retrained network and the deployed weights are *above* LS in A-F NMSE (gated reference -23.74 dB, ungated -15.33 dB, LS -33.14 dB). The gate result is a relative one between networks; it does not make a TGn-B-trained network better than LS at high SNR on other profiles.
* Seeds: three for the reference, two for the FP32 twin and the no-gate network, one for the L2-proxy gate. The spread between `bin_nogate_s1` and `bin_nogate_s2` is 0.38 dB.
* The deployed row is one checkpoint with a different training history (three stages), so its lead over the single-stage rows is not a one-factor comparison.

## Commands (repository root)

Check of the recorded numbers (standard library, about 1 s):

```powershell
python -B 6_experiments/ablation_af/check_ablation_af.py
```

Re-score without retraining (LS and the deployed weights; about 15 s wall on a desktop CPU), then compare:

```powershell
python -B tools/fetch_assets.py --extract --only tgn_af_data_mixed
python -B 6_experiments/ablation_af/eval_af_zero_shot.py --runs none --device cpu
python -B 6_experiments/ablation_af/check_ablation_af.py --fresh work/ablation_af/results
```

Score retrained checkpoints (after `6_experiments/ablation/run_job.py`; the checkpoints are not shipped):

```powershell
python -B 6_experiments/ablation_af/eval_af_zero_shot.py          # every run below work/ablation/runs that has result.json; GPU by default
```

The check with `--fresh` compares each fresh series with the recorded one (tolerance 1e-3 dB). Retrained checkpoints of another machine are not bit-identical to the recorded ones, so their values are expected to differ by seed-like amounts; use the comparison for LS and the deployed weights.

## Files

| File | Content |
|---|---|
| `eval_af_zero_shot.py` | the scoring script; writes to `work/ablation_af/results` |
| `check_ablation_af.py` | the CPU check: hashes, macros recomputed, checkpoint hashes against `../ablation/recorded`, LS / V3 against the tracked per-sample errors of `../tgn_af`, Table II cells |
| `recorded/af_zero_shot_summary.csv`, `af_zero_shot_per_profile.csv`, `check.json` | the recorded run (GPU, 20.0 s; dataset and checkpoint SHA-256; LS / V3 per-sample differences 1.0e-16) |
| `RECORDED.sha256` | SHA-256 of every file below `recorded/` |

## Differences to the script of the campaign

Repository locations replace workstation paths; options `--data`, `--runs-root`, `--out` and `--runs none` were added; the tracked per-sample table is read with the standard `csv` module instead of pandas; the deployed checkpoint is the portable tensor copy
`2_training/checkpoints/paper_model/model.pt`. The metric functions are unchanged.

## Verification done for this folder, and not verified

* `check_ablation_af.py` passes on the recorded files. A CPU re-run of LS and the deployed weights with the research copy of the test split reproduced the recorded per-profile and macro values within 5.8e-5 dB; the LS per-sample errors were identical, the deployed network's per-sample linear NMSE differed from the GPU-recorded table by at most 2.2e-3 on the CPU (the macros agree to the stated tolerance).
* Not run for this folder: the scoring of the eight retrained checkpoints (it needs the checkpoints of the campaign or a retraining), the release-asset copy of the test split.
