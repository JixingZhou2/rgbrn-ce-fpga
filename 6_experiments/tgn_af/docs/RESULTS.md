# Results - TGn A-F delay-spread generalization

All numbers below are reproduced from artifacts in this campaign directory by
`scripts/verify_campaign.py` (see [EVIDENCE.json](../EVIDENCE.json)). The frozen
evaluation convention is: per-sample linear NMSE against the noiseless dual-L-LTF
reference on the 52 active tones, linear mean per SNR, then 10*log10; the macro
value is the equal-SNR mean of the per-SNR linear means in dB; the A-F row is the
equal-profile mean of the six profile macros. Confidence intervals are 95 %
channel-clustered percentile bootstrap intervals. Test data is never used for
training, calibration or checkpoint selection.

## Headline

1. **Zero-shot transfer fails progressively with delay spread.** The published
   TGn-B model degrades from -23.17 dB on Model-A to -14.17 dB on Model-F: a
   **9.00 dB loss** across the A-F set (slope 0.062 dB per ns RMS delay spread,
   R^2 = 0.90). At high SNR (>= 25 dB) the degradation is much worse: on Model-F
   the TGn-B model reaches -25.93 dB, i.e. **7.4 dB worse than the least-squares
   baseline** (-33.38 dB).
2. **Mixed A-F training restores accuracy on the long-delay profiles.** With the
   identical architecture, recipe, budget (54,000 training pairs) and seed, the
   mixed model improves every profile with RMS delay spread >= 33 ns:
   **+1.03 dB (C), +2.14 dB (D), +3.15 dB (E), +3.45 dB (F)**, and also +1.38 dB
   on A, at a cost of **0.98 dB on the in-domain B profile**. The A-F macro
   improves from -17.58 dB to **-19.97 dB (+2.39 dB)**. At high SNR the mixed
   model's gap to LS shrinks from up to 7.4 dB to at most 1.0 dB: it beats LS on
   A-E and is 0.98 dB behind on F, whereas the zero-shot model is 7.4 dB behind
   on F. (The dual-L-LTF LS estimator is very strong at high SNR, so the network
   advantage is largest at low-to-mid SNR; see section 3 for the exact numbers.)
3. **Adaptation is weights-only.** The two checkpoints have an identical
   architecture (249-tensor state dict, 181,479 elements, 179,544 trainable
   parameters) and an identical six-MEM export layout; only **15,227 of
   172,032 binary weights change sign (8.85 %)** plus the real-valued
   affine/BN parameters. There is no runtime weight-load path: the
   same RTL/bitstream architecture consumes the new weights from ROM, so a
   rebuild with new MEM contents is required, but **no RTL, interface, cycle,
   fixed-point or resource-type change** is needed. That is what
   "architecture-independent model adaptation" means here.

## 1. Validation chain

| check | result | evidence |
|---|---|---|
| Published TGn-B evaluation reproduced exactly on the published test set | PASS: 36/36 numeric checks, per-sample max abs difference 0.0 for RG-BRN, warm start and LS; macro RG-BRN -22.565856 dB, LS -11.906135 dB | [REPRO_B_COMPARISON.md](../eval/repro_b/REPRO_B_COMPARISON.md) |
| The B-only control arm reproduces the published checkpoint | PASS: all 249 tensors bit-identical (max abs difference 0.0), full 40-epoch validation trajectory identical, best validation -22.5059 dB | [training_reproduction.json](../eval/repro_train/training_reproduction.json) |
| New A-F test data is distributionally equivalent to the published TGn-B test data | PASS: published model on the new 2,304-pair B subset = -22.56 dB vs -22.57 dB on the published B test set; LS -11.86 vs -11.91 dB | this document, row B below |
| Bank / dataset / evaluation provenance | 6 banks with MATLAB full-filter equivalence at 9 audit seeds each; 5x candidate markets, 68-72 % acceptance; dataset and split disjointness proven; frozen evaluator identity + domain audits pass | bank manifests (`banks`, not tracked), combined_manifest.json (`data/mixed/combined_manifest.json`, not tracked), [eval manifest](../eval/af_test/manifest.json) |

