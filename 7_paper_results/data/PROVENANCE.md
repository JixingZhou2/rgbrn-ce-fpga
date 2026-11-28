# Provenance of the data bundle

Every data file in this folder is a finished result of the research workspace or a record authored in this repository; nothing was re-run to make the
bundle, except the saturated 16-frame RTL co-simulation behind `rtl_saturated16_check.json` (section 0). `<WS>` is the research workspace root (not
shipped). All hashes are SHA-256.


## PS-verified manuscript (2026-11-27)

Figure 7, Fig. 8(c), Table III, Table V and the board claims use the PS runs. The earlier imports below are historical where superseded by this table.

| Bundled file | Source | Bundled SHA-256 prefix | Basis |
|---|---|---|---|
| `per_board.csv` | `5_board/ps/evidence/tgn_b_per/per_board.csv` | `486a4d5ee8fd82a6` | g3 replay, 619 errors in 1,600 packets. All eight C++ Wilson intervals contain the board rates. |
| `board_af2_pooled_overall.csv` | `5_board/ps/evidence/af/M_pooled_overall.csv` | `d4013e51b9cce285` | g3 and g3m, 24 A–F transition points and 4,800 paired packets. |
| `board_af2_pooled_by_profile_mcs.csv` | `5_board/ps/evidence/af/M_pooled_by_profile_mcs.csv` | `a91a1cc75f256c78` | A–F main-stage profile/MCS counts, used by Fig. 8(c). |
| `supplementary/ce_all_cases.csv` | `5_board/ps/evidence/tgn_b_csi/ce_all_cases_summary.json` | `f8d68ceda43dcbdd` | Six g3 cases reformatted from the summary. The checker independently compares each pair of full board and RTL records. |
| `g3/g3_e6_ce_share.json` | `g3 hierarchical routed report and extraction` | `e33fca5476aaa857` | Rows independently compared against the packaged Vivado reports in Table III generator. |
| `g3/g3_scopes.json` | `g3 routed report set` | `192678f4afda8b8c` | Reduced scopes, design timing, clocks and accelerator module counts. |
| `reliability/frontend_timing.json` | `RTL state reconstruction and 12 isolated frames` | `cc0cb34223224e43` | Integer reliability path, Fig. 4, and stem timing. The recorded RTL file hashes are reported by the check. |
| `reliability/ooc_utilization_excerpt.txt` | `64/4 out-of-context synthesis` | `0a5af202c3466006` | The u_snr row reports 3,192 LUTs, 1,448 registers and 11 DSPs. |
| `reliability/limits.json` | `recorded TGn-B fixed-point and A–F proxy checks` | `0050444a6a59f0e9` | Absolute error maxima for q and g using exported constants, and per-profile mean-bias maxima through 25 dB. |

Pairing uses raw board flags and RTL outcomes in `5_board/ps/evidence/tgn_b_per`. The measured power report and its timed 160 batches are in `5_board/ps/evidence/power`. The A–F bootstrap is recomputed from `5_board/ps/evidence/af/M_packet_outcomes.csv`. Mixed CSI and routed timing are in `5_board/ps/evidence/mixed_csi` and `5_board/ps/evidence/build`.

The g3 report copies under `g3/` have workstation paths redacted. `g3/fpga_implementation.csv` and `g3/fpga_clocks.json` contain only g3 rows. The g3 verification JSON and the placed report independently check scopes and totals. The routed design has one more LUT than the placed report.

## 0. Initial import (2026-11-26)

Copied with `tools/scrub_paths.py --copy` (workstation paths replaced by placeholders). `identical` = the shipped bytes equal the source bytes.

