# TGn A-F delay-spread study

Question: how does the RG-BRN estimator fine-tuned on TGn Model-B behave on the other five IEEE 802.11 TGn delay profiles, and what does
training the same architecture on a mixture of A-F change - in accuracy and in the hardware? Full record: [`6_experiments/tgn_af/README.md`](../6_experiments/tgn_af/README.md)
(its `docs/` folder holds the campaign design, results, evaluation method and the architecture-independence audits). The paper reports this study in Sec. VI-G and Fig. 8
(`7_paper_results/data/af_macro_by_profile.csv` and the [PS board records](../5_board/ps/README.md); `make_figures.py --only fig09`). Related experiments:
the covariance estimators in the same information classes ([`af_baselines`](../6_experiments/af_baselines/README.md)), three final-stage training seeds
([`seeds`](../6_experiments/seeds/README.md)) and the board packet errors on all six profiles ([`board_af2`](../6_experiments/board_af2/README.md)).

## Setup (what is identical across profiles)

Channel realisations come from `wlanTGnChannel` (MATLAB WLAN Toolbox): 20 Msps, 1x1, NLOS 10 m, static (environmental speed 0), 5.25 GHz, path gains normalised,
no per-realisation energy normalisation (`1_dataset_generation/tgn_af/README.md`). Per profile 9,000 / 1,152 / 2,304 accepted pairs (train / validation / test; 256 test pairs per SNR
at 0, 5, ..., 40 dB); the mixed split has 54,000 / 6,912 / 13,824 pairs, the size of the TGn-B split. Dataset seed 20261123. The two training arms use the
identical recipe (seed 11, 40 epochs, batch 128, lr 5e-5, warm start of the paper model): `b_only_control` on TGn-B data (reproduces the paper model tensor for tensor,
all 249 tensors) and `mixed_af` on the mixture (all 249 tensors differ from the paper model). Both checkpoints ship in `2_training/checkpoints/tgn_af/`.

## Result (macro NMSE over the nine SNR points, dB; `6_experiments/tgn_af/eval/af_test_analysis/paper/table1_macro_nmse.csv`)

| TGn profile (RMS delay) | LS | TGn-B weights (zero-shot) | Mixed A-F weights | Gain of mixed |
|---|---:|---:|---:|---:|
| A (0.0 ns) | -11.85 | -23.17 | -24.55 | +1.38 |
| B (15.6 ns) | -11.86 | -22.56 | -21.58 | -0.98 |
| C (33.4 ns) | -11.90 | -19.61 | -20.64 | +1.03 |
| D (50.0 ns) | -11.94 | -17.66 | -19.79 | +2.14 |
| E (99.0 ns) | -11.99 | -15.53 | -18.67 | +3.15 |
| F (148.9 ns) | -11.99 | -14.17 | -17.62 | +3.45 |
| A-F macro | -11.92 | -17.58 | -19.97 | +2.39 |

* The loss of the TGn-B model grows with the delay spread: 9.00 dB from A to F, 0.062 dB/ns, R^2 = 0.90 (`tgn_af_regression.json`). Model A (zero delay
  spread) is the flat reference.
* Mixed training removes most of it: the spread across profiles at SNR >= 25 dB falls from 9.3 dB to 2.5 dB (`6_experiments/tgn_af/docs/RESULTS.md`), at the price of -0.98 dB on Model B.
* Weight level: 15,227 of 172,032 binary weights change sign (8.85 %), the flip fraction of the second convolution growing with the dilation
  (`eval/weight_adaptation_paper_vs_mixed/weight_adaptation.json`).
* The architecture, the 249-tensor state dict with 181,479 elements (179,544 trainable parameters; the other 1,935 are batch-normalisation buffers) and the six-MEM export are identical (56 of 56 self-checks, `eval/arch_independence/verification.json`). Two out-of-context
  syntheses of the same RTL with the two weight sets have the same BRAM footprint (1,080 RAMB18E2), the same post-synthesis timing (WNS +1.417 ns, WHS -0.047 ns)
  and LUT / FF / DSP counts within 0.05-1.05 %; the two RTL co-simulations report the same per-frame cycle counters.

## Boundaries

* The table above is NMSE of the channel estimate on 52 active tones through the approximate receiver front end of the dataset, packet-static SISO channels; it is not a packet error rate.
  Packet error rates on A-F are those of the board campaign (`6_experiments/board_af2`: 1,909 errors for the mixture weights against 2,207 for the TGn-B weights in 4,800 packets each, 13.5 % fewer;
  the 4,800 mixture outcomes were reproduced on a timing-closed mixture build, `6_experiments/board_tc`);
  the simulation pilot `6_experiments/af_per` is too small to resolve a difference and no number of it is printed.
* A new weight set means a new synthesis and implementation: the weights are compile-time constants of the RTL, the architecture, block design and schedule stay unchanged.
* The board evidence of the mixed weights (bit-exact H read-back, PER on three Model-B points) and the timing of the two mixture builds are in [`MIXED_WEIGHTS.md`](MIXED_WEIGHTS.md).

## Reproduce

```powershell
.\run.ps1 eval -Profile tgn-af          # seconds, tracked files only: 46-check audit, analysis tables byte-identical to the tracked ones
.\run.ps1 data -Profile tgn-af          # banks (MATLAB), per-profile datasets, mixed split; about 8 minutes (or the assets tgn_af_banks / tgn_af_data_*)
.\run.ps1 train -Profile tgn-af         # both arms (CUDA, about 20 min each on a Quadro RTX 8000: 1,229.9 s and 1,208.0 s recorded); also needs the TGn-B data (.\run.ps1 data, or asset data_tgnb_v3)
.\run.ps1 eval -Profile tgn-af -Full -Print   # prints the audit and the GPU evaluator command (-Run executes it); analyse work/tgn_af_eval as in step 3 of the experiment README, with a new --out
```

The offline audit `verify_campaign.py --summaries-only` passes 46 of 46 checks on the tracked files; the architecture audit (`scripts/arch/run_all.ps1`) reproduces the
15,227 sign flips and the recorded L2 norms from the shipped checkpoints. The weight-content invariance steps (synthesis, co-simulation) need Vivado.