Because the B-only control arm is tensor-identical to the published model, the
controlled comparison in this campaign is exactly "published TGn-B weights vs a
mixed A-F retrain of the same architecture with the same budget".

## 2. Zero-shot transfer of the published TGn-B model

Macro NMSE (dB, lower is better), 2,304 samples per profile (256 per SNR point):

| TGn | RMS delay spread | LS | TGn-B trained (zero-shot) | 95 % CI |
|---|---|---|---|---|
| A | 0.0 ns | -11.85 | **-23.17** | [-23.34, -22.98] |
| B | 15.6 ns | -11.86 | **-22.56** | [-22.73, -22.38] |
| C | 33.4 ns | -11.90 | **-19.61** | [-19.76, -19.47] |
| D | 50.0 ns | -11.94 | **-17.66** | [-17.81, -17.51] |
| E | 99.0 ns | -11.99 | **-15.53** | [-15.65, -15.41] |
| F | 148.9 ns | -11.99 | **-14.17** | [-14.27, -14.08] |
| A-F macro | mixed | -11.92 | **-17.58** | |

The degradation is monotone in delay spread and linear in RMS delay spread
(0.062 dB/ns, R^2 = 0.902; 9.00 dB from A to F, 8.39 dB from B to F). At high SNR
the failure is stronger than the macro suggests:

| high-SNR (>= 25 dB) | A | B | C | D | E | F |
|---|---|---|---|---|---|---|
| LS | -32.43 | -33.17 | -33.22 | -33.33 | -33.41 | -33.38 |
| TGn-B trained | -34.01 | -35.27 | -33.30 | -31.10 | -28.14 | -25.93 |
| Mixed A-F | -33.90 | -34.92 | -34.54 | -34.22 | -33.90 | -32.40 |

The TGn-B model is better than LS only for A-C at high SNR and becomes 2.2/5.3/
7.4 dB worse than LS for D/E/F: the zero-shot network does not just lose
accuracy, it loses the ability to exploit high-SNR observations on long-delay
channels. The mixed model is within 1.0 dB of LS on this high-SNR metric on every
profile (gap -0.98 to +1.75 dB).

## 3. Mixed A-F training

Identical recipe, warm start, seed 11, 40 epochs, 54,000 training pairs
(9,000 per profile), 6,912 validation pairs. Best epoch 36, validation
-20.10 dB (baseline warm start -19.53 dB).

| TGn | RMS delay spread | TGn-B trained | Mixed A-F | improvement | 95 % CI (mixed) |
|---|---|---|---|---|---|
| A | 0.0 ns | -23.17 | **-24.55** | +1.38 dB | [-24.76, -24.34] |
| B | 15.6 ns | -22.56 | **-21.58** | -0.98 dB | [-21.75, -21.42] |
| C | 33.4 ns | -19.61 | **-20.64** | +1.03 dB | [-20.78, -20.51] |
| D | 50.0 ns | -17.66 | **-19.79** | +2.14 dB | [-19.93, -19.65] |
| E | 99.0 ns | -15.53 | **-18.67** | +3.15 dB | [-18.79, -18.56] |
| F | 148.9 ns | -14.17 | **-17.62** | +3.45 dB | [-17.72, -17.52] |
| A-F macro | mixed | -17.58 | **-19.97** | +2.39 dB | |

Mixed training trades 0.98 dB of in-domain B accuracy for 1.0-3.5 dB on the
long-delay profiles, and it also improves A (+1.38 dB, since A is in the mixed
training set). The residual delay-spread slope is reduced from 0.062 to
0.039 dB/ns (R^2 = 0.81); from B to F the degradation drops from 8.39 dB to
3.96 dB. The high-SNR behaviour is qualitatively fixed: the high-SNR spread
across A-F shrinks from 9.34 dB (B-trained) to 2.52 dB (mixed), and the high-SNR
gap to LS shrinks from up to 7.4 dB to at most 1.0 dB (mixed beats LS on A-E and
is 0.98 dB behind on F). Per-SNR on the hardest profile, Model-F at 30/35/40 dB:

| Model-F, NMSE (dB) | 30 dB | 35 dB | 40 dB |
|---|---|---|---|
| LS | -34.0 | -38.6 | -42.5 |
| TGn-B trained (zero-shot) | -25.7 | -29.1 | -32.1 |
| Mixed A-F | -32.5 | -35.9 | -38.9 |

