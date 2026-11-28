# Reproducing the paper's results

This map follows the revised PS-verified manuscript of 2026-11-27. Run the commands from the repository root.

    python -B 7_paper_results/reproduce_all.py --isolated
    python -B 7_paper_results/reproduce_all.py --isolated --diagrams --strict --only-cached

The first command checks the numbers and tables and rebuilds the four data plots. The second also compiles the four TikZ
diagrams with cached Tectonic. Both consume recorded results. The experiment folders give the procedures that produced those
records. See [environment and command details](../7_paper_results/README.md).

## Figures

Regenerate a single figure with `python -B 7_paper_results/make_figures.py --only <id>`. Data paths in this table are relative
to `7_paper_results/`.

| Printed figure | Generator ID | Input and evidence |
|---|---|---|
| 1. Receiver and channel-first engine | `fig01_overview` | TikZ labels from the RTL, `data/latency_constants.json` and `data/rtl_equalizer_reads.csv`. The receive-bound check is at 17.08 us, with estimates ready at 8.49 us and the first HT-data use at about 23.3 us. |
| 2. RG-BRN data path | `fig02_network` | TikZ labels from the model and `g` blend in [training](../2_training/README.md). |
| 3. Column memory and binary PE | `fig03_dataflow` | TikZ labels from `hardware/openwifi-hw-cf2r2/channel_first/rtl` and the memory bank profiles in [the design-space sweep](DSE.md). |
| 4. Reliability path in integer hardware | `fig05_relpath` | TikZ labels from `ce_snr_pc.sv`, `cf_frontend.sv` and `ce_core_rtl_defs.vh`. The FSM reconstruction and stem trace checks are in `data/reliability/frontend_timing.json`. |
| 5. Cross-frame schedule and isolated latency with 32+32 and 64+64 PEs | `fig04_schedule` | `data/fig04_{iso,sat}_pipeline_overlap.csv`, `data/fig04_{iso,sat}_latency.csv`, `data/fig04_latency_breakdown.csv` and `data/dse_results.csv`. See [RTL cosimulation](../3_simulation/rtl_cosim/README.md) and [the design-space sweep](DSE.md). |
| 6. TGn-B NMSE and phase stress | `fig06_nmse` | `data/nmse_by_snr.csv`, `data/nmse_by_snr_practical_baselines.csv` and `data/ablation_phase_stress.csv`. See [simulation](../3_simulation/README.md) and `6_experiments/{baselines_tgnb,ablation}`. |
| 7. TGn-B PER | `fig07_per` | `data/per_cpp_methods.csv`, `data/per_tgnb_mcs{3,7}_200_system.csv` and `data/per_board.csv`. See [C++ receiver simulation](../3_simulation/system_per_cpp/README.md) and the PS replay records in `5_board/ps/evidence/tgn_b_per`. |
| 8. TGn A–F NMSE and board packet errors | `fig09_af` | `data/af_macro_by_profile.csv` and `data/board_af2_pooled_{overall,by_profile_mcs}.csv`. See [TGn A–F evaluation](TGN_AF.md) and `5_board/ps/evidence/af`. |

## Tables

Run `python -B 7_paper_results/make_tables.py --check --sources` for byte comparison against `tables/expected/` and the
actual file list read by each generator. [Table inputs](../7_paper_results/data/TABLE_INPUTS.md) records that list.

| Printed table | Generator ID | Basis |
|---|---|---|
| I. TGn-B NMSE | `tab_acc` | Eight estimators on the same test split, with per-SNR, macro, band and paired interval results. |
| II. Ablation | `tab_abl` | Retrained variants, real-valued dense baselines and deployed RG-BRN. |
| III. Routed implementation | `tab_impl` | g3 flat and hierarchical routed reports and independent extraction in `data/g3/`. Device shares are computed from the report capacities. The hierarchical report accounts for the 12-LUT difference between the module sum and the accelerator. |
| IV. Design space | `tab_dse` | `6_experiments/dse/results/results.csv`, with six displayed rows and the two 8/1 latencies in the note. |
| V. FPGA channel-estimation hardware | `tab_compare` | `data/literature_comparison.csv`, g3 resources and replay measurements, and the latency facts of the complete receiver. |

`tab_per` is an additional check of the simulated PER counts and paired tests in Section V-D.

## Claims and numeric checks

