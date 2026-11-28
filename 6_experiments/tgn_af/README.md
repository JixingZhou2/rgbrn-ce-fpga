# TGn A-F delay-spread study: zero-shot generalisation and mixed-profile adaptation

Paper claim supported (Sec. VI-G, Fig. 8): the RG-BRN channel estimator that was fine-tuned on TGn Model-B degrades
monotonically with the RMS delay spread of the channel (macro NMSE -23.17 dB on A, -22.56 dB on B, -14.17 dB on F); training the **same architecture** on a mixed
TGn A-F distribution (same recipe and seed, 40 epochs from the same warm start) gives -19.97 dB on the A-F macro against -17.58 dB (+2.39 dB), and 15,227 of the 172,032 binary weights (8.85 %) change sign.
A new weight set is a re-synthesis of the same RTL with six different parameter MEM images (the weights are compile-time constants): architecture, block design and schedule are unchanged,
and the co-simulation cycle counters are identical. The final PS-containing ZCU102 builds close at 200/100 MHz
with both weight sets. The paired board replay independently confirmed 1,909 versus 2,207 packet errors
on 4,800 packets per weight set and exact mixed-weight CSI read-back. See the
[final PS board record](../../5_board/ps/README.md) and the [covariance estimator comparison](../af_baselines/README.md).

Campaign date 2026-11-23; every number below is read from a file of this folder (cited in brackets) unless another folder is named.

## Result in numbers

Macro NMSE (equal-SNR mean of the per-SNR linear means, dB; 2,304 test pairs per profile = 256 per profile and SNR; 9 SNR points 0..40 dB)
[`eval/af_test_analysis/paper/table1_macro_nmse.csv`, `docs/RESULTS.md`]:

| TGn profile (RMS delay) | LS | TGn-B trained (zero-shot) | Mixed A-F trained | gain of mixed |
|---|---|---|---|---|
| A (0.0 ns) | -11.85 | -23.17 | -24.55 | +1.38 |
| B (15.6 ns) | -11.86 | -22.56 | -21.58 | -0.98 |
| C (33.4 ns) | -11.90 | -19.61 | -20.64 | +1.03 |
| D (50.0 ns) | -11.94 | -17.66 | -19.79 | +2.14 |
| E (99.0 ns) | -11.99 | -15.53 | -18.67 | +3.15 |
| F (148.9 ns) | -11.99 | -14.17 | -17.62 | +3.45 |
| A-F macro | -11.92 | -17.58 | -19.97 | +2.39 |

* Zero-shot loss A to F: 9.00 dB, 0.062 dB/ns, R^2 = 0.90 (`eval/af_test_analysis/paper/regression.json`); at SNR >= 25 dB the Model-F
  NMSE of the TGn-B model (-25.93 dB) is 7.4 dB worse than LS (`docs/RESULTS.md`).
* Mixed training (identical recipe: seed 11, 40 epochs, batch 128, lr 5e-5, warm start of the paper model; 54,000 training pairs): high-SNR spread across A-F
  falls from 9.3 dB to 2.5 dB; the high-SNR gap to LS is at most 1.0 dB (`docs/RESULTS.md`).
* Weight-level adaptation: 15,227 of 172,032 binary weights change sign (8.85 %); the flip fraction of the second convolution grows with dilation
  (7.61 % at d=6 to 10.07 % at d=16) (`eval/weight_adaptation_paper_vs_mixed/weight_adaptation.json`).
* Architecture and hardware: identical architecture (a 249-tensor state dict with 181,479 elements, 179,544 trainable parameters) and
  six-MEM export layout (56 of 56 self-checks, `eval/arch_independence/verification.json`); two out-of-context syntheses of the same RTL with the two MEM sets have identical BRAM footprint
  (1,080 RAMB18E2) and identical post-synthesis timing (WNS +1.417 ns / WHS -0.047 ns), but not identical logic: the weights are constants that the synthesis folds into the datapath, so
  LUT primitives differ by -110 (-0.05 %), FF primitives by +123 (+0.07 %) and DSP48E2 by +17 (1,639 against 1,622, +1.05 %) (`eval/hw_synth/comparison.csv`, `synth_*/build_result.json`);
  both RTL co-simulations report identical per-frame cycle counters (`eval/hw_synth/comparison.json`, `cosim_comparison.json`, `docs/SYNTH_WEIGHT_INVARIANCE.md`).
  The first routed PS-free build of the mixed weights (`../mixed_weights/`) has 218,012 LUT, 219,186 FF and 1,748 DSP48E2 against 217,928 / 218,881 / 1,731 for the TGn-B build (+84 / +305 / +17) and misses setup timing (WNS -0.172 ns); a second implementation of the same design meets all constraints (WNS 0.000 ns, `../timing_closure/`).
