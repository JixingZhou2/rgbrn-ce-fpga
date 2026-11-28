# Design space of the channel-first engine (Sec. V-F, Table IV)

The eight PE and bank configurations return bit-exact results across 12 isolated RTL frames each.
With the 64/4 profile, reducing the PE count from 64 to 32 per engine lowers post-synthesis LUT usage
from 185,093 to 144,106 and DSP usage from 1,622 to 1,366. Isolated latency increases from 1,417 to
1,865 cycles. The 32/2 profile uses 540 RAMB18 and needs 2,105 cycles at 64 PEs per engine or 2,119
cycles at 32 PEs per engine. See [recorded latency and resource counts](../../docs/DSE.md).

## Result (Table IV as printed in the manuscript)

Datapaths = PEs per engine x 2 engines x 2 spatial lanes. Cycles and us are the isolated latency of a frame in the
12-frame RTL simulation (`results/rtl_latency/<tag>/latency.csv`); a dagger marks a configuration that is ready by the readiness bound (derived, see boundary 4).
Resources are post-synthesis, out of context, of the scope in boundary 1.

| PE/engine | Banks | Datapaths | Cycles | us | LUT | FF | DSP48E2 | RAMB18 | tag in `results/` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| 64 | 64/4 (deployed) | 256 | 1,417 | 7.09 (dagger) | 185,093 | 176,072 | 1,622 | 1,080 | `pe64x64_b64` |
| 64 | 32/2 | 256 | 2,105 | 10.53 (dagger) | 191,203 | 189,413 | 1,622 | 540 | `pe64x64_b32` |
| 64 | 16/1 | 256 | 3,547 | 17.74 | 193,017 | 194,645 | 1,622 | 270 | `pe64x64_b16` |
| 32 | 64/4 | 128 | 1,865 | 9.33 (dagger) | 144,106 | 159,624 | 1,366 | 1,080 | `pe32x32_b64` |
| 32 | 32/2 | 128 | 2,119 | 10.60 (dagger) | -- | -- | -- | 540 | `pe32x32_b32` (latency only) |
| 32 | 16/1 | 128 | 3,561 | 17.81 | -- | -- | -- | 270 | `pe32x32_b16` (latency only) |

Banks 8/1 (latency only, no synthesis): 6,403 cycles = 32.02 us (64+64, `pe64x64_b8`) and 6,417 cycles = 32.09 us (32+32, `pe32x32_b8`).
`--` = latency simulated, not synthesised; the RAMB18 of such a row is the count of the synthesised 64+64 row with the same bank profile (derived: the map memory is set
by the bank profile alone, which both synthesised rows at 64/4 confirm with 1,080).

Bank profiles against the deployed 64/4 profile at 64+64 PEs (Sec. IV-B, which prints the cycle counts 2,105 and 3,547): 32/2 banks cost +48.6 % cycles (2,105 against 1,417) and halve the map memory (540 against 1,080 RAMB18); 16/1 banks cost +150.3 % (3,547; 270 RAMB18).
The same RTL with 32+32 PEs at 64/4 banks needs +31.6 % cycles (1,865) and 128 instead of 256 PE datapaths.

## What each column is

| Quantity | Definition | File |
|---|---|---|
| latency (cycles) | `output_valid - frontend_launch` of a frame of `latency.csv`; 12 isolated frames, every frame of a run has the same latency; us = cycles / 200 (5 ns per cycle, the nominal CE clock) | `results/rtl_latency/<tag>/latency.csv` |
| bit-exactness | `summary.json` of the same run: status PASS, `cpp_bit_exact` true, independent Python integer model 0 mismatches over 393,216 map values, 1,536 H components and 36 scalars; worst frame NMSE against FP64 -36.36 dB (identical in all eight runs) | `results/rtl_latency/<tag>/summary.json` |
| LUT | `CLB LUTs*` of the flat post-synthesis utilisation report = LUT as logic + LUT as memory (for the deployed row 174,179 + 10,914) | `results/results.csv` columns `clb_lut`, `lut_logic`, `lut_mem` |
| FF, DSP48E2, RAMB18 | `CLB Registers`, `DSPs`, `RAMB18` of the same report; RAMB36 is 0 in every row | `clb_ff`, `dsp48e2`, `ramb18`, `ramb36` |
| setup / hold slack | Design Timing Summary of the post-synthesis timing report (no placement or routing delay) | `setup_wns_ns`, `hold_whs_ns`, `worst_setup_path`, `worst_hold_path` |
| `map_ramb18_equiv` | RAMB18 equivalents of the feature-map memories counted from the synthesised primitives | `reports/<tag>/map_bram_inventory_synth.json` |

## Grid, flow and weights