See `7_paper_results/paper_numbers.json` for the exact value, comparison, input and recipe of each ID.
`python -B 7_paper_results/tools/check_numbers.py --sums` checks the inputs, mirrors and values.
`--only <prefix>` selects a group and `--list` prints all the bindings.

| Manuscript location | Result | Check prefixes and evidence |
|---|---|---|
| Abstract, I–II | Accuracy, simulated PER, transfer and hardware evidence | `acc.`, `abl.`, `cx.`, `af.`, `per.`, `lat.`, `ce.`, `board.`, `power.` |
| III-A–D | Proxy, network, loss and training | `gate.`, `rel.`, `sig.`, `model.`, `cx.`, `train.`, `data.`. See `data/reliability/limits.json`, `6_experiments/gate_diag` and `2_training`. |
| IV-A–C | Channel-first engine, maps, read order and PE | `arch.`, `model.`, `dse.`. See `data/rtl_facts.json` and the shipped channel-first RTL. |
| IV-D | Reliability circuit, cycles, resources and half-step bounds | `rel.`. See `data/reliability/{frontend_timing.json,ooc_utilization_excerpt.txt,limits.json}` and the 64/4 design-space row. |
| IV-E–F | Schedule, isolated and saturated latency, receiver CDC and readiness | `sched.`, `lat.`, `rx.`, `hw.clock_`. See `data/fig04_*.csv`, `data/latency_constants.json` and `data/rtl_equalizer_reads.csv`. |
| V-A | Dataset, estimator and replay protocol | `acc.`, `abl.`, `per.`, `af.pairs`, `plat.`, `data.sample_rate_mhz`. See [board protocol](BOARD_TEST.md). |
| V-B | TGn-B accuracy, ablation, phase stress and integer NMSE | `acc.`, `abl.`, `gate.`, `lsdnn.`, `cx.`, `af.zs`, `fig06.`. Sources include `6_experiments/{baselines_tgnb,lsdnn_baseline,fixedpoint}`. |
| V-C | Fixed-point verification and board CSI | `ver.`, `ce.`. All 7,680 CSI payloads and indices match. The six full streams are compared byte for byte against RTL in `5_board/ps/evidence/tgn_b_csi`. |
| V-D | Simulated and board TGn-B PER | `per.`, `board.`, `fig07.`. The g3 run recorded 619 errors in 1,600 packets. The paired recipe joins 160 raw board flags with integer RTL outcomes and checks 160 matches. |
| V-E | Area, timing, throughput and INA226 power | `hw.`, `perf.`, `cx.`, `power.`. g3 reports give +0.029 ns WNS and +0.006 ns WHS. The measured PL mean is 2.67 W over 684 readings at 0.25% streaming duty. See `5_board/ps/evidence/power`. |
| V-F | Design-space and resource–latency comparisons | `dse.`, `lat.`, `arch.`. The two PE counts are compared at 64/4 banks, and both 32/2 configurations are checked at 540 RAMB18. |
| V-G | Published hardware and this work | `lit.`, `cx.`, `hw.`, `lat.`, `power.`, `board.`, `boardaf.`. Prior-work values are transcribed from the cited papers. |
| V-H | A–F generalization and weight-set comparison | `af.`, `boardaf.`, `mixed.`, `hw.`. The locked screening rule is in `6_experiments/board_af2/DESIGN_FIXED_BEFORE_RESULTS.md`. The current selection, paired outcomes, bootstrap inputs, mixture CSI and closed build are in `5_board/ps/evidence`. |
| VI | Summary | Uses the same sources as Sections III–V. |

The printed timing-closed A–F outcome comes from the PS builds. The g3 and g3m bitstream identities are bound to the
board campaigns, and the clocks and routed slacks are checked from the corresponding implementation records.
The mixture build's three CSI cases match 3,840 RTL words. The paired board replay has 2,207 TGn-B and 1,909
mixture-weight errors over the same 4,800 packets. The checker recomputes the 11.4–15.6% channel-bootstrap interval
from the paired case-level outcomes. [Board results and procedures](BOARD_TEST.md)

Procedure constants and a few observations quoted from prior publications are documented under `not_backed` in the
numeric inventory. Table cells and plot inputs are checked separately by their generators. Historical PS-free experiments
remain available as optional engineering references. The figures, tables and numbers above bind to the PS results.