* Boundary: NMSE of the channel estimate (52 active tones, the published approximate receiver front end), packet-static NLOS 10 m SISO TGn channels from
  the standard power-delay profiles, one training seed (11) per weight set in the numbers of this folder, the first of three final-stage seeds (seeds 12 and 13 of both arms were trained and scored later: A-F macro standard deviation over the three seeds 0.044 dB for the TGn-B weights and 0.005 dB for the mixture weights, [`../seeds/`](../seeds/README.md)), a single set of 2,304 test pairs per profile (256 per profile and SNR point). There is no packet error rate in this folder: the board evidence of the adapted weights is in
  `../mixed_weights/` (bit-exact H read-back and PER on three TGn-B points) and `../board_af2/` (PER on all six profiles); the A-F main-stage outcomes (4,800 packets) and the CSI read-back of three cases were reproduced on a timing-closed mixture build ([`../board_tc/`](../board_tc/README.md)).
* The 8.4 dB of the manuscript (TGn-B to F) is the difference of the TGn-B-trained macro NMSE between profiles B and F (-22.56 and -14.17 dB: 8.39 dB, `docs/RESULTS.md`); A to F is 9.00 dB.

## What is tracked here

| Path | Content |
|---|---|
| `docs/` | campaign record of 2026-11-23: `CAMPAIGN_DESIGN`, `RESULTS`, `EVAL_METHOD`, `ARCH_INDEPENDENCE`, `SYNTH_WEIGHT_INVARIANCE` (historical records; the commands inside use the layout of the research workspace: see the path map below and the note at the head of the last two). The campaign's draft of manuscript text is not shipped. The campaign documents use the terms "weights-only" and "architecture-independent adaptation" for the difference between the two checkpoints; for the deployment the statement of the first paragraph applies (a re-synthesis of the same RTL) |
| `EVIDENCE.json` | machine-checked artefact manifest of the finished campaign (hashes, recomputed headline numbers); written by `scripts/verify_campaign.py` in the workspace, therefore it lists the large inputs (banks, datasets) by workspace-relative name |
| `figures/` | the six figures of the campaign as PDF and PNG (figure 5 as PNG only; its PDF twin is `eval/af_test_analysis/paper/fig_profile_delta.pdf`) |
| `eval/af_test/` | evaluation of LS and three checkpoints on the combined A-F test set: `summary.csv`, `macro_summary.csv`, `per_sample_errors.csv` (2.97 MB, the basis of all recomputation), manifests. `predictions.npz` (19 MB) is the release asset `tgn_af_eval_predictions` (extract here) |
| `eval/af_test_analysis/` | per-profile / per-SNR tables, bootstrap CIs, regression, paper tables (`paper/`), figures |
| `eval/arch_independence/` | checkpoint / export / RTL weight-path audit (JSON + CSV, latest run `LATEST_RUN.json`); the per-run export directories (12 MB) are regenerated by `scripts/arch/run_all.ps1` (into `work/arch_independence/`) |
| `eval/weight_adaptation_paper_vs_mixed/` | sign-flip statistics per tensor, branch and dilation |
| `eval/hw_synth/` | two-weight-set OOC synthesis comparison (`comparison.*`), RTL co-simulation comparison, MEM provenance (`params_*_provenance.json`), build records. The mixed MEM images themselves are `hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af/`. DCPs, Vivado logs and reports are not shipped (they embed host and path strings; 1.07 GB) |
| `eval/repro_b/`, `eval/repro_train/` | reproduction of the published TGn-B evaluation by the campaign evaluator, and of the published training run by the B-only control arm (tensor-for-tensor) |
| `runs/` | run records of the two training arms (`run_config.json` with data hashes, `summary.json`, `history.json`); the weights are in `2_training/checkpoints/tgn_af/` |
| `reference/` | `published_v3_history.json`, `published_v3_summary.json`: training history of the published TGn-B (V3) run, input of `verify_training_reproduction.py` |
| `scripts/analysis/` | paper tables and figures, weight-adaptation statistics, training-reproduction check |
| `scripts/eval/` | campaign evaluator (`run_eval_campaign.py`, wraps the frozen `3_simulation/paper_experiments/evaluate.py`), multi-profile analysis, reproduction comparison |
| `scripts/arch/` | architecture-independence audit pipeline (`run_all.ps1`) |
| `scripts/hw/` | parameter export, two-weight-set synthesis and co-simulation drivers, comparison scripts |
| `scripts/verify_campaign.py` | audit of the whole campaign; `--summaries-only` audits what git tracks |
| `scripts/campaign_paths.py` | repository-relative locations used by the scripts (no machine paths) |

