# TGn-B published-evaluation reproduction (Part 1)

Generated 2026-11-23T06:26:08.798427+00:00 by compare_repro_b.py.

## Conclusion

PASS: every checked numeric quantity matches the frozen published evaluation.

* Published artifacts: <WS>/results/receiver_tgnb_v3_20261008/evaluation (manifest SHA-256 cfcf875d92560dac031d2b5494ad89438a73870807c4fb08e1da112c3797cf19)
* Fresh runs: 6_experiments/tgn_af/eval/repro_b
  * paper_model per_sample_errors.csv SHA-256 edf8676eeff1c006e07fe5ed2eaafbcd54be6972a784a9095871885e856851cd
  * warm_start  per_sample_errors.csv SHA-256 5b43e61343dde5056e828786437bb554d73ee3b545e9828120a9ce63b831ca33
* Reproduced dataset SHA-256 ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d (published ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d)
* Metric: per-sample linear NMSE on the 52 active tones, linear-mean per SNR then 10*log10; macro = 10*log10(mean over the 9 SNR levels of the per-SNR linear means)

## Macro NMSE (dB, equal-SNR, 9 SNR levels, 13,824 samples)

| repro method | published method | repro macro dB | published macro dB | delta dB |
|---|---|---|---|---|
| RG-BRN | tgnb_adapted | -22.56585615986338 | -22.56585615986338 | 0.0 |
| warm_start | retained_receiver_v2 | -20.302067734487828 | -20.302067734487828 | 0.0 |
| ls | ls | -11.906135095170868 | -11.906135095170868 | 0.0 |

The LS baseline reaches -11.906135095170868 dB macro, so the TGn-B model improves by 10.659721064692512 dB macro over LS on this test set (published gain 10.659721064692512 dB).

## Per-SNR linear-mean NMSE (dB), repro / published

| SNR (dB) | ls | RG-BRN | warm_start |
|---|---|---|---|
| 0.0 | -4.012586815008671 / -4.012586815008671 | -15.268584896055437 / -15.268584896055437 | -13.07823072231999 / -13.07823072231999 |
| 5.0 | -9.009668005604754 / -9.009668005604754 | -19.536627490816382 / -19.536627490816382 | -17.112074425392244 / -17.112074425392244 |
| 10.0 | -14.048800004506873 / -14.048800004506873 | -23.454791612297228 / -23.454791612297228 | -20.94467082882609 / -20.94467082882609 |
| 15.0 | -19.036929255216393 / -19.036929255216393 | -26.716601527922702 / -26.716601527922702 | -24.307138078314697 / -24.307138078314697 |
| 20.0 | -24.056708736608584 / -24.056708736608584 | -29.341794503340687 / -29.341794503340687 | -27.340456495456632 / -27.340456495456632 |
| 25.0 | -28.95210464803884 / -28.95210464803884 | -32.048713933096764 / -32.048713933096764 | -30.366018028182605 / -30.366018028182605 |
| 30.0 | -33.70849092308243 / -33.70849092308243 | -34.93666536724892 / -34.93666536724892 | -33.49977833719655 / -33.49977833719655 |
| 35.0 | -38.08046584847614 / -38.08046584847614 | -38.041773459860785 / -38.041773459860785 | -36.801803191423964 / -36.801803191423964 |
| 40.0 | -41.63108498125232 / -41.63108498125232 | -40.55712801854013 / -40.55712801854013 | -39.55974585202168 / -39.55974585202168 |

## High-SNR macro (SNR >= 25 dB, 6,144 samples)

| repro method | published method | repro dB | published dB | delta dB |
|---|---|---|---|---|
| RG-BRN | tgnb_adapted | -35.26613276350855 | -35.26613276350855 | 0.0 |
| warm_start | retained_receiver_v2 | -33.75358775769561 | -33.75358775769561 | 0.0 |
| ls | ls | -33.18102850497612 | -33.18102850497612 | 0.0 |

Above ~30 dB the dual-L-LTF LS average overtakes the V3 network: published per-SNR values give LS -38.08046584847614/-41.63108498125232 dB versus -38.041773459860785/-40.55712801854013 dB for the TGn-B model at 35/40 dB. The network advantage is concentrated below 30 dB and in the macro metric.

## Per-sample equality

| repro method | published method | aligned samples | max |diff| (linear NMSE) | samples differing |
|---|---|---|---|---|
| ls | ls | 13824 | 0.0 | 0 |
| RG-BRN | tgnb_adapted | 13824 | 0.0 | 0 |
| warm_start | retained_receiver_v2 | 13824 | 0.0 | 0 |

Exact per-sample equality over all 13,824 test samples is the strongest form of this reproduction: the same checkpoint tensors, dataset, normalization and target plane produced numerically identical errors.

## Commands

Written with the paths of this repository (repository root; TGn-B test set of the asset `data_tgnb_v3`); the recorded
run used the same options with the research-workspace locations of the data, checkpoints and outputs.

~~~
python 3_simulation/run_eval.py --data work/data/test/dataset.npz --checkpoint 2_training/checkpoints/paper_model/model.pt --method-name RG-BRN --out work/repro_b/paper_model__existing_b_test --device cuda --threads 2 --bootstrap 1000 --save-predictions
python 3_simulation/run_eval.py --data work/data/test/dataset.npz --checkpoint 2_training/checkpoints/warm_start/model.pt --method-name warm_start --out work/repro_b/warm_start__existing_b_test --device cuda --threads 2 --bootstrap 1000 --save-predictions
~~~

The recorded comparison was produced by `scripts/eval/compare_repro_b.py` (campaign layout).

## Boundary

This reproduces the published CE NMSE numbers only. It is not a new measurement and does not reproduce the paper PER/BER curves. The test split is evaluation-only; it never participates in checkpoint selection or training.