| shipped file | source | experiment | source sha256 (16) | shipped sha256 (16) | identical |
|---|---|---|---|---|---|
| `ablation_phase_stress.csv` | `<WS>/verification/tcas1_new_ablation_20261125/ablation_phase_stress.csv` | 6_experiments/ablation | `6d7f11edaf857a5d` | `6d7f11edaf857a5d` | yes |
| `ablation_summary.csv` | `<WS>/verification/tcas1_new_ablation_20261125/ablation_summary.csv` | 6_experiments/ablation | `75d38648139303af` | `75d38648139303af` | yes |
| `ablation_variant_aggregate.csv` | `<WS>/verification/tcas1_new_ablation_20261125/ablation_variant_aggregate.csv` | 6_experiments/ablation | `88ce01d005f900f4` | `88ce01d005f900f4` | yes |
| `ablation_af/af_zero_shot_summary.csv` | `<WS>/verification/tcas1_new_ablation_af_20261126/results/af_zero_shot_summary.csv` | zero-shot A-F scoring of the ablation checkpoints | `d051ffb93d25fbf7` | `d051ffb93d25fbf7` | yes |
| `ablation_af/af_zero_shot_per_profile.csv` | `<WS>/verification/tcas1_new_ablation_af_20261126/results/af_zero_shot_per_profile.csv` | zero-shot A-F scoring of the ablation checkpoints | `182339a8c4d7d13e` | `182339a8c4d7d13e` | yes |
| `ablation_af/check.json` | `<WS>/verification/tcas1_new_ablation_af_20261126/results/check.json` | zero-shot A-F scoring of the ablation checkpoints | `bf45b95fe48fbe92` | `6e5601e443d5dbe4` | no |
| `lsdnn_baseline/mlp_baseline_results.csv` | `<WS>/verification/tcas1_new_mlp_baseline_20261126/results/mlp_baseline_results.csv` | 6_experiments/lsdnn_baseline | `305f7a2dfbd77ce5` | `305f7a2dfbd77ce5` | yes |
| `lsdnn_baseline/phase_stress.csv` | `<WS>/verification/tcas1_new_mlp_baseline_20261126/results/phase_stress.csv` | 6_experiments/lsdnn_baseline | `bf24c2c3372c05b3` | `bf24c2c3372c05b3` | yes |
| `lsdnn_baseline/af_zero_shot_per_profile.csv` | `<WS>/verification/tcas1_new_mlp_baseline_20261126/results/af_zero_shot_per_profile.csv` | 6_experiments/lsdnn_baseline | `7e38e0e38ca11f93` | `7e38e0e38ca11f93` | yes |
| `lsdnn_baseline/check.json` | `<WS>/verification/tcas1_new_mlp_baseline_20261126/results/check.json` | 6_experiments/lsdnn_baseline | `5b60c87bc23bd707` | `5b60c87bc23bd707` | yes |
| `seeds_af/seed_summary.csv` | `<WS>/verification/tcas1_new_seeds_20261125/af_seeds/summary/seed_summary.csv` | 6_experiments/seeds | `afdd18a63695d2ae` | `afdd18a63695d2ae` | yes |
| `seeds_af/per_seed_table.csv` | `<WS>/verification/tcas1_new_seeds_20261125/af_seeds/summary/per_seed_table.csv` | 6_experiments/seeds | `6de4a64363033cea` | `6de4a64363033cea` | yes |
| `board_af2_pooled_by_profile_mcs.csv` | `manuscript copy` | 6_experiments/board_af2 (analysis/M_pooled_by_profile_mcs.csv) | `a91a1cc75f256c78` | `a91a1cc75f256c78` | yes |
| `board_af2_pooled_overall.csv` | `manuscript copy` | 6_experiments/board_af2 (analysis/M_pooled_overall.csv) | `d4013e51b9cce285` | `d4013e51b9cce285` | yes |
| `fig04_latency_breakdown.csv` | `manuscript input` | 32+32 and 64+64 PE rows from the original RTL trace tabulation, checked by plot_fig04_schedule.py | `118ac4a0f9b011ea` | `6e384d5c34922c97` | no |
| `dse_results.csv` | `6_experiments/dse/results/results.csv` | Eight current configurations selected from the recorded DSE results | `26155872ae36732d` | `8de5c7060835947e` | no |
| `macro_summary_practical_baselines.csv` | `manuscript copy` | 6_experiments/baselines_tgnb (comparison rows removed, one description cell reworded in the manuscript copy) | `39f5f6a78bef21b7` | `39f5f6a78bef21b7` | yes |

Edited in this repository: `literature_comparison.csv` (device, latency and scope notes of the Soltani, Sharma and Havinga rows aligned with the final
Table V and the reference audit of the publications; cells printed as `--` as in Table V, and the clock row of Sharma et al. removed because the table
prints the device only; the latency row of Sharma et al. is now a `--` cell, as in Table V; the `--` cells of that row, of the
Havinga power row and of the Soltani resource and power rows now have an empty value, and the remarks on the measurement of the three total or PL power figures and
on the Soltani resource figures were removed from the notes), `latency_constants.json` (key
`estimate_written_back_rx_cycles` identifies the write-back slot at cycle 1,775), and `rtl_facts.json` (receiver-slot wording and section labels). The current copies of both JSON files cover the active manuscript's receiver and engine. The Fig. 5 latency breakdown uses the two 64/4 bank configurations, with source trace hashes retained for each.

Added for the final text: `rtl_equalizer_reads.csv` (sha256 `815de2f806611ef82d7575d56b5a1db2f45e20006790e1b10c4ae592453c095a`, 160 rows), derived
without re-running anything from the logs of the RTL system-simulation PER campaign `<WS>/verification/rtl_per_tgnb_20261119_0157/cases/<case>/`
(real RTL receiver with the channel-first estimator and the deployed TGn-B weights, 2026-11-19; the same campaign as
`5_board/per_campaign/rtl_reference/`, whose two files are byte-identical to those of the run folder). Per packet it holds: the adapter's ready and
done cycle (`cf_rx_xcheck.txt`), the DONE event of the estimator (`ce_probe.txt`: IQ sample count and simulation time) and the first sample of each
of the two 64-word channel-memory read windows that the test bench logs in `new_lts.txt` when the equalizer reads the estimate for OFDM symbol 1
(L-SIG) and for HT symbol 5 (the first HT data symbol). Times are microseconds after receive cycle 0 = DONE time minus 1,775 cycles x 10 ns; one IQ
sample is 50 ns. The three hash columns give the SHA-256 of the case's three source logs. Every packet: ready 849, done 1,775, first L-SIG read
3.350 us, first HT-data read 23.350 us (the manuscript prints "about 23.3 us").

