# Data index

Inputs of the figures (`../make_figures.py`), tables (`../make_tables.py`) and number check (`../tools/check_numbers.py`). The tables and the number
check also read recorded results of other folders of this repository (see [`TABLE_INPUTS.md`](TABLE_INPUTS.md) and `check_numbers.py --json`);
nothing outside the repository is read. Integrity: `SHA256SUMS.txt` (`python -B 7_paper_results/tools/check_numbers.py --sums`). Origin and hashes:
[`PROVENANCE.md`](PROVENANCE.md).

## Files that a generator reads

| file | bytes | data rows | read by | content |
|---|---:|---:|---|---|
| `ablation_af/af_zero_shot_per_profile.csv` | 5307 | 60 | number check, tab_abl | The same per profile |
| `ablation_af/af_zero_shot_summary.csv` | 1492 | 10 | number check, tab_abl | Zero-shot TGn A-F macro NMSE of the retrained runs |
| `ablation_af/check.json` | 1143 | - | tab_abl | Data hash and checkpoint hashes of the A-F scoring; reproduction of LS and deployed per-sample errors |
| `ablation_phase_stress.csv` | 24437 | 90 | number check, tab_abl, fig06_nmse | NMSE of the retrained runs and the deployed weights under a 0-60 degree common phase |
| `ablation_summary.csv` | 3120 | 8 | number check, tab_abl | One row per retrained control run (8 runs): macro, per-SNR NMSE, bytes, checkpoint hash |
| `ablation_variant_aggregate.csv` | 910 | 4 | number check, tab_abl | Seed means of the four retrained variants |
| `af_macro_by_profile.csv` | 24287 | 56 | number check, tab_abl, fig09_af | Macro NMSE per TGn profile and pooled scope of seven estimators with intervals |
| `board_af2_pooled_by_profile_mcs.csv` | 1654 | 12 | number check, fig09_af | Board A-F campaign: packet errors per profile x MCS, TGn-B against mixture weights |
| `board_af2_pooled_overall.csv` | 1164 | 9 | number check, tab_compare, fig09_af | Board A-F campaign: pooled counts (all main points, per MCS, per profile) |
| `complexity.json` | 6213 | - | number check, tab_abl, tab_compare | Parameters, packed bytes, binary products and real MACs |
| `dse_latency.csv` | 3117 | 8 | number check, supp_dse | Isolated latency and bit-exactness record of the eight configurations (12 frames) |
| `dse_results.csv` | 3495 | 8 | number check, fig04_schedule, supp_dse | Eight engine configurations with out-of-context resources where synthesis completed |
| `fig04_iso_latency.csv` | 371 | 12 | number check, fig04_schedule | Frame latency of the isolated run (cycles of the 200 MHz estimator clock) |
| `fig04_iso_pipeline_overlap.csv` | 1927813 | 24617 | fig04_schedule | Cycle-by-cycle schedule trace of the isolated-traffic RTL run (64+64 PEs, bank profile 64/4, 12 frames) |
| `fig04_latency_breakdown.csv` | 794 | 2 | number check, fig04_schedule | Isolated latency at 32+32 and 64+64 PEs with the 64/4 profile, split into frontend, seven blocks and backend (job durations, hand-overs, output cycle) |
| `fig04_sat_latency.csv` | 463 | 16 | number check, fig04_schedule | Frame latency of the saturated run (16 frames) |
| `fig04_sat_pipeline_overlap.csv` | 1480621 | 18483 | number check, fig04_schedule | Schedule trace of the saturated-traffic RTL run (16 frames) |
| `fpga_implementation.csv` | 2087 | 3 | tab_impl | Routed builds: resources, timing, vectorless power |
| `frontend_acceptance_by_snr.csv` | 316 | 9 | number check | Share of captures that the receiver front end accepts per SNR |
| `latency_constants.json` | 983 | - | number check, tab_compare, supp_dse | Receiver-slot cycles (ready 849, write-back done 1,775, readiness bound 1,708) |
| `literature_comparison.csv` | 4218 | 35 | number check, tab_compare | Published FPGA hardware of Table V: value, unit and printed token per quantity |
| `lsdnn_baseline/af_zero_shot_per_profile.csv` | 4190 | 48 | number check, tab_abl | Dense baselines: zero-shot A-F per profile |
| `lsdnn_baseline/check.json` | 7168 | - | tab_abl | Input hashes of the dense-baseline evaluation |
| `lsdnn_baseline/mlp_baseline_results.csv` | 5627 | 6 | number check, tab_abl | Dense baselines (two sizes, seeds 1-3): parameters, TGn-B, phase-stress and A-F values per run |
| `lsdnn_baseline/phase_stress.csv` | 17250 | 72 | number check, tab_abl | Dense baselines: common-phase stress per run |
| `macro_summary_practical_baselines.csv` | 3580 | 10 | number check, tab_acc, tab_abl | Macro and >=25 dB NMSE of those estimators with paired differences to RG-BRN (manuscript copy) |
| `nmse_by_snr.csv` | 4107 | 27 | number check, tab_acc, fig06_nmse | TGn-B NMSE against SNR of LS, the openwifi smoother and RG-BRN (1,536 pairs per SNR, 95 % intervals) |
| `nmse_by_snr_practical_baselines.csv` | 11603 | 90 | number check, tab_acc, tab_abl, fig06_nmse | NMSE against SNR of ten estimators on the same test pairs |
| `openwifi_paired_interval.json` | 1949 | - | tab_acc | Stored paired interval of (openwifi smoother - RG-BRN) |
| `openwifi_per_sample_nmse.csv` | 1160083 | 13824 | tab_acc | Per-sample NMSE of the openwifi smoother on the 13,824 test pairs |
| `per_board.csv` | 2662 | 8 | number check, tab_compare, tab_per, fig07_per | Board PER of RG-BRN (8 points x 200 packets) with the matching simulation values |
| `per_cpp_methods.csv` | 4404 | 24 | number check, tab_per, fig07_per | PER of three estimators in the RTL receiver at the eight board-run points (200 packets, Wilson 95 %) |
| `per_packet_outcomes.csv` | 677643 | 15600 | number check, tab_per | Per-packet error flags of the three simulation campaigns, paired by waveform id (channel index) |
| `per_tgnb_mcs3_200_system.csv` | 4650 | 45 | number check, fig07_per | Complete MCS3 PER table |
| `per_tgnb_mcs7_200_system.csv` | 3913 | 33 | number check, fig07_per | Complete MCS7 PER table |
| `rtl_equalizer_reads.csv` | 42274 | 160 | number check | RTL system simulation, 160 packets: adapter ready and done cycle, first equalizer read of the channel memory for L-SIG and for the first HT data symbol |
| `rtl_facts.json` | 4751 | - | number and table checks | Cycle, resource and structure statements of the current engine and device |
| `rtl_saturated12_check.json` | 2984 | - | number check | bit-exactness record of the saturated 12-frame RTL run of the deployed weights (run a of `tgn_af_cosim_invariance.json`) |
| `rtl_saturated16_check.json` | 4206 | - | number check | bit-exactness record of the saturated 16-frame RTL run of the deployed weights (2026-11-26; its latency and trace files are byte-identical to `fig04_sat_*.csv`) |
| `sc_campaign_batches.csv` | 9909 | 160 | number check, tab_compare | The 160 board batches (1,600 packets) executed during the power measurement |
| `sc_power_measurement.json` | 12094 | - | historical | Earlier PS-free experiment. The paper uses the PS report in `5_board/ps/evidence/power`. |
| `seeds_af/per_seed_table.csv` | 2476 | 42 | number check | The same per seed |
| `seeds_af/seed_summary.csv` | 2730 | 14 | number check | Three final-stage seeds: mean and SD of the A-F macro per training arm and profile |
| `supp_e6_ce_share.json` | 169024 | - | historical | Earlier PS-free hierarchy. The current Table III uses the routed g3 reports and hierarchy in `g3/`. |
| `supplementary/ce_all_cases.csv` | 2299 | 6 | number check | PS g3 board against RTL channel-memory read-back: 6 cases x 1,280 words; its cases and `board_records_sha256` also bind the record-stream entry, which compares the board record files of `5_board/ps/evidence/tgn_b_csi/board_records/` with the RTL record probes `5_board/ps/evidence/tgn_b_csi/rtl_reference/<case>/model_records.txt` |
| `supplementary/e6_ce_share.csv` | 59286 | 560 | number check | CSV form of the hierarchy rows |
| `tgn_af_cosim_invariance.json` | 30451 | - | number check | two-weight-set co-simulation comparison (12 frames, saturated traffic) |
| `tgn_af_weight_adaptation.json` | 2826 | - | number check | Binary sign flips between the TGn-B and the mixture checkpoints |
| `timing_jtf3.json` | 1379 | - | historical | Earlier PS-free timing. Current board timing is documented in `g3/` and `5_board/ps/evidence/build`. |

