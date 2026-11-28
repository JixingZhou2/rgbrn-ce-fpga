# TGn A-F delay-spread generalization campaign: design record

Status: design locked and executed 2026-11-23; data, both training arms, the
A-F evaluation and the architecture-independence evidence are complete. This
document records the locked experimental design; metric values live in
RESULTS.md and the JSON/CSV evidence files referenced there.

## Question

The deployed RG-BRN (mixed-dilation binary residual network, 7 residual blocks,
8 dilated branches per convolution, 181,479 parameters) was fine-tuned on
TGn Model-B (RMS delay spread 15.6 ns, 9 paths, 80 ns maximum delay). Does the
same network, with no architectural change, keep working when the propagation
environment changes to TGn Models A/C/D/E/F (RMS delay spreads 0 / 33.4 / 50.0 /
99.0 / 148.9 ns, up to 1,050 ns maximum delay)?

Two questions are separated deliberately:

1. **Zero-shot transfer**: how far does the published TGn-B model degrade when
   the test channel is A/C/D/E/F instead of B? (No retraining, no test-time
   adaptation, no calibration.)
2. **Distribution coverage**: can one weight set trained on a mixed A-F
   distribution be accurate on all six profiles, including the longest delay
   spreads? This is the question that exercises the mixed-dilation branches:
   longer delays require longer effective receptive fields.

## TGn profile table (MATLAB R2026a, WLAN Toolbox 26.1, this host)

Values are read from _probe_tgn_models.json (scripts/probe_tgn_models.m) and
asserted by both the MATLAB banker and the Python packager before any sample is
accepted.

| Model | paths | RMS delay spread | max delay | fractional-delay filter | filter delay |
|---|---|---|---|---|---|
| A | 1 | 0.0 ns | 0 ns | 1 x 1 | 0 |
| B | 9 | 15.648 ns | 80 ns | 9 x 17 | 7 |
| C | 14 | 33.433 ns | 200 ns | 14 x 19 | 7 |
| D | 18 | 49.953 ns | 390 ns | 18 x 23 | 7 |
| E | 18 | 98.990 ns | 730 ns | 18 x 30 | 7 |
| F | 18 | 148.918 ns | 1,050 ns | 18 x 33 | 7 |

The literature quoting 15/30/50/100/150 ns is the standardized PDP RMS delay
spread; the table above is the exact value computed from the toolbox PDPs.
Channel configuration is otherwise identical to the published TGn-B recipe:
20 Msps, 5.25 GHz, NLOS 10 m, SISO, zero environmental speed, ensemble path-gain
normalization, no per-realization normalization, complete fractional-delay FIRs
retained (no integer-delay rounding).

## Data generation

The frozen TGn-B dataset generator is not modified. This campaign adds a
profile-parameterized sibling:

* scripts/bank/matlab/tgn_multiprofile_bank.m - static `wlanTGnChannel` bank for
  one DelayProfile, asserting the pinned path count, delays, filter shape and
  filter delay; it also proves full-channel equivalence at nine audit seeds.
* scripts/bank/gen_multiprofile_bank.py - request provenance, chunk audit,
  independent Python FIR replay, NPZ packaging. Candidate seed ranges are
  disjoint per model and per split.
* scripts/data/multiprofile_receiver_data.py - the published approximate
  receiver front end (INT16 ADC round-even saturation, LUT rotations, approximate
  FFT, noisy-detection control replay, noiseless labels) applied to a chosen TGn
  bank. The generated samples are the same receiver-domain CE pairs used to train
  the published model, so the comparison is apples-to-apples.
* scripts/data/gen_multiprofile_dataset.py - per-model train/val/test datasets.
* scripts/data/build_combined_datasets.py - concatenates A-F into one mixed
  train/val/test set, checks profile/SNR balance, validates the frozen dataset
  schema and proves train/val/test disjointness by channel identity AND physical
  CIR fingerprint.

Quotas per profile: 9,000 train / 1,152 val / 2,304 test accepted pairs
(1,000 / 128 / 256 per SNR at the nine SNR points 0..40 dB step 5 dB). The
concatenated sets are therefore 54,000 / 6,912 / 13,824 pairs - exactly the
published TGn-B training budget and test-set size. Candidate banks carry 5x the
accepted quota; measured acceptance is 68-72 percent for every profile,
including Model-F, so the retained sample statistics are not affected by bank
exhaustion.