`rtl_saturated16_check.json` (sha256 `157f74f8ba337b91e56e4f24ab255ef2b83471c755680369633774c08d1f0320`): the saturated 16-frame RTL run of the
deployed weights, executed on 2026-11-26 with `python -B 3_simulation/rtl_cosim/run_rtl_sim.py --traffic saturated --frames 16` on a copy of this
repository (`<WS>/verification/tcas1_new_sat16_20261126/`; Vivado XSim 2025.2, 170 s): status PASS, `cpp_bit_exact` true, independent Python
integer model over every stage with 0 mismatches (524,288 feature-map values, 2,048 channel-estimate components, 48 scalars), FP64 PyTorch check
passed (worst-frame NMSE -36.36 dB). The checkpoint is `2_training/checkpoints/paper_model/model.pt` and the words of the six exported parameter
files equal those of `channel_first/model/params_v3`. The run's `latency.csv` and `pipeline_overlap.csv` are byte-identical to `fig04_sat_latency.csv`
and `fig04_sat_pipeline_overlap.csv`. Fields are extracted from the run's JSON outputs; local paths are replaced by file names and `source_sha256`
holds the SHA-256 of the source files. It replaces, under the same file name, the record of the earlier run from which the `fig04_sat_*.csv` files were
copied (weights with checkpoint sha256 prefix `4239eb32`; same trace and cycle files). The saturated 12-frame run of the deployed weights is recorded
in `tgn_af_cosim_invariance.json` and `rtl_saturated12_check.json`.

Added after the final review of the repository (2026-11-26), without re-running anything:

* `rtl_saturated12_check.json` (sha256 `2e5dd7c0d43e7f9f39b15bb1a5188d6a7f8ffc0dc926d47cb7e15cb7c6b07761`), the same schema
  (`rgbrn.rtl_saturated_check/1`) as `rtl_saturated16_check.json` without its `parameter_words_sha256` and `pytorch_fp64_check` fields,
  extracted from `simulation/summary.json` and `simulation/python_integer_comparison.json` of the saturated
  12-frame RTL co-simulation of the deployed weights
  `<WS>/results/tgn_generalization_20261123/eval/hw_synth/cosim_env/rtl_cosim/verification/cosim_v3_tgnb/` (run `a` of
  `tgn_af_cosim_invariance.json`: same checkpoint `3d531722...`, equal to `2_training/checkpoints/paper_model/model.pt`, the same parameter
  file hashes and the same per-frame cycle counters; the parameter values equal those of `channel_first/model/params_v3`): status PASS,
  `cpp_bit_exact` true, independent Python integer model over every stage with 0 mismatches (393,216 feature-map values, 1,536
  channel-estimate components, 36 scalars).
* The RTL-simulation record probes of the six channel-memory read-back cases, `5_board/ce_coverage/rtl_reference/<case>/model_records.txt`,
  byte-identical copies (`tools/scrub_paths.py --copy`, 0 substitutions) of `<WS>/verification/rtl_per_tgnb_20261119_0157/cases/<case>/model_records.txt`,
  the record probe of the 2026-11-19 RTL campaign test bench. Each file has the SHA-256 of the board record stream
  `5_board/ce_coverage/board_records/<case>_records.txt` (column `board_records_sha256` of `supplementary/ce_all_cases.csv`); the number
  `ce.streams_identical` compares the two files of every case.

  | case | record probe and board record stream, sha256 |
  |---|---|
  | `m3_snr9_b000` | `1edf553f918cb6303672703596e36aff29863dcbecf679b3daff004abf414e6f` |
  | `m3_snr11_b001` | `c1c1336fa9d27c196728fa5c9f5cd59f6bedd29d3674007cec6cf9b971351240` |
  | `m3_snr13_b000` | `e9dd48b1015b8ee82c9eb667a3a37c96822f1e316407990e82558f113ea002a3` |
  | `m7_snr20_b000` | `eb44feca0bde2bd50719657caa3eff2171e2bf0eca1036057dc91f5c9adacd34` |
  | `m7_snr22_b000` | `61fc5ef8eddab748cda4f5180cbf794fb9b08ad93340dfeaf868f3b2902028d1` |
  | `m7_snr25_b000` | `96d3e5ed438bc1c6ac5a15deff75482acc556761270065ebc37593a28087377c` |

* Removed: `prior_hw_comparison.csv`, an earlier form of Table V that no generator read; `literature_comparison.csv` holds the entries of the
  final table.

Sections 1-3 below are the records of the earlier packaging passes. The PS-verified manuscript section takes precedence over the initial imports. The file lists of those
sections describe origin; which generator reads a file today is listed in `DATA_INDEX.md`.

## 1. Inputs of the figure scripts

### 1a. Origin