* Engine PE counts of the two physical engines: `64+64` (deployed) and `32+32`. Bank profiles (15 per-layer bank counts: the even indices are the eight 24-bit boundary maps, the odd indices the seven 1-bit maps):
  `b64` = 64,4,64,4,...,64 (deployed), `b32` = 32,2,..., `b16` = 16,1,..., `b8` = 8,1,.... Tag of a configuration: `pe<A>x<B>_b<N>`; eight configurations.
* **Weights: the six V3 MEM images** of the deployed TGn-B checkpoint (`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3`; checkpoint `2_training/checkpoints/paper_model/model.pt`; the simulations carry the
  checkpoint hash `b329c62f...74876ca`). The weights are compile-time constants, so LUT and DSP counts depend on them: the standalone core rebuilt with the earlier v6 images reports 177,681 LUT and 1,831 DSP48E2
  (`4_fpga/README.md`, sections 5 and 6) and is not comparable with Table IV.
* RTL simulation: `run_sims.ps1` runs `3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first/scripts/verify.py --spatial-lanes 2 --engine-pe <A,B> --banks <profile> --frames 12 --traffic isolated` (XSim, Vivado 2025.2).
* Synthesis: `hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl -interface stream -period 5 -profile <15 bank counts> -stage synth -engine-pe <A,B> -params params_v3`
  (Vivado 2025.2, part xczu9eg-ffvb1156-2-e, `synth_design -mode out_of_context -flatten_hierarchy rebuilt`; clock 5.000 ns on `clk`, `HD.CLK_SRC BUFGCE_X0Y48`, 2 % setup-only clock uncertainty, input and output delays 10 % of the period (max) and 0 (min),
  no false or multicycle paths: `results/reports/<tag>/build_config.json` and `timing.xdc`, identical in every run). The deployed configuration and `pe64x64_b32` ran with four synthesis threads, and the other two with two threads.
* Integrity of the runs (`results.csv`, columns `sources_vs_baseline`, `config_keys_differing_from_baseline`): every file the build froze (RTL, block-memory IP files, six MEMs, build scripts) has the SHA-256 of the baseline for the three new CF2 runs
  (`IDENTICAL`). The configuration differences are `banks`, `banks` with `synthesis_threads`, or `engine_pe` with `synthesis_threads`.

## Interpretation

1. **Scope of the resources.** The synthesis top is `cf_profile_top`, a wrapper of `ce_cf_stream` (`build_config.json`: `top`, `synthesis_top`): the single-clock stream adapter with its two one-frame buffers and the accelerator (frontend, boundary and binary maps, two engines, scheduler, backend).
   It does not contain the receiver, the receiver-side adapter with its two asynchronous FIFOs, DMA or JTAG. These are not the routed implementation numbers of Table III (`../resource_scope/`, `4_fpga/README.md`).
2. **Pre-route, out of context.** LUT counts are taken after `synth_design`, before `opt_design`; the Vivado report states that the final LUT count after implementation is typically lower. No I/O buffers are inserted in OOC mode.
   No placement, routing, clock-frequency (fmax) or power result exists for any configuration of the sweep. The routed job (`run_route_job.ps1`, `route_wrapper.tcl`, `retime.tcl`) was prepared and not executed for the paper.
3. **Setup and hold.** All four current syntheses report +1.417 ns setup slack on the same two registers in the frontend SNR estimator
   (`u_core/u_accelerator/u_front/u_snr/xs_reg[2]/C -> ...noise_est_reg[10]/R`). The -0.047 ns hold slack at input `in_tag[0]` is an
   out-of-context, pre-placement estimate. The complete routed V3 receiver reports +0.006 ns hold slack (Table III).
   Every `build_result.json` sets `timing_reports_require_review: true`.
4. **Readiness is derived.** A receiver-level RTL simulation exists for the deployed configuration only: the estimate is ready at receive cycle 849 (`7_paper_results/data/latency_constants.json`, `estimate_ready_rx_cycles`). The other rows use ready cycle = L/2 + 141, with L the isolated latency in CE cycles
   (two CE cycles per receive cycle; 141 is a fitted constant for the input, output and clock-crossing handshakes whose split is not logged: 1,417 / 2 + 141 = 849.5 against 849 simulated) and the bound of 1,708 receive cycles (`ce_core_cf_adapter.sv`). Margins: 858.5 (64/4), 514.5 (64+64, 32/2), 634.5 (32+32, 64/4), 507.5 (32+32, 32/2) cycles;
   `claim_numbers.py` prints these margins and the misses for the 16/1 and 8/1 profiles.
5. **Latency-only rows.** The records for `pe64x64_b8`, `pe32x32_b8`, `pe32x32_b16` and `pe32x32_b32` have status `LATENCY_ONLY`.
   The feature-map memory count shown for each 32+32 row follows the corresponding bank profile of the synthesized 64+64 row.