Path map (workspace layout of the docs -> this repository): bank / dataset generators, `tgn_profiles.py`, probe -> `1_dataset_generation/tgn_af/`;
training launcher -> `2_training/tgn_af/`; `runs/<arm>/best.pt` + `data_identity.npz` -> `2_training/checkpoints/tgn_af/<arm>/` (portable form);
`banks/`, `data/` -> `work/tgn_af/` (release assets `tgn_af_banks`, `tgn_af_data_per_profile`, `tgn_af_data_mixed`); frozen upstream repository -> the repository root.
Placeholders such as `<WS>` / `<PYTHON>` inside tracked JSON and Markdown records mark workstation paths that were removed on purpose (`tools/scrub_paths.py`).

## Verify the recorded result without any asset (CPU, seconds)

```powershell
# 46 checks: per-sample CSV, headline arithmetic recomputed from raw per-sample ratios, analysis outputs, run records, docs
python -B 6_experiments/tgn_af/scripts/verify_campaign.py --summaries-only --out work/tgn_af_evidence.json
# the analysis tables are reproduced byte for byte from eval/af_test/per_sample_errors.csv
python -B 6_experiments/tgn_af/scripts/eval/analyze_multiprofile.py --runs 6_experiments/tgn_af/eval/af_test `
    --methods ls RG-BRN-TGnB RG-BRN-Bonly RG-BRN-MixedAF --reference-method ls `
    --profile-map 6_experiments/tgn_af/scripts/eval/profile_map_tgn_af.json --snr-bands 0-15,20-40 --out work/tgn_af_analysis
python -B 6_experiments/tgn_af/scripts/analysis/build_paper_tables.py --run 6_experiments/tgn_af/eval/af_test --out work/tgn_af_paper `
    --profile-map 6_experiments/tgn_af/scripts/eval/profile_map_tgn_af.json --methods ls RG-BRN-TGnB RG-BRN-Bonly RG-BRN-MixedAF --reference RG-BRN-TGnB