| shipped file | produced by | source file | transformation |
|---|---|---|---|
| `fig04_iso_pipeline_overlap.csv` | RTL simulation (Vivado XSim) of the deployed engine, isolated traffic, 12 frames: `python -B 3_simulation/rtl_cosim/run_rtl_sim.py --traffic isolated --frames 12` (same configuration as tag `pe64x64_b64` of `6_experiments/dse/run_sims.ps1`; the run recorded checkpoint sha256 prefix `b329c62f`, the source checkpoint of the V3 paper model in `2_training/checkpoints/paper_model/provenance.json`) | `<WS>/verification/tcas1_new_dse_20261125/iso_pe64x64_b64/pipeline_overlap.csv` | none (byte-identical copy) |
| `fig04_iso_latency.csv` | same run; the file is byte-identical to `6_experiments/dse/results/rtl_latency/pe64x64_b64/latency.csv` | `<WS>/verification/tcas1_new_dse_20261125/iso_pe64x64_b64/latency.csv` | none (byte-identical copy) |
| `fig04_sat_pipeline_overlap.csv` | RTL simulation, saturated traffic, 16 frames, same engine configuration (64+64 PEs, bank profile 64/4): `python -B 3_simulation/rtl_cosim/run_rtl_sim.py --traffic saturated --frames 16` (equivalent command; the shipped trace is the recorded regression run named in the source column, which used a checkpoint with sha256 prefix `4239eb32`; the run of this command with the deployed weights on 2026-11-26, recorded in `rtl_saturated16_check.json`, reproduces this file and `fig04_sat_latency.csv` byte for byte) | `<WS>/verification/cf2_20261020/grouped/rtl_repair_congestion_20261022/cf2r2_b_regressions_01/saturated/pipeline_overlap.csv` | none (byte-identical copy) |
| `fig04_sat_latency.csv` | same run | `<WS>/verification/cf2_20261020/grouped/rtl_repair_congestion_20261022/cf2r2_b_regressions_01/saturated/latency.csv` | none (byte-identical copy) |
| `nmse_by_snr.csv` | evaluators of `3_simulation/baselines/` (`evaluate_openwifi_tgnb.py`: LS and openwifi L-LTF smoother; RG-BRN V3: recorded per-sample errors of `evaluate_tgnb_receiver_model.py`); the macro values are accepted by `3_simulation/baselines/check_macro_nmse.py` | `TCAS1_2026/data/nmse_by_snr.csv` | 9 rows of one reference estimator removed (36 -> 27 data rows); CRLF -> LF |
| `nmse_by_snr_practical_baselines.csv` | `6_experiments/baselines_tgnb/tgnb_practical_baselines.py` (`recorded/nmse_by_snr_practical_baselines.csv` of that folder holds the same 90 rows) | `<WS>/verification/tcas1_new_seeds_20261125/baselines/results/nmse_by_snr_practical_baselines.csv` | 9 rows of one reference estimator removed (99 -> 90 data rows); CRLF -> LF |
| `per_cpp_methods.csv` | recorded C++-in-RTL receiver campaigns of `3_simulation/system_per_cpp/` (Vivado + Viterbi licence; `.\run.ps1 cpp-per` only prepares the simulator tree, the gated full campaigns need launch evidence that is not released) | `TCAS1_2026/data/cpp_per_methods.csv` | none (byte-identical copy) |
| `per_tgnb_mcs3_200_system.csv` | the same campaigns, complete MCS3 table | `<WS>/docs/paper/earlier_draft/tgnb_mcs3_200_system_data.csv` (neutral folder name; an earlier internal draft, not shipped) | none (byte-identical copy) |
| `per_tgnb_mcs7_200_system.csv` | the same campaigns, complete MCS7 table | `<WS>/docs/paper/earlier_draft/tgnb_mcs7_200_system_data.csv` (same folder) | none (byte-identical copy) |
| `per_board.csv` | board PER campaign `5_board/per_campaign/` (`.\run.ps1 board -Test per`; ZCU102); analysis recorded in `5_board/per_campaign/analysis/per_analysis.{csv,json}` | `TCAS1_2026/data/board_per.csv` | none (byte-identical copy) |
| `af_macro_by_profile.csv` | `6_experiments/af_baselines/af_baselines.py` (`recorded/macro_by_profile.csv` of that folder holds the same 56 rows) | `<WS>/verification/tcas1_new_af_baselines_20261125/macro_by_profile.csv` | 8 rows of one reference estimator removed (64 -> 56 data rows); CRLF -> LF |

The three `supp_dse` inputs (supplementary plot, not in the paper) are `dse_latency.csv` and `latency_constants.json`, whose rows are in section 2, and `dse_results.csv`, which was replaced: its current row is in section 0 (the section 2 row describes the earlier copy).

### 1b. Hashes