6. **Traffic.** The sweep runs 12 isolated frames per configuration. Figure 5's 673-cycle saturated interval comes from a separate RTL simulation of the deployed configuration.
   The [PS board records](../../5_board/ps/README.md) document that configuration's receiver replay.
7. **Thread count.** Two of the four synthesis rows used four threads and two used two. The thread count does not change the numbers: the 4-thread baseline and the recorded 1-thread synthesis of the same RTL and MEMs (`../tgn_af/eval/hw_synth/synth_v3_tgnb/build_result.json`) differ only in the thread field
   and in `thread_check.json` their flat utilisation reports (201 lines) and timing-summary blocks are identical. A same-configuration comparison of a 2-thread against a 4-thread run was not made.
8. **One run per row.** Each row is one synthesis run; no repeat of a run was made, so no run-to-run spread is stated. A different Vivado version or other directives can move the LUT and FF counts in the last digits.

## Run record

`results/jobs.csv` (job table written by the lane and queue scripts) and `results/reports/<tag>/run_info.json`:

| run | threads | start | end | wall (s) | `synth_design` (s) | Vivado main-process peak (MB) | exit |
|---|---:|---|---|---:|---:|---:|---:|
| `pe64x64_b64` | 4 | earlier V3 synthesis of the deployed core, not repeated for this sweep (no job row) | | | | | |
| `pe64x64_b32` | 4 | 2026-11-25 17:15:01 | 17:53:35 | 2,314 | 1,456 | 7,379 | 0 |
| `pe64x64_b16` | 2 | 17:54:06 | 19:17:15 | 4,989 | 3,768 | 7,195 | 0 |
| `pe32x32_b64` | 2 | 19:17:36 | 20:34:58 | 4,642 | 4,002 | 6,963 | 0 |

* `pe64x64_b32` was launched together with a first attempt of `pe64x64_b16`; that attempt was stopped twice because the free RAM of the shared machine ran out while other jobs were running, and its partial directory was removed.
  From 17:28 exactly one Vivado job ran at a time (the jobs of this table do not overlap in `jobs.csv`); every reported run is one complete run with exit code 0.
* Memory: `results/mem_samples.csv` (once a minute, `mem_sampler.ps1`): a 2-thread job reaches 13,779 MB (`pe32x32_b64`, 35 samples) summed over the Vivado process tree during technology mapping (8 processes), with a minimum of 1.9 GB free RAM
  while other jobs held part of the memory; after `synth_design` the tree is 2 processes. `pe64x64_b32` (4 threads) and `pe64x64_b16` were not sampled continuously. Plan 14 GB of free RAM for a 2-thread job.

## Files

| Path | Content |
|---|---|
| `README.md`, `claim_numbers.py` | this page and the offline check of current Table IV, resource and latency claims, and the recorded evidence (no Vivado, standard library, `--results DIR` for a fresh output) |
| `results/results.csv`, `results/table.md` | the recorded sweep and historical predecessor, preserved with their original values. Table IV uses the eight current configurations |
| `results/reports/<tag>/` | small evidence of each synthesis run: `build_config.json`, `build_result.json`, `map_bram_inventory_synth.json`, `timing.xdc`, `cf_profile_top.sv` (the OOC wrapper with the PE and bank parameters), `run_info.json` where the runner wrote one. Vivado reports and logs are not shipped (they carry host and path strings); every number that matters is in `results.csv` |
| `results/rtl_latency/<tag>/` | `latency.csv` (12 frames) and `summary.json` (bit-exactness) for the current configurations and the archived predecessor |
| `results/jobs.csv`, `results/mem_samples.csv`, `results/thread_check.json` | run record, memory samples, thread-count comparison (`<WS>` marks workstation paths removed by `tools/scrub_paths.py`; provenance only, no script reads them) |
| `run_sims.ps1` | the eight RTL simulations (resumable; `-Plan` prints the commands) |
| `run_synth_lane.ps1` | OOC synthesis lane for a list of tags (4 threads; this started `pe64x64_b32`) |
| `run_synth_queue.ps1`, `run_synth_queue_v3.ps1` | serial queue runners (one Vivado job at a time, free-RAM guard, 2 threads). The first (`run_synth_queue.ps1`, "v2" in the run records, after the lane script) started `pe64x64_b16`; version 3, which never rewrites `queue.txt` and keeps its progress in `queue.state.txt`, recorded its end, ran `pe32x32_b64` and started the archived predecessor job (the `runner` field of each `run_info.json` names the script) |
| `run_pred_job.ps1` | archived predecessor synthesis helper |
| `collect.py` | extracts the numbers from the run directories into `results.csv`, `table.md`, `reports/` and `rtl_latency/` (the layout of `results/`) |
| `mem_sampler.ps1` | the memory sampler that wrote `mem_samples.csv` |
| `run_route_job.ps1`, `route_wrapper.tcl`, `retime.tcl` | prepared routed run of the baseline with a tighter clock and re-timing of the routed netlist; **not executed for the paper**, no routed or fmax result of the sweep exists |