Every profile uses the same 96 published transmitter waveform templates and the
same waveform-selection and noise draws are keyed independently per channel.

## Training arms

Both arms start from the bundled synthetic warm-start checkpoint and use the
frozen fine-tuning recipe verbatim: 40 epochs, Adam, cosine schedule, batch 128,
lr 5e-5, seed 11, sample-linear NMSE + equalization-sensitivity proxy (0.1) +
high-SNR excess-residual penalty (0.05, threshold 25 dB), checkpoint selection
on minimum validation linear-mean NMSE. The only difference is the training
distribution:

| arm | train / val | purpose |
|---|---|---|
| b_only_control | published TGn-B split, 54,000 / 6,912 | same-recipe B-only control; also a reproduction test of the published training recipe |
| mixed_af | mixed A-F, 54,000 / 6,912 (9,000 per profile) | the adaptation candidate |

The published checkpoint (2_training/checkpoints/paper_model/model.pt) is also
evaluated as a frozen asset; it is never retrained here. Test data is never used
for checkpoint selection, early stopping or calibration.

## Evaluation

* One combined A-F test set (13,824 pairs, 2,304 per profile, 256 per profile and
  SNR) is used for every method.
* Frozen evaluation semantics: per-sample linear NMSE against `href` on the 52
  active tones; per-SNR and equal-SNR macro aggregation in dB; LS dual-L-LTF
  baseline; clustered percentile bootstrap over physical channel IDs.
* The evaluator's identity audit is kept enabled: no checkpoint may share a
  channel identity or CIR fingerprint with the test set, and the dataset
  reference plane / target definition / SNR definition must match the checkpoint
  training domain.
* Each profile is outside the training support of the B-only checkpoints; this is
  recorded explicitly, not treated as an error.

## Architecture-independent adaptation

The hardware claim is deliberately narrow and separated from the learning
result: the deployed RG-BRN architecture, RTL data path, memory layout,
quantization scheme and cycle structure are unchanged between training domains.
Adapting the model to A-F changes only the learned weight values (binary signs
plus batch-norm/PReLU affine parameters) that initialize the on-chip weight
memory. Evidence:

* scripts/analysis/weight_adaptation.py - proves identical model_config, tensor
  count/shape/dtype and export layout for reference vs adapted checkpoints, and
  quantifies the weights-only delta (binary sign-flip fraction per block, per
  convolution and per dilation branch).
* docs/ARCH_INDEPENDENCE.md - export-level and RTL-level audit of what changes
  (weight memory content) and what does not (RTL sources, configs, constraints,
  interface, arithmetic, cycle counts).
* No new bitstream was synthesized or measured for the mixed model in this
  campaign. If weights are ROM-initialized, a rebuild with new MEM contents is
  required, but it is not an RTL redesign and does not change the architecture,
  the interface, the resource type budget or the cycle count. This boundary is
  stated explicitly in the results summary.

## Reproduce

    python -B scripts/bank/gen_multiprofile_bank.py --out banks/TGn-A --model TGn-A --matlab <matlab.exe>
    python -B scripts/data/gen_multiprofile_dataset.py --waveform-manifest <waveforms>/manifest.json \
        --bank-root banks --out data/per_profile --counts 9000 1152 2304
    python -B scripts/data/build_combined_datasets.py --per-profile-root data/per_profile --out data/mixed
    python -B scripts/train/run_training.py --arms b_only_control mixed_af
    python -B scripts/eval/run_eval_campaign.py --out eval/af_test
    python -B scripts/eval/analyze_multiprofile.py --runs eval/af_test \
        --methods ls RG-BRN-TGnB RG-BRN-Bonly RG-BRN-MixedAF --reference-method ls \
        --profile-map scripts/eval/profile_map_tgn_af.json --snr-bands 0-15,20-40 --out eval/af_test_analysis

## Claim boundaries

* Approximate receiver front end (quantized LUT rotations, approximate FFT), not
  an RTL simulator; the same approximation is used for training and evaluation.
* Packet-static NLOS 10 m SISO TGn channels; no within-packet Doppler, no
  measured RF capture.
* This campaign reports channel-estimation NMSE, not end-to-end PER/BER. The
  frozen repository's full-receiver PER pipeline is not re-run with A-F channels.
* Hardware evidence is architecture/export equivalence, not a new board
  measurement. The published board measurements remain the TGn-B ones.