| shipped file | bytes | data rows | source sha256 | shipped sha256 |
|---|---:|---:|---|---|
| `fig04_iso_pipeline_overlap.csv` | 1927813 | 24617 | `9563acdf285cbc4543e287c3892f821fe88035be64ce832615eabf438e77d882` | `9563acdf285cbc4543e287c3892f821fe88035be64ce832615eabf438e77d882` |
| `fig04_iso_latency.csv` | 371 | 12 | `d6294ce28408ec36129bec71767e99d8609dec7b8ecb9bfd284c8d7ba11a4e68` | `d6294ce28408ec36129bec71767e99d8609dec7b8ecb9bfd284c8d7ba11a4e68` |
| `fig04_sat_pipeline_overlap.csv` | 1480621 | 18483 | `750e4742b87b004055a9df8a5f603cdbafbdbbafcb9c9525352638f77eb10340` | `750e4742b87b004055a9df8a5f603cdbafbdbbafcb9c9525352638f77eb10340` |
| `fig04_sat_latency.csv` | 463 | 16 | `3782bdf8ac6638b1423d31798cb053d79cc3fb2ef3fc34b76adf7cab2cbfde85` | `3782bdf8ac6638b1423d31798cb053d79cc3fb2ef3fc34b76adf7cab2cbfde85` |
| `nmse_by_snr.csv` | 4107 | 27 | `74ee92134866cd6ccd0a5b6b6009f464130d507626115cd61c23759d8e367972` | `f59bb30aea0d14d9b15d4eeb3a010eb68e770114f867b5983e21eab7887c2ca2` |
| `nmse_by_snr_practical_baselines.csv` | 11603 | 90 | `36ee443e21ada8b5741469825c0725c9a01c43b53c78084bd8a0c83cf305a4ae` | `8f3453f5f5b30159981f0c55bfa8ee1be4019f95bb9bb8c39e6ecd0be178968b` |
| `per_cpp_methods.csv` | 4404 | 24 | `599da2e312d1b2ddd518a6f70c8394bbc66a90ee53539f941e58003790a4ffe9` | `599da2e312d1b2ddd518a6f70c8394bbc66a90ee53539f941e58003790a4ffe9` |
| `per_tgnb_mcs3_200_system.csv` | 4650 | 45 | `643514c233f087e8c03ff21d6233428bf95d24f36bda6c60b69656a3c5499750` | `643514c233f087e8c03ff21d6233428bf95d24f36bda6c60b69656a3c5499750` |
| `per_tgnb_mcs7_200_system.csv` | 3913 | 33 | `02ef67752e5ffe56e39d8ceb2f68a0a8a7c9972a1cd738828e9fb8e933de5ba1` | `02ef67752e5ffe56e39d8ceb2f68a0a8a7c9972a1cd738828e9fb8e933de5ba1` |
| `per_board.csv` | 2334 | 8 | `f92c0221141654b43b9dd84c174de7de67f43cd5949ef27a5d9feb0afc13446d` | `f92c0221141654b43b9dd84c174de7de67f43cd5949ef27a5d9feb0afc13446d` |
| `af_macro_by_profile.csv` | 24287 | 56 | `cb85233075f36a62cd98cfcfdfc8614227b791ea77764961264bf08f6a5ca935` | `095e606061f9c03fe277bd69ef82437ea0122313f61a465ac6abf700045db6bf` |

The source hashes were recomputed from the workspace files on 2026-11-25; they equal the hashes recorded when the files were first copied. `nmse_by_snr.csv` replaces the copy of the earlier packaging
(sha256 prefix `1d6c4967e6cf6eae`, 4,135 bytes, CRLF line endings), which was filtered from the same source file by the same selection of three methods (27 data rows); its hash line, and the hash lines of the
files first shipped in this pass (`nmse_by_snr_practical_baselines.csv`, `af_macro_by_profile.csv`, `per_cpp_methods.csv`, `per_board.csv`), are new in `SHA256SUMS.txt`.

### 1c. Rows of reference estimators not used in the paper were removed from the copies

Three plot inputs are copies from which the rows of reference estimators that the paper does not use were removed on 2026-11-25 (the paper no longer discusses those estimators), and whose line endings were
converted from CRLF to LF. Header, order and cell values of the remaining rows are those of the source (checked cell by cell against the source file).

| file | data rows in the source | data rows shipped | rows removed |
|---|---:|---:|---|
| `nmse_by_snr.csv` | 36 | 27 | 9 rows of one reference estimator |
| `nmse_by_snr_practical_baselines.csv` | 99 | 90 | 9 rows of one reference estimator |
| `af_macro_by_profile.csv` | 64 | 56 | 8 rows of one reference estimator |

`af_macro_by_profile.csv` and `nmse_by_snr_practical_baselines.csv` have the same rows (same order and values) as `6_experiments/af_baselines/recorded/macro_by_profile.csv` and
`6_experiments/baselines_tgnb/recorded/nmse_by_snr_practical_baselines.csv`, which keep CRLF line endings; those two recorded files are the repository copies of the same experiments.
The other eight plot inputs are byte-identical to their sources. `per_cpp_methods.csv` is also byte-identical to `3_simulation/system_per_cpp/expected_cpp_per.csv`, `fig04_iso_latency.csv` to
`6_experiments/dse/results/rtl_latency/pe64x64_b64/latency.csv`, and the board columns of `per_board.csv` equal those of `5_board/per_campaign/analysis/per_analysis.csv` (8 of 8 points).

### 1d. Columns

Header row of every CSV that a plot reads (the supplementary inputs included); the columns `source`, `summary_csv`, `sim_dir`, `synth_dir` and `source_latency_csv` are provenance pointers.