```

Status of these commands in the packaging session (run on the shipped files only): `verify_campaign.py --summaries-only` PASS (46 checks, headline identical to
`EVIDENCE.json`); `table_model_macro.csv`, `table_model_snr.csv`, `table1_macro_nmse.csv`, `table2_gains.csv`, `regression.json` and `table1_macro_nmse.tex`
are byte-identical to the tracked ones. The full `verify_campaign.py` (without `--summaries-only`) additionally needs the release assets (banks, datasets).

## Reproduce from raw data (needs MATLAB R2026a + WLAN Toolbox, a CUDA GPU, Vivado 2025.2 for the hardware evidence)

Run from the repository root; steps 1-3 live in other stages and are described in their READMEs.

1. channel banks and receiver-domain data (or the release assets `tgn_af_banks`, `tgn_af_data_*`): `1_dataset_generation/tgn_af/README.md`
2. training of the two arms (identical recipe, seed 11, 40 epochs): `python -B 2_training/tgn_af/run_training.py` (`--dry-run` prints the commands) and
   `2_training/tgn_af/make_portable_checkpoint.py`
3. evaluation on the combined test set, then analysis:
   ```powershell
   python -B 6_experiments/tgn_af/scripts/eval/run_eval_campaign.py --out work/tgn_af_eval --device cuda   # LS + published + B-only + mixed
   python -B 6_experiments/tgn_af/scripts/eval/analyze_multiprofile.py --runs work/tgn_af_eval ...         # arguments as above, but a new --out, e.g. work/tgn_af_eval_analysis
   ```
   Without `--checkpoint`, an arm comes from `work/tgn_af/runs/<arm>/` if such a run exists, else from the shipped checkpoint; the evaluator
   prints the files it uses and stops when such a run did not finish its 40 epochs (paused, interrupted or a plumbing run).
4. architecture-independence evidence: `powershell -File 6_experiments/tgn_af/scripts/arch/run_all.ps1 -CheckpointB 2_training/checkpoints/tgn_af/mixed_af/best.pt -LabelB mixed_af`
   (writes `work/arch_independence/`; the recorded `eval/` folder is refused as `-OutRoot`)
5. weight-content invariance (needs Vivado, about 1 h per synthesis). The three drivers write `work/tgn_af/hw_synth/` (or another folder below `work/` with `-OutRoot`):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File 6_experiments\tgn_af\scripts\hw\run_synth_build.ps1 `
       -Params hardware\openwifi-hw-cf2r2\channel_first\model\params_v3 -OutLeaf synth_v3_tgnb
   powershell -NoProfile -ExecutionPolicy Bypass -File 6_experiments\tgn_af\scripts\hw\run_cosim.ps1 `
       -Checkpoint 2_training\checkpoints\paper_model\model.pt -Label cosim_v3_tgnb
   # mixed arm (parameter export, co-simulation, synthesis): the run in work\tgn_af\runs\mixed_af if present, else the
   # shipped checkpoint (-Checkpoint names another); it waits for the V3 synthesis only if its record or a running build exists.
   # A rerun reuses the exported parameters and a passed co-simulation of the same checkpoint. A synthesis build or
   # staging folder, exported MEMs without their provenance file (an interrupted export), a co-simulation output without
   # such a PASS record and, while there is no co-simulation output, a Vivado without settings64.bat or a cosim_env made
   # from another version of the launcher stop it before the first step, with their names; parameters of another
   # checkpoint stop it at the export step
   powershell -NoProfile -ExecutionPolicy Bypass -File 6_experiments\tgn_af\scripts\hw\orchestrate_mixed_arm.ps1
   python -B 6_experiments\tgn_af\scripts\hw\compare_synth_builds.py --build-a work\tgn_af\hw_synth\synth_v3_tgnb `
       --build-b work\tgn_af\hw_synth\synth_mixed_af --out-json work\tgn_af\comparison.json --out-csv work\tgn_af\comparison.csv
   python -B 6_experiments\tgn_af\scripts\hw\compare_cosim.py --record-a work\tgn_af\hw_synth\build_records\cosim_cosim_v3_tgnb.json `
       --record-b work\tgn_af\hw_synth\build_records\cosim_cosim_mixed_af.json --out work\tgn_af\cosim_comparison.json
   ```
6. `python -B 6_experiments/tgn_af/scripts/verify_campaign.py` (full audit; writes `work/tgn_af/EVIDENCE.json` unless `--out` is given)

Outputs of a re-run go where `--out` or `-OutRoot` says. Run directly without such an option, the Python scripts write below `work/`: `scripts/hw/export_params.py` to `work/tgn_af/hw_synth/`, `hw/compare_synth_builds.py`, `hw/compare_cosim.py` and
`verify_campaign.py` to `work/tgn_af/`, the `scripts/arch/` audits to `work/arch_independence/`, `analysis/verify_training_reproduction.py` to `work/tgn_af/repro_train/` (`eval/compare_repro_b.py`: into a `--repro-dir` outside the tracked tree, else
`work/tgn_af/repro_b/`). These scripts refuse an output inside the tracked part of the repository, such as the recorded files of `eval/`, unless `--overwrite-recorded` is given (maintainers; rewrite `MANIFEST.sha256` afterwards). Hardware flows refuse existing output directories.

## Not in this folder

Channel banks (300 MB), per-profile and mixed datasets (120 MB), the two training run directories with optimizer state, the OOC synthesis
checkpoints and the co-simulation databases are release assets or regenerated (`release/ASSETS.md`).