## Files that no generator reads

Kept as records; they can be removed without affecting a figure, table or number (see `../SCOPE.md`).

| file | bytes | note |
|---|---:|---|
| `af_baselines_class_comparison.csv` | 25981 | copy of 6_experiments/af_baselines/recorded |
| `af_baselines_macro_by_profile.csv` | 24344 | copy of 6_experiments/af_baselines/recorded |
| `baselines_tgnb_macro.csv` | 3579 | copy of 6_experiments/baselines_tgnb/recorded |
| `baselines_tgnb_nmse_by_snr.csv` | 11694 | copy of 6_experiments/baselines_tgnb/recorded |
| `board_claims.csv` | 5891 | claim list of the 2026-11-21 board campaign with evidence pointers. Rows P12 and P14 predate the power measurement and are superseded by it: board power is measured with the INA226 monitors (`sc_power_measurement.json`, `6_experiments/power`), so "Power is still not board-measured" no longer holds; row P07 is cited by `rtl_facts.json` |
| `board_per.csv` | 2334 | historical PS-free board rates, superseded as figure inputs by the g3 `per_board.csv` |
| `ce_bitexact.csv` | 1013 | three-case read-back; replaced by supplementary/ce_all_cases.csv |
| `cpp_per_methods.csv` | 4404 | same bytes as per_cpp_methods.csv |
| `fixedpoint_results.csv` | 3063 | copy of 6_experiments/fixedpoint/results.csv |
| `gate_diag_phase_stress.csv` | 9858 | copy of 6_experiments/gate_diag/results |
| `gate_diag_proxy_vs_snr.csv` | 2887 | copy of 6_experiments/gate_diag/results |
| `gate_diag_swap_frozen.csv` | 3361 | copy of 6_experiments/gate_diag/results |
| `gate_diag_tgnb_v3.json` | 7406 | earlier gate diagnostic |
| `gate_diag_vs_snr.csv` | 2143 | copy of 6_experiments/gate_diag/results |
| `sc_power_method.md` | 3178 | **superseded** note of the first power-measurement plan (boot after `psu_init`, files not shipped), which produced no data; its file paths are those of that plan (`ps_app/build.py` writes below `work/power/ps_app/` now); the procedure of record is in [`docs/POWER_MEASUREMENT.md`](../../docs/POWER_MEASUREMENT.md) |
| `sc_power_summary.md` | 1120 | **superseded** summary as recorded: the power range in its `note` line is not supported by the statistics of `sc_power_measurement.json`; see the errata of [`docs/POWER_MEASUREMENT.md`](../../docs/POWER_MEASUREMENT.md) |
| `supp_ce_all_cases_summary.json` | 6569 | record of the experiment named by the file name |
| `supp_e13_scope.md` | 1167 | table form of the resource-scope record (`supplementary/e13_scope.csv`) |
| `supp_mixed_ce_analysis.json` | 4097 | record of the experiment named by the file name |
| `supp_mixed_per_analysis.json` | 3076 | record of the experiment named by the file name |
| `supplementary/mixed_build_provenance.json` | 8055 | first mixture-weight board build (2026-11-24): MEM identity, resources, timing; the paper's timing statement is checked against `6_experiments/timing_closure` |
| `supplementary/ce_mapping_mcs3.json` | 93208 | record of the experiment named by the file name; its label "second HT data symbol" of the second read window should read first HT data symbol (`5_board/ps/evidence/tgn_b_csi/README.md`) |
| `supplementary/e13_scope.csv` | 1455 | record of the experiment named by the file name |
| `supplementary/e13_scope.json` | 5628 | record of the experiment named by the file name |
| `supplementary/e1_sysmon/sysmon.csv` | 36442 | record of the experiment named by the file name |
| `supplementary/e1_sysmon_measurement.json` | 3954 | record of the experiment named by the file name; the sentence of `important_limit` that calls the vectorless estimates the paper's power values predates the INA226 measurement (`sc_power_measurement.json`) and is superseded by it |
| `supplementary/mixed_per_analysis.csv` | 887 | record of the experiment named by the file name |
| `supplementary/mixed_vs_v3_h_diff.json` | 1336 | record of the experiment named by the file name |
| `supplementary/rtl_mixed_support.json` | 7690 | record of the experiment named by the file name |
| `tgn_af_macro.csv` | 3602 | earlier A-F table |
| `tgn_af_regression.json` | 2134 | delay-spread regression (not printed) |
| `tgn_af_snr.csv` | 38251 | earlier A-F table |
| `tgn_af_synth_invariance.csv` | 15307 | two-weight-set synthesis comparison |

## PS results inputs

| Bundle | Role |
|---|---|
| `g3/g3_{clocks,timing_summary,utilization_flat,utilization_hier_d10}.rpt.txt` | Raw clock, timing and utilization reports for Table III. |
| `g3/system_wrapper_{utilization_placed,timing_summary_routed}.rpt.txt` | Implementation-run cross-checks for Table III. |
| `g3/fpga_clocks.json`, `g3/fpga_implementation.csv` | g3 clock and implementation cross-checks. |
| `g3/g3_e6_ce_share.json`, `g3/g3_scopes.json`, `g3/v_numbers.json` | Hierarchical utilization extractions and independent verification. |
| `reliability/{frontend_timing.json,limits.json,ooc_utilization_excerpt.txt}` | Fig. 4 and reliability circuit checks in Sections III-A and IV-D. |