| file | columns |
|---|---|
| `fig04_iso_pipeline_overlap.csv` | `epoch`, `cycle`, `phase`, `phase_admit`, `job_go`, `active`, `started`, `queued`, `seen_done`, `job_done`, `running`, `busy`, `write_handshake`, `engine_go`, `engine_busy`, `engine_done`, `engine_owner0`, `engine_owner1`, `tag0`, `tag1`, `tag2`, `tag3`, `tag4`, `tag5`, `tag6`, `tag7`, `tag8` |
| `fig04_iso_latency.csv` | `frame`, `accepted`, `frontend_launch`, `output_valid`, `output_handshake` |
| `fig04_sat_pipeline_overlap.csv` | `epoch`, `cycle`, `phase`, `phase_admit`, `job_go`, `active`, `started`, `queued`, `seen_done`, `job_done`, `running`, `busy`, `write_handshake`, `engine_go`, `engine_busy`, `engine_done`, `engine_owner0`, `engine_owner1`, `tag0`, `tag1`, `tag2`, `tag3`, `tag4`, `tag5`, `tag6`, `tag7`, `tag8` |
| `fig04_sat_latency.csv` | `frame`, `accepted`, `frontend_launch`, `output_valid`, `output_handshake` |
| `nmse_by_snr.csv` | `method`, `label`, `snr_db`, `samples`, `nmse_db`, `ci_low`, `ci_high`, `source` |
| `nmse_by_snr_practical_baselines.csv` | `method`, `label`, `snr_db`, `count`, `nmse_db`, `ci_low_db`, `ci_high_db` |
| `per_cpp_methods.csv` | `point`, `mcs`, `snr_db`, `method`, `method_label`, `packets`, `errors`, `per`, `wilson95_low`, `wilson95_high`, `campaign`, `summary_csv` |
| `per_tgnb_mcs3_200_system.csv` | `scenario`, `mcs`, `snr_db`, `method`, `transmitted_packets`, `packet_errors`, `per`, `per_wilson95_lower`, `per_wilson95_upper`, `payload_bit_errors`, `payload_observed_bits`, `payload_transmitted_bits`, `payload_ber`, `payload_coverage` |
| `per_tgnb_mcs7_200_system.csv` | `scenario`, `mcs`, `snr_db`, `method`, `transmitted_packets`, `packet_errors`, `per`, `per_wilson95_lower`, `per_wilson95_upper`, `payload_bit_errors`, `payload_observed_bits`, `payload_transmitted_bits`, `payload_ber`, `payload_coverage` |
| `per_board.csv` | `point`, `mcs`, `snr_db`, `board_packets`, `board_errors`, `board_per`, `board_wilson95_low`, `board_wilson95_high`, `cpp_method`, `cpp_n`, `cpp_errors`, `cpp_per`, `cpp_wilson95_low`, `cpp_wilson95_high`, `board_minus_cpp`, `inside_cpp_wilson_ci`, `underflow`, `drops`, `rtl_batches`, `rtl_n`, `rtl_errors`, `rtl_per`, `rtl_wilson95_low`, `rtl_wilson95_high`, `source` |
| `af_macro_by_profile.csv` | `scope`, `n_pairs`, `method`, `label`, `macro_db`, `macro_ci_low`, `macro_ci_high`, `high25_db`, `high25_ci_low`, `high25_ci_high`, `macro_minus_rgbrn_zs_db`, `macro_minus_rgbrn_zs_ci_low`, `macro_minus_rgbrn_zs_ci_high`, `high25_minus_rgbrn_zs_db`, `high25_minus_rgbrn_zs_ci_low`, `high25_minus_rgbrn_zs_ci_high`, `macro_minus_rgbrn_mixed_db`, `macro_minus_rgbrn_mixed_ci_low`, `macro_minus_rgbrn_mixed_ci_high`, `high25_minus_rgbrn_mixed_db`, `high25_minus_rgbrn_mixed_ci_low`, `high25_minus_rgbrn_mixed_ci_high`, `knows` |
| `dse_latency.csv` | `tag`, `engine_pe`, `pe_per_lane_total`, `banks_profile`, `banks_full_binary`, `traffic`, `frames`, `latency_cycles_frame0`, `latency_cycles_median`, `latency_cycles_min`, `latency_cycles_max`, `latency_us_at_200MHz_nominal`, `sim_status`, `cpp_bit_exact`, `python_full_integer_mismatches`, `python_full_integer_map_values`, `python_full_integer_h_components`, `python_full_integer_scalar_values`, `python_vs_fp64_worst_frame_nmse_db`, `python_vs_fp64_max_snr_difference_db`, `checkpoint_sha256`, `source_latency_csv`, `source_latency_sha256` |
| `dse_results.csv` | `tag`, `engine_pe`, `banks_profile`, `status`, `map_ramb18_equiv`, `latency_cycles`, `latency_median_cycles`, `latency_us_200MHz`, `clb_lut`, `lut_logic`, `lut_mem`, `lut_dram`, `lut_srl`, `clb_ff`, `dsp48e2`, `ramb18`, `ramb36`, `bram_tiles`, `ramb18_prim`, `ramb36_prim`, `setup_wns_ns`, `setup_tns_ns`, `hold_whs_ns`, `hold_ths_ns`, `hold_fail_endpoints`, `build_json_setup`, `build_json_hold`, `synthesis_threads`, `synth_design_elapsed_s`, `vivado_main_peak_mb`, `job_start`, `job_end`, `job_wall_s`, `job_exit`, `sources_vs_baseline`, `config_keys_differing_from_baseline`, `sim_status`, `n_frames`, `sim_dir`, `synth_dir` |
| `latency_constants.json` | top-level keys: `schema`, `note`, `rx_slot`, `rx_readiness_deadline`, `ce_clock_mhz`, `ce_clock_period_ns_nominal` |

## 2. Table, number and documentation inputs (rows of the earlier packaging, hashes re-verified; maintained by the tables package)

`source sha256` is the hash of the original file, `shipped sha256` of the scrubbed copy listed in `SHA256SUMS.txt` (first 16 hex digits); `scrub subst.` = number of substitutions of `tools/scrub_paths.py`.