The mixed model is closer to LS by 6.8 dB at 40 dB than the zero-shot model on F
(-38.9 vs -32.1 dB) while LS remains the best high-SNR estimator; at the macro
level (all SNRs) the mixed model beats LS on every profile.

Per-SNR curves ([fig3](../figures/fig3_nmse_vs_snr_panels.png),
[fig1](../figures/fig1_generalization_summary.png) panel b): the mixed model is
better than the zero-shot model at essentially every SNR and the gap widens with
SNR, which is the signature of a representation that actually learned the
long-delay structure rather than a bias/noise trade-off.

## 4. What changes in the weights (mixed-dilation structure)

Weights-only adaptation measured between the published TGn-B model and the mixed
A-F model ([weight_adaptation.json](../eval/weight_adaptation_paper_vs_mixed/weight_adaptation.json)):

* 15,227 / 172,032 binary (+/-1) convolution weights flip sign = 8.85 %; all 122
  real-valued tensors change (mean relative L2 change: BN 17.6 %, PReLU affine
  9.0 %, RSign beta 9.1 %, conv-branch latent weights 7.2 %).
* The change is spread across all 14 binary layers and all dilation branches,
  but the longest-dilation branches of the second convolution change most:
  conv2 sign-flip fraction is 7.61 % at d=6, 7.84 % at d=8, 9.55 % at d=10,
  9.81 % at d=14 and 10.07 % at d=16 (conv1 is roughly flat at 8.7-9.4 %).
  This is consistent with the mixed-dilation residual graph using its
  long-receptive-field branches more strongly after mixed training, but it is a
  weight-statistics observation, not a causal proof.

## 5. Architecture-independent adaptation

[ARCH_INDEPENDENCE.md](ARCH_INDEPENDENCE.md) and
[SYNTH_WEIGHT_INVARIANCE.md](SYNTH_WEIGHT_INVARIANCE.md) document, with 56
self-consistency checks and a two-weight-set synthesis comparison:

* identical model configuration, 249-tensor state-dict schema (181,479
  elements, 179,544 trainable parameters), module tree and forward graph;
* identical C++/RTL export layout: same 44 header symbols / 13,158 scalars,
  same 7,576 parameter words, same six parameter memories
  (depths 2,688/896/896/960/2,008/128; widths 64/16/48/36/16/60 bit) and
  fixed-point formats; only values differ;
* the published model's export reproduces the shipped `params_v3` hardware
  snapshot word for word; the mixed model matches no shipped snapshot (it is a
  genuinely new weight set);
* RTL audit: 8 elaboration-time `$readmemh` ROM loads, **no runtime weight-load
  path**, binary weights consumed sign-only, **0 of 195 control conditions depend
  on data** -> cycle count is structurally weight-independent;
* consequence: deploying the mixed model = rebuild the bitstream with new MEM
  contents. It is **not** an RTL redesign: no source, port, FSM, pipeline, BRAM,
  constraint or clock change.
* Two-weight-set, synthesis-only out-of-context rebuild of the frozen CF2 core
  (same RTL, same package flow, same host/tool, V3 MEMs vs mixed MEMs):
  identical captured source closure apart from the six MEM contents (35/35
  non-MEM source hashes identical, exactly the six MEM hashes differ); identical
  build binding, ROM layout, blackboxes (0), and BRAM footprint (1,080 RAMB18E2 /
  0 RAMB36E2 / 1,080 map RAM18); **identical post-synthesis timing** (WNS
  +1.417 ns, TNS 0, WHS -0.047 ns, WPWS +1.958 ns, same worst setup and hold
  paths). Weight-dependent constant propagation moves the remaining counts by
  <= 1.05 %: LUT 235,767 -> 235,657 (-0.047 %), FF 176,072 -> 176,195
  (+0.070 %), DSP 1,622 -> 1,639 (+17). No architectural resource (BRAM,
  interface, engine, lane, pipeline) changes.
