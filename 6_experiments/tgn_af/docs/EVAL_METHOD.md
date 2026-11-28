# Evaluation method: multi-profile TGn channel-estimation NMSE analysis

Campaign: TGn-B zero-shot vs mixed A-F training generalization study
(workspace: <WS>, campaign: results/tgn_generalization_20261123).

This document fixes the metric, uncertainty, profile-label and test-split
conventions used by the campaign evaluation so that every reported number can be
traced to a frozen evaluation run and recomputed by the analysis tool.

Scope: channel-estimation (CE) accuracy only, on the 52 active legacy L-LTF
tones. No DATA/HT channel, no demodulation, no decoding, no BER/PER claim follows
from this metric. The published full-PHY PER campaign is a separate C++/RTL
result and is not reproduced here.

## 1. NMSE definition

The reference is href, the noiseless dual-L-LTF pair-average channel of the
evaluation dataset, in the same receiver units and reference plane as the
checkpoint's training domain (declared in the dataset metadata as
reference_plane / target_definition / snr_definition). The evaluator refuses a
dataset whose declared domain differs from the checkpoint's unless
--allow-domain-shift is given; that flag must not be used to present
cross-domain numbers as the published metric.

1. Active tones: exactly the 52 legacy L-LTF tones in natural FFT order,
   indices 1..26 and 38..63 (mask = [1:27] + [38:] of a 64-point FFT). DC and the
   three guard/null tones are excluded.
2. Per-sample linear NMSE (dimensionless):

       nmse_i = sum_{k in active} |Hhat_i[k] - Href_i[k]|^2
                / sum_{k in active} |Href_i[k]|^2

   Computed in float64 from the model prediction and the stored reference.
3. Per-SNR aggregation: the LINEAR MEAN over the samples at that SNR, then
   converted to dB:

       linear_mean_nmse_db = 10*log10( mean_i(nmse_i) )

   This is not the mean of per-sample dB values. The analysis table also reports
   mean_sample_nmse_db (mean of per-sample dB), median_nmse_db and p95_nmse_db
   (10*log10 of the linear median / 95th percentile) for shape diagnostics; the
   per-SNR headline number and the macro are always the linear-mean convention.
4. Macro NMSE: equal-SNR weighting, independent of how many samples each SNR
   contributes:

       macro_linear = mean over SNR levels s of linear_mean_s
       macro_db     = 10*log10( macro_linear )

   For the published TGn-B test set this is the mean over the nine set points
   0,5,10,15,20,25,30,35,40 dB. If a profile is missing some SNR points, the
   macro is taken over the SNR levels that profile actually has (recorded in the
   snr_count / snr_levels columns of table_model_macro.csv), so partial-coverage
   profiles are never silently weighted by zero samples.
5. High-SNR view: the recorded published campaign also reports a macro over
   SNR >= 25 dB (25/30/35/40 dB, 6,144 of 13,824 test samples). The analysis
   tables are per-SNR so this view is recomputed from table_model_snr.csv when
   needed (mean of those four per-SNR linear means, then dB).
6. Reporting floor: exact zero errors are retained as zero in linear space and
   displayed at a floor of -300 dB (DB_FLOOR = -300.0) to keep logarithms finite.

## 2. Uncertainty: clustered bootstrap over physical channel_id

Every confidence interval is a percentile 95% interval from a clustered
bootstrap over the physical channel identity, following the frozen convention in
3_simulation/paper_experiments/metrics.py (paired_cluster_interval), re-implemented
standalone in scripts/eval/analyze_multiprofile.py:

* The resampling unit is channel_id (a physical channel / CIR realization), not
  the sample. A channel reused across SNR points (or across methods) stays
  together, so the interval does not pretend that repeated observations of the
  same channel are independent.
* Each resample draws channels with replacement and evaluates the
  ratio-of-sums mean over the resampled counts, which preserves the sample-mean
  NMSE (a plain mean of resampled channel means would not, when clusters have
  unequal counts).
* Defaults: 1,000 repetitions, seed 20261002, confidence 0.95.
* Scope: this interval measures test-channel sampling uncertainty only. It is
  not training-seed variance, not an interval over datasets, and not a
  cross-validation estimate.
* Degenerate groups: fewer than two independent channels, or 0 repetitions,
  produce an empty interval (columns left blank) rather than a fabricated one.

## 3. Profile-label convention and TGn model mapping

The lead's multi-profile datasets use the labels tgn_a, tgn_b, tgn_c, tgn_d,
tgn_e, tgn_f (one profile label per TGn model). Longer variants such as
tgn_a_nlos are also understood.

| model letter | profile label (convention) | RMS delay spread (ns) |
|---|---|---|
| A | tgn_a | 0.0 |
| B | tgn_b | 15.6 |
| C | tgn_c | 33.4 |
| D | tgn_d | 50.0 |
| E | tgn_e | 99.0 |
| F | tgn_f | 148.9 |

The RMS delay spreads are the campaign convention used for figure annotation,
not a re-derivation from the generated channel banks.