| shipped file | derived from | source sha256 | shipped sha256 | scrub subst. |
|---|---|---|---|---|
| `gate_diag_tgnb_v3.json` | the research record `F1_gate_diag_V3_test.json` (not shipped; the label of the true-SNR gate variant reworded, numbers unchanged; the generator `3_simulation/baselines/gate_diag_tgnb_v3.py` carries the same label) | `b44388b70c1b7f36` | `422e99d65ad23006` | 1 |
| `complexity.json` | extract_new_data.py -> complexity.json; changed from the source: the row of one comparison model that the manuscript does not discuss removed and the note extended by one sentence; the folder name in `source.file` replaced by a neutral name; `packed_binary_model_bytes_breakdown.source` names the shipped record of the same values (`3_simulation/results/complexity_header_paper_model.json`, key `storage_bytes`); all other values unchanged | `d8d07a50ce0beb45` | `7c318e315a68f60b` | 0 |
| `cpp_per_methods.csv` | TCAS1_2026/data/cpp_per_methods.csv | `599da2e312d1b2dd` | `599da2e312d1b2dd` | 0 |
| `per_packet_outcomes.csv` | extract_new_data.py -> per_packet_outcomes.csv | `85ba5f92fcd24844` | `85ba5f92fcd24844` | 0 |
| `board_per.csv` | TCAS1_2026/data/board_per.csv | `f92c0221141654b4` | `f92c0221141654b4` | 0 |
| `board_claims.csv` | TCAS1_2026/data/board_claims.csv | `e0ecee547902b209` | `e0ecee547902b209` | 0 |
| `sc_campaign_batches.csv` | TCAS1_2026/data/sc_campaign_batches.csv | `1d4d78ff030d2c99` | `1d4d78ff030d2c99` | 0 |
| `ce_bitexact.csv` | TCAS1_2026/data/ce_bitexact.csv | `9ace6aae5e4fa7b9` | `9ace6aae5e4fa7b9` | 0 |
| `supplementary/ce_all_cases.csv` | TCAS1_2026/data/supplementary_20261124/ce_all_cases.csv | `405350c6c9eb8edc` | `405350c6c9eb8edc` | 0 |
| `supp_ce_all_cases_summary.json` | TCAS1_2026/data/supp_ce_all_cases_summary.json | `e13f788ef603830d` | `e13f788ef603830d` | 0 |
| `supplementary/ce_mapping_mcs3.json` | TCAS1_2026/data/supplementary_20261124/ce_mapping_mcs3.json | `20d6dc99b469b054` | `ef95b7d3d384ec18` | 46 |
| `fpga_implementation.csv` | TCAS1_2026/data/fpga_implementation.csv | `9fe28601425cbc5f` | `9fe28601425cbc5f` | 0 |
| `timing_jtf3.json` | extract_new_data.py -> timing_jtf3.json | `cfab7c7cb9350115` | `cfab7c7cb9350115` | 0 |
| `supp_e6_ce_share.json` | TCAS1_2026/data/supp_e6_ce_share.json | `7969e006f43d7085` | `3ddaa4720c8232bf` | 1 |
| `supplementary/e6_ce_share.csv` | TCAS1_2026/data/supplementary_20261124/e6_ce_share.csv | `8c8fe45bef49e700` | `8c8fe45bef49e700` | 0 |
| `supplementary/e13_scope.csv` | TCAS1_2026/data/supplementary_20261124/e13_scope.csv | `222ffc81478facca` | `222ffc81478facca` | 0 |
| `supplementary/e13_scope.json` | TCAS1_2026/data/supplementary_20261124/e13_scope.json | `6bfe8c04e7870303` | `27e15c6e8fb56891` | 3 |
| `supp_e13_scope.md` | TCAS1_2026/data/supp_e13_scope.md | `40fd297fe7c3e1be` | `40fd297fe7c3e1be` | 0 |
| `latency_constants.json` | extract_new_data.py -> latency_constants.json; current receiver constants selected as described in section 0 | `106f5d4974a74d09` | `03d2f0c60c07f46f` | 0 |
| `sc_power_measurement.json` | TCAS1_2026/data/sc_power_measurement.json | `a55de947e78dee04` | `8b8379889e1cbe7a` | 1 |
| `sc_power_method.md` | TCAS1_2026/data/sc_power_method.md | `4836e0e788d85d41` | `4836e0e788d85d41` | 0 |
| `sc_power_summary.md` | TCAS1_2026/data/sc_power_summary.md | `89fa4baf4f8c665d` | `89fa4baf4f8c665d` | 0 |
| `supplementary/e1_sysmon_measurement.json` | TCAS1_2026/data/supplementary_20261124/e1_sysmon_measurement.json | `a6af073244d3b18c` | `d82fe9703870acab` | 2 |
| `supplementary/e1_sysmon/sysmon.csv` | TCAS1_2026/data/supplementary_20261124/e1_sysmon/sysmon.csv | `6432685c84ab9a5f` | `6432685c84ab9a5f` | 0 |
| `dse_latency.csv` | extract_new_data.py -> dse_latency.csv | `b0102c2ac3321963` | `b0102c2ac3321963` | 0 |
| `dse_results.csv` | superseded by section 0; this row describes the earlier copy (extract_new_data.py -> dse_results.csv), no longer shipped | `baae3857f31ac89a` | `84ef10a3d55aa553` (superseded) | 10 |
| `tgn_af_macro.csv` | TCAS1_2026/data/tgn_af_macro.csv | `78979a0a24ca1b1e` | `78979a0a24ca1b1e` | 0 |
| `tgn_af_snr.csv` | TCAS1_2026/data/tgn_af_snr.csv | `101297e362d0cd12` | `101297e362d0cd12` | 0 |
| `tgn_af_regression.json` | TCAS1_2026/data/tgn_af_regression.json | `0804ddbc811ef330` | `0804ddbc811ef330` | 0 |
| `tgn_af_weight_adaptation.json` | TCAS1_2026/data/tgn_af_weight_adaptation.json | `35a39c7e7cf48753` | `a55e76e98601488c` | 2 |
| `tgn_af_synth_invariance.csv` | TCAS1_2026/data/tgn_af_synth_invariance.csv | `8e55d05f33638e20` | `8e55d05f33638e20` | 0 |
| `tgn_af_cosim_invariance.json` | TCAS1_2026/data/tgn_af_cosim_invariance.json | `0a651cbbc1b1b73c` | `028b3d58c350368c` | 6 |
| `supp_mixed_ce_analysis.json` | TCAS1_2026/data/supp_mixed_ce_analysis.json | `d99562893646bdc5` | `be8c49c84bb97947` | 10 |
| `supp_mixed_per_analysis.json` | TCAS1_2026/data/supp_mixed_per_analysis.json | `fcf1616d2265fa30` | `d93ccc63c88e30e2` | 3 |
| `supplementary/mixed_per_analysis.csv` | TCAS1_2026/data/supplementary_20261124/mixed_per_analysis.csv | `0bfb3427442de19b` | `0bfb3427442de19b` | 0 |
| `supplementary/mixed_build_provenance.json` | TCAS1_2026/data/supplementary_20261124/mixed_build_provenance.json | `243ba5f12ce8c634` | `2a8103abe3b4724b` | 38 |
| `supplementary/mixed_vs_v3_h_diff.json` | TCAS1_2026/data/supplementary_20261124/mixed_vs_v3_h_diff.json | `d3c8c2f8be3ba1f9` | `d3c8c2f8be3ba1f9` | 0 |
| `supplementary/rtl_mixed_support.json` | TCAS1_2026/data/supplementary_20261124/rtl_mixed_support.json | `da4b4857f47fcc14` | `3c7530946bce0bfc` | 10 |