* RTL co-simulation with both MEM sets (Vivado XSim 2025.2, 12 frames,
  saturated traffic, both PASS): **per-frame cycle counters are identical
  element-by-element for all 12 frames**, as are the frontend-to-output cycle
  vector and all protocol/overlap counters; only the checkpoint/MEM hashes and
  the numerical outputs differ. This empirically confirms the structural
  cycle-count invariance.

## 6. Discussion and honest limitations

* **Why does the mixed model still degrade with delay spread?** It does, by
  6.9 dB from A to F (3.96 dB from B to F). Part of that is intrinsic task
  difficulty: the 52-tone L-LTF observation has to identify a much longer
  multipath response for E/F, and the LS baseline (which is delay-spread
  agnostic but uniformly poor) cannot be used as a proxy for the achievable
  bound. The zero-shot model degrades 9.0 dB over the same span, so mixed
  training removes roughly half of the delay-spread sensitivity and, more
  importantly, restores high-SNR exploitation. A per-profile specialist upper
  bound is not part of this campaign and remains future work.
* **Why is there a small in-domain cost on B?** The mixed model sees 9,000 B
  training pairs instead of 54,000; the 0.98 dB loss on B is the price of
  covering six distributions with one weight set. If B-only deployment is
  acceptable, the published model remains the best choice on B.
* **Model A**: A is a flat single-path channel and is in both training domains;
  the mixed model is 1.38 dB better because it trains on A explicitly.
* **Approximate front end**: data are generated by the published approximate
  receiver front end (INT16 ADC, LUT rotations, approximate FFT, noisy-detection
  control replay), not an RTL simulator; the same approximation is used for
  training and evaluation, but absolute NMSE values should not be compared to
  full-PHY measurements.
* **No PER/BER in this campaign**: the frozen full-receiver PER pipeline is not
  re-run with A-F channels. The NMSE result is the channel-estimation result;
  whether the downstream equalizer translates the 1-3.5 dB CE gain one-to-one is
  not measured here.
* **Static channels**: packet-static NLOS 10 m SISO TGn PDPs; no within-packet
  Doppler, no measured RF.
* **Hardware**: architecture/export equivalence and a synthesis-only
  weight-content invariance comparison; no new board measurement. Published
  board numbers remain the TGn-B ones.
* **Single training seed**: both arms use seed 11, the frozen paper recipe. The
  B-only arm reproduces the published checkpoint exactly, so that arm carries the
  paper's reproducibility budget; between-seed variation of the mixed arm is not
  measured in this campaign. The differences reported here (0.98-3.45 dB per
  profile) are far larger than the ~1e-3 dB tensor-level reproducibility
  difference, but a multi-seed study would be required to attach a
  training-seed confidence interval.

## 7. Artifact map

| artifact | content |
|---|---|
| [figures/](../figures/) fig1-fig6 | headline multi-panel figure, NMSE vs profile (SNR bands), NMSE vs SNR panels, headline vs delay spread, gain bars, per-dilation weight flips |
| [eval/af_test_analysis/](../eval/af_test_analysis) | analyzer tables (`table_model_macro.csv`, `table_model_snr.csv`), per-SNR bootstrap CIs |
| [eval/af_test_analysis/paper/](../eval/af_test_analysis/paper) | paper tables (`table1_macro_nmse.{csv,md,tex}`, `table2_gains`), regression JSON, headline figures |
| [eval/af_test/](../eval/af_test) | frozen evaluator outputs: summary.csv, per_sample_errors.csv, predictions.npz, manifests |
| [eval/weight_adaptation_paper_vs_mixed/](../eval/weight_adaptation_paper_vs_mixed) | weights-only adaptation measurement |
| [eval/arch_independence/](../eval/arch_independence) | architecture/export/RTL audit (canonical run `20261123_paper_model_vs_mixed_af_v3`) |
| [eval/hw_synth/](../eval/hw_synth) | two-weight-set OOC synthesis comparison and RTL co-simulation |
| [eval/repro_b/](../eval/repro_b), [eval/repro_train/](../eval/repro_train) | reproduction checks |
| data/mixed/ (`data/mixed`, not tracked), banks/ (`banks`, not tracked) | datasets and channel banks with manifests and hashes |
| [runs/mixed_af/](../runs/mixed_af), [runs/b_only_control/](../runs/b_only_control) | training runs, checkpoints, validation histories |