The analysis tool resolves each profile label as follows, most specific first:

1. an explicit entry in the --profile-map JSON (exact normalized key, then the
   longest map key that is a prefix of the label, e.g. tgn_b for tgn_b_nlos);
2. otherwise a built-in label heuristic: the first letter that follows tgn /
   tgn_model with a non-letter boundary (tgn_c_nlos -> C), or a bare letter;
3. otherwise the label is kept but plotted with model letter "?" and RMS delay
   spread "n/a". Such profiles never abort the analysis; they appear in the
   tables and figures as unmapped and are listed in the manifest warnings.

An optional ready-made mapping for the campaign is
scripts/eval/profile_map_tgn_af.json (the same six entries shown above).
If a dataset distinguishes e.g. LOS and NLOS variants of one TGn model, either
use one label per letter or accept that each label becomes its own x position
(model_letter repeats); the tool does not merge distinct labels.

## 4. Evaluation-run directory contract (tool input)

Each run directory must contain per_sample_errors.csv written by
3_simulation/run_eval.py (paper_experiments/evaluate.py), with at least:

    sample_id, channel_id, profile, snr_db, <method>:linear_nmse

One column per evaluated method; ls (dual-L-LTF average baseline) is always
present, and each checkpoint appears under the --method-name passed to
run_eval.py. Run directories should also keep the evaluator's manifest.json
(dataset hash, checkpoint hash, domain audit), because the analysis manifest
records its own hashes and the two together are the provenance chain.

Multiple run directories may be analysed together (e.g. one run per trained
model over the same multi-profile dataset, or one run per profile dataset). The
tool concatenates them, warns about method columns missing from some runs, and
de-duplicates rows that appear in more than one run (key: sample_id + profile +
method, first run wins) so that a shared LS baseline is never counted twice.
Rows whose duplicated values actually differ are reported as conflicts in the
analysis manifest.

## 5. Analysis tool

scripts/eval/analyze_multiprofile.py (standalone: numpy + matplotlib only, no
import of the running evaluation stack).

~~~~
python scripts/eval/analyze_multiprofile.py
    --runs eval/<stage>/<run_a> eval/<stage>/<run_b>
    --methods ls RG-BRN mixed_model
    --reference-method ls
    --profile-map scripts/eval/profile_map_tgn_af.json
    --snr-bands 0-15,20-40          # optional: split the profile figure by SNR band
    --out eval/<stage>/analysis_<name>
~~~~

Outputs in the NEW --out directory (refused if it already exists):

* table_model_snr.csv: profile, model_letter, rms_delay_spread_ns, method,
  snr_db, count, linear_mean_nmse_db, mean_sample_nmse_db, median_nmse_db,
  p95_nmse_db, nmse_ci_low_db, nmse_ci_high_db (95% clustered bootstrap),
  unique_channels, bootstrap_repetitions, plus the source method column and
  profile display name.
* table_model_macro.csv: per profile per method equal-SNR macro
  (macro_linear_nmse, macro_linear_nmse_db, snr_count, snr_levels, sample_count,
  unique_channels) and, when --reference-method is supplied,
  reference_method, delta_vs_ref_db (= method dB - reference dB) and
  gain_vs_ref_db (= reference dB - method dB, positive = better than reference).
* fig_nmse_vs_profile.png/.pdf: NMSE dB versus TGn model letter (A..F when all
  six are present), each x tick annotated with the RMS delay spread, one line per
  method; with --snr-bands one line per method and band (bands e.g. 0-15 and
  20-40 dB), which exposes whether a model advantage is low- or high-SNR.
  Matplotlib Agg, colour-blind-friendly Okabe-Ito colours, dpi >= 200, tight
  bounding box, sized for one-column width.
* fig_nmse_vs_snr_panels.png/.pdf: one panel per method, one curve per profile
  letter, x = SNR (dB), y = NMSE (dB, linear mean).
* analysis_manifest.json: input run dirs, per-sample file SHA-256, method
  columns and labels, profile mapping used (with source: profile_map /
  label_heuristic / unmapped), default RMS-spread table, SNR levels and bands,
  bootstrap settings, duplicate/conflict counts, warnings, output SHA-256s and
  the metric-convention statement.

The tool is deterministic (fixed bootstrap seed); re-running it on identical
inputs reproduces identical tables and figures. The manifest records the tool
file's SHA-256, so a table can be tied to the exact analysis code.

Campaign integration: the lead's wrapper scripts/eval/run_eval_campaign.py calls
the frozen evaluator on the combined A-F test dataset with method columns
ls, RG-BRN-TGnB (published TGn-B model), RG-BRN-Bonly (TGn-B-only control) and
RG-BRN-MixedAF (mixed A-F model). Analyse that run directory directly, e.g.:

    python scripts/eval/analyze_multiprofile.py
        --runs eval/<stage>/<campaign_eval_run>
        --methods ls RG-BRN-TGnB RG-BRN-Bonly RG-BRN-MixedAF
        --reference-method ls
        --profile-map scripts/eval/profile_map_tgn_af.json
        --snr-bands 0-15,20-40 --out eval/<stage>/analysis_af