Authored in this repository: `literature_comparison.csv`, `rtl_facts.json` (see DATA_INDEX.md).

## 3. Tables copied from the experiment folders of this repository (update pass 1)

Byte-identical copies of the recorded results of `6_experiments/` (`shipped sha256` = `source sha256`); the experiment folder is the origin, its README states how a re-run reproduces the file.

| shipped file | copied from (repository path) | source sha256 | shipped sha256 | scrub subst. |
|---|---|---|---|---|
| `baselines_tgnb_macro.csv` | 6_experiments/baselines_tgnb/recorded/macro_summary_practical_baselines.csv | `981e81fdba966388` | `981e81fdba966388` | 0 |
| `baselines_tgnb_nmse_by_snr.csv` | 6_experiments/baselines_tgnb/recorded/nmse_by_snr_practical_baselines.csv | `f246b557b78e1731` | `f246b557b78e1731` | 0 |
| `af_baselines_macro_by_profile.csv` | 6_experiments/af_baselines/recorded/macro_by_profile.csv | `b1ca8b7703c37ffc` | `b1ca8b7703c37ffc` | 0 |
| `af_baselines_class_comparison.csv` | 6_experiments/af_baselines/recorded/class_comparison.csv | `8b0f25ebfd173882` | `8b0f25ebfd173882` | 0 |
| `fixedpoint_results.csv` | 6_experiments/fixedpoint/results.csv | `8221d50a58fad992` | `8221d50a58fad992` | 0 |
| `gate_diag_swap_frozen.csv` | 6_experiments/gate_diag/results/gate_swap_frozen.csv | `c794618c93880797` | `c794618c93880797` | 0 |
| `gate_diag_vs_snr.csv` | 6_experiments/gate_diag/results/gate_vs_snr.csv | `2f8f9a9adaf2fc0a` | `2f8f9a9adaf2fc0a` | 0 |
| `gate_diag_phase_stress.csv` | 6_experiments/gate_diag/results/phase_stress.csv | `ffb1f5a5316815cd` | `ffb1f5a5316815cd` | 0 |
| `gate_diag_proxy_vs_snr.csv` | 6_experiments/gate_diag/results/proxy_vs_snr.csv | `6b8e1a511ffd60c7` | `6b8e1a511ffd60c7` | 0 |

The copies `af_baselines_macro_by_profile.csv` and `baselines_tgnb_nmse_by_snr.csv` carry the same rows as the plot inputs `af_macro_by_profile.csv` and `nmse_by_snr_practical_baselines.csv`
(section 1); `cpp_per_methods.csv` and `board_per.csv` of section 2 are the same bytes as `per_cpp_methods.csv` and `per_board.csv`.