## Repeat (repository root; Vivado 2025.2 from `VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO` (install directory or `vivado.bat`) or `PATH`, Python from `RGBRN_PYTHON` / `CF_PYTHON` / `HWAXI_PYTHON` or `PATH`)

```powershell
# 1. offline: the recorded numbers (seconds)
python -B 6_experiments/dse/claim_numbers.py

# 2. RTL latency of the eight configurations (XSim; each run in a fresh directory below 3_simulation/rtl_cosim/verification/dse;
#    resumable: only runs that ended PASS are skipped, any other existing run directory counts as failed (remove it to repeat), exit code 1)
.\run.ps1 dse-sim -Print          # the eight verify.py commands
.\run.ps1 dse-sim -Run

# 3. out-of-context synthesis, one Vivado job at a time (30-85 min per job in the record, about 14 GB free RAM for a 2-thread job)
#    queue file work\dse\queue.txt (create it first), one job per line (absolute path for ps1 jobs; quote one with spaces):
#      synth pe64x64_b64
#      synth pe64x64_b32
#      synth pe64x64_b16
#      synth pe32x32_b64
.\6_experiments\dse\run_synth_queue_v3.ps1 -Threads 2
#    or a single lane: .\6_experiments\dse\run_synth_lane.ps1 -Lane A -Tags pe64x64_b32,pe64x64_b16

# 4. collect and compare (writes work/dse/results, git-ignored; existing results are never overwritten and the tracked results/ folder is refused)
python -B 6_experiments/dse/collect.py
python -B 6_experiments/dse/claim_numbers.py --results work/dse/results
```

* The lane and queue runners skip a tag whose run directory holds a finished build, report any other existing run directory as failed (remove it to repeat the tag; with `run_synth_queue_v3.ps1` also remove the job line from
  `work/dse/queue.state.txt`) and exit 1 when a job failed.
* `run_synth_lane.ps1` and the queue runners write the run directories to `4_fpga/build/dse_synth/<tag>/` (git-ignored) and the job logs to `work/dse/`. `collect.py` reads the baseline from `4_fpga/build/dse_synth/pe64x64_b64/build`; the paper's baseline is the V3 synthesis of the
  deployed core (`.\6_experiments\dse\run_synth_lane.ps1 -Lane A -Tags pe64x64_b64` runs the same flow, or point `$env:RGBRN_DSE_BASELINE` at an existing `build` directory).
* The current collection uses `RGBRN_DSE_SIM`, `RGBRN_DSE_SYNTH`, `RGBRN_DSE_BASELINE`, `RGBRN_DSE_JOBS` and `RGBRN_DSE_OUT` to override input and output paths.
## Archived predecessor

The raw sweep also preserves `pred_all32_b64`, the block-per-array predecessor. This row belongs
to the earlier design and is excluded from Figure 5, Table IV and the current numeric checks.
Its 12-frame latency run used the earlier checkpoint (SHA-256 prefix `4239eb32`). The separate
out-of-context synthesis used the predecessor's `build.tcl` and the six V3 MEM files. The source
inventory recorded matches for five predecessor RTL files.

The archived synthesis helper `run_pred_job.ps1` requires the separately maintained predecessor
RTL tree in `RGBRN_BPA_TREE`. `collect.py --include-legacy` includes the archived run when rebuilding
the original sweep table. It uses the tracked `results/rtl_latency/pred_all32_b64/` by default,
or `RGBRN_DSE_PRED_SIM` when set, and accepts `RGBRN_DSE_ADOPTION` for the optional RTL source hashes.
A missing predecessor synthesis directory is recorded as `NOT_AVAILABLE`.

## Checks that were run for this record

* `claim_numbers.py` passes all 34 checks on the current Table IV rows, resource and latency trade-offs, readiness margins, four synthesis records, 96 isolated RTL frames and the four-thread versus one-thread result. The eight RTL trace hashes agree with `7_paper_results/data/dse_latency.csv`.
* A historical collection replay matched the archived `results.csv` apart from the two provenance columns. Its `table.md` and evidence copies matched after accounting for path scrubbing in the predecessor's `run_info.json`.
* The original Vivado utilization and timing reports matched the archived `results.csv` for all five historical synthesis runs, including the predecessor.

## Not verified

* The sweep itself was not repeated in the packaging passes (no Vivado or XSim run); the recorded numbers are those of the 2026-11-25 runs. A repeat on another host is expected to reproduce latency and RAMB18 / DSP counts exactly and may move LUT and FF counts in the last digits.
* The receiver-level ready cycle of the seven non-deployed configurations (derived) and any clock frequency beyond the nominal 200 MHz.