Method columns are auto-detected from per_sample_errors.csv, so no rename is
needed; the memory of which checkpoint produced which column is the evaluator's
manifest.json plus the campaign_eval_manifest.json written by that wrapper.

## 6. Test-split discipline (mandatory rule)

The test split is NEVER used for checkpoint selection, early stopping,
hyperparameter tuning, architecture choice, SNR weighting, or any other training
or model-selection decision. It is used exactly once per frozen model, for final
evaluation.

* The published V3 checkpoint (2_training/checkpoints/paper_model/model.pt) was
  selected at epoch 40 by minimum validation mean-linear NMSE and evaluated on
  the 13,824-pair test set afterwards; the published evaluation manifest records
  the checkpoint SHA-256 and the test-only scope.
* For this campaign the mixed A-F model must be selected on its own validation
  split (same rule: minimum validation mean-linear NMSE), never on the A-F test
  split. The zero-shot TGn-B model is the frozen upstream checkpoint and is not
  re-selected on this campaign's data.
* Training/validation/test channel identities must be disjoint (generated from
  split-specific physical channel seeds and audited by channel fingerprints and
  the data_identity.npz files). The evaluator's identity audit refuses a test
  set that overlaps a checkpoint's recorded training/validation identities.
* The A-F test datasets are generated once, documented with a manifest
  (dataset SHA-256, seed, channel bank, reference plane, target and SNR
  definitions), and then treated as frozen evidence. Do not regenerate,
  cherry-pick, or filter test samples after inspecting model results.
* Evaluation is inference only: no fine-tuning, no per-profile calibration, no
  test-time adaptation, and no per-model choice of SNR subset. The LS baseline
  is computed by the evaluator from the same dataset, never fitted on test.

## 7. Reproduced published TGn-B baseline (Part 1 evidence)

Two fresh GPU evaluations of the published checkpoints on the recorded TGn-B
test dataset (results/receiver_tgnb_v3_20261008/data/test/dataset.npz,
SHA-256 ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d,
13,824 samples = 1,536 per SNR x 9 SNR points) reproduce the frozen published
evaluation bit-for-bit:

| method | published label | macro NMSE (dB) | high-SNR >=25 dB (dB) |
|---|---|---|---|
| paper_model (V3 TGn-B) | tgnb_adapted | -22.56585615986338 | -35.26613276350855 |
| warm_start | retained_receiver_v2 | -20.302067734487828 | -33.75358775769561 |
| LS dual-L-LTF baseline | ls | -11.906135095170868 | -33.18102850497612 |

* Fresh runs: eval/repro_b/paper_model__existing_b_test and
  eval/repro_b/warm_start__existing_b_test (cuda, threads 2, bootstrap 1000,
  --save-predictions).
* Comparison: eval/repro_b/REPRO_B_COMPARISON.md and .csv (36 checked rows,
  0 numeric failures). Per-sample linear NMSE is identical (max |diff| = 0.0) on
  all 13,824 samples for both models and for LS.
* Recorded published values: results/receiver_tgnb_v3_20261008/evaluation/
  (macro_summary.csv, summary.csv, high_snr_summary.csv,
  per_sample_errors.csv, evaluation_manifest.json); manuscript cross-check
  docs/paper/earlier_draft/tgnb_nmse_figure_revision.json (neutral name; that draft is not shipped)
  (macro_nmse_db: ls -11.906135095170868, tgnb_adapted -22.56585615986338).
* Baseline relation: the TGn-B model gains +10.659721064692512 dB macro over LS.
  At high SNR the relation reverses: LS is ahead at 35 dB (-38.0805 vs -38.0418)
  and 40 dB (-41.6311 vs -40.5571), so a mixed-trained model that is to improve
  the macro must also be checked for the high-SNR crossover, not just at the
  macro level. The warm-start initialization is consistently weaker than the
  TGn-B-adapted checkpoint (-20.3021 dB macro).

Note the portable checkpoint copies shipped in the frozen repository
(SHA-256 3d531722... for paper_model, 6c91310c... for warm_start) are documented
exact-tensor copies of the published source serializations
(b329c62f... and 2d4eedd8...); the exact per-sample equality establishes the
equivalence end-to-end for the CE metric.

## 8. Boundaries and non-claims

* This is a CE NMSE reproduction and a multi-profile CE analysis. It does not
  reproduce or extend the paper PER/BER curves, does not constitute a board
  measurement, and says nothing about RF, timing closure or power.
* Cross-profile A-F numbers are only comparable when the datasets share the
  checkpoint's declared reference plane, target definition and SNR definition
  (the evaluator enforces this on the declared metadata).
* The bootstrap intervals are conditional on the generated test channel
  realizations; they are not intervals over TGn model ensembles or deployment
  channels.
* Synthetic fixture under eval/repro_b/selftest/ is test scaffolding only and
  is explicitly labelled SYNTHETIC -- NOT A RESULT.
