# Timing closure of the mixture-weight bitstream (200 MHz CE clock)

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

**Status: DONE (2026-11-26). The mixture-weight (TGn A-F) build meets all timing constraints: attempt `att2_from_placed`, routed design, WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns, with the CE clock at 200 MHz and the receiver clock at 100 MHz. Bitstream SHA-256 `8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93` (not shipped: it contains AMD IP). Board re-verification: done, [`../board_tc/`](../board_tc/README.md).**

The timing-closed PS-free mixture implementation reproduced all 4,800 main-stage outcomes of the first
functional mixture build and its CSI read-back. [Recorded PS-free board replay](../board_tc/README.md).

## Earlier PS-free bitstreams

| Weights and build | Bitstream (SHA-256) | Routed timing | Used for |
|---|---|---|---|
| TGn-B (deployed) | `b355228f...a8c1` | closed: WNS +0.096 ns, WHS +0.010 ns | Earlier TGn-B PER and paired A–F replay |
| TGn A-F mixture, timing-closed build (2026-11-26) | `8a27d850...fa93` | closed: WNS 0.000 ns, WHS +0.006 ns | Earlier mixture replay and CSI read-back of three cases ([`../board_tc/`](../board_tc/README.md)) |
| TGn A-F mixture, first functional build (2026-11-24) | `7bd2762d...5e44` | not closed: WNS -0.172 ns, WHS +0.010 ns | first produced the mixture-side outcomes ([`../board_af2/`](../board_af2/README.md)); earlier CSI read-back and TGn-B PER of that build in [`../mixed_weights/`](../mixed_weights/README.md) |

Sources: `bitstream_record.json`, `recorded/att2_from_placed/`, `../mixed_weights/mixed_build_provenance.json`, `../resource_scope/inputs/fpga_implementation.csv`, `../board_af2/raw/M_campaign_{v3,mixed}/summary.json`.
No bitstream is tracked in this repository (each contains AMD IP; see `release/ASSETS.md` and `NOTICE.md`).

## Attempts [`recorded/STATUS.json`, `recorded/<attempt>/`]

The attempts start from the `opt_design` checkpoint of the first mixture build (TGn-B RTL and block design with the six mixture-weight MEM images; MEM binding in `../mixed_weights/mixed_build_provenance.json`). `att1_incr` requested the incremental flow with the routed checkpoint of the TGn-B build as its reference. Vivado rejected the reference (60.40 % cell matching, below the 80.00 % threshold of the incremental flow) and `place_design` ran in the default flow [`recorded/att1_incr/incremental_messages.txt`]. `att2_from_placed` continues from that placement. Synthesis was not repeated: the closed build is a new implementation of the netlist of the first mixture build.

| Attempt (local time) | What was run | Recorded outcome |
|---|---|---|
| first launch (2026-11-25 21:08, `recorded/gate_log.txt`) | a gate script waited from 19:03 until the design-space synthesis queue had finished and memory was free, then started `att1_incr` | the launch ended with exit code 1 within the same second and left no output |
| `att1_incr` (23:46 - 01:03) | incremental flow requested (`-incr 1`, directive `TimingClosure`, reference: routed TGn-B checkpoint) and rejected by Vivado; `place_design` without a directive, in the default flow | `place_design` finished after 4,006 s and wrote `placed.dcp`; the script then stopped on a report command (`ERROR: [Vivado 12-3769] -no_detailed_paths cannot be used with -max_paths or -nworst`, `messages.txt`): no timing report, no routing. The command was corrected before the next attempt |
| `att2_from_placed` (01:05 - 06:43) | from `placed.dcp` of `att1_incr`: `phys_opt_design -directive AggressiveExplore`, `route_design -directive Explore`. The post-route `phys_opt_design` passes of the script run only if timing is not met and did not run | after `phys_opt_design`: WNS +0.271 ns, WHS -0.210 ns (hold not yet fixed before routing). **Routed: WNS 0.000 ns, TNS 0.000 ns, WHS +0.006 ns, THS 0.000 ns, WPWS +0.500 ns; all user specified timing constraints met.** Bitstream written; 20,273 s in total, of which routing 19,065 s |

Routed timing by clock [`recorded/att2_from_placed/timing_routed.txt`]:

| Clock | Frequency | WNS (ns) | WHS (ns) | WPWS (ns) | Failing endpoints |
|---|---|---|---|---|---|
| `clk_out2_system_clk_wiz_0_0` (CE) | 200.020 MHz | 0.000 | +0.006 | +1.958 | 0 |
| `clk_out1_system_clk_wiz_0_0` (receiver) | 100.010 MHz | +1.223 | +0.010 | +4.457 | 0 |
| debug hub | 20 MHz | +14.643 | +0.017 | +24.468 | 0 |

Over the whole design no endpoint fails (847,193 setup, 847,085 hold and 246,012 pulse-width endpoints). The design WPWS of +0.500 ns belongs to the 300 MHz input clock. A setup slack of 0.000 ns means that the worst setup path meets its requirement with no margin.

## Closing criterion and use of the result

`flow.tcl` writes a bitstream only when the final timing summary has no failing setup, hold or pulse-width path (`result.json`, `"closed": 1`). `att2_from_placed` met this after routing and wrote the bitstream. `bitstream_record.json` holds the size and SHA-256 of the bitstream and of its probe file. The board run recorded the same hashes, and [`../board_tc/check_board_tc.py`](../board_tc/check_board_tc.py) compares them.

On the board ([`../board_tc/`](../board_tc/README.md)) this bitstream gave the outcomes of the first mixture build on all 4,800 stage-M packets, and its CSI words on three cases equal the mixed-weight RTL capture. The records of the first build in `../board_af2/` and `../mixed_weights/` are unchanged and stay valid for that build.

## Commands (repository root)

```powershell
python -B 6_experiments/timing_closure/check_timing_closure.py      # consistency of the recorded attempts (standard library)
python -B 6_experiments/board_tc/check_board_tc.py                  # includes the bitstream record against the board run

# repeat of the closing sequence (Vivado 2025.2 and the AMD Viterbi IP licence of the build that produced the checkpoint; hours)
$env:VIVADO = '<Vivado 2025.2 install directory>'     # or CF_VIVADO / HWAXI_VIVADO, or vivado.bat on PATH
# step 1, placement as in att1_incr (only placed.dcp is needed: the run may be stopped once flow.log shows "TIMING placed")
6_experiments\timing_closure\run_attempt.cmd att1 -optdcp <mixed build>\zcu102_jtag.runs\impl_1\system_wrapper_opt.dcp
# step 2, as att2_from_placed
6_experiments\timing_closure\run_attempt.cmd att2 -startdcp <repository>\work\timing_closure\att1\placed.dcp -from physopt `
    -physopt_dir AggressiveExplore -route_dir Explore -post_dir AggressiveExplore -post2_dir AggressiveFanoutOpt
python -B 6_experiments/timing_closure/finalize.py work/timing_closure/att2 work/timing_closure/results --project-params <MEM directory of the build project>
```

`run_attempt.cmd` takes relative `-optdcp`, `-startdcp`, `-refdcp` and `-resdir` paths from the directory it is called from, and its exit code is that of Vivado (2 for a usage or setup error, 1 when Vivado ends with 0 but wrote no `result.json`).
The checkpoints are products of your own builds (`4_fpga/rebuild_board_psfree_mixed.ps1` for the mixture weights); they are not shipped. Step 1 omits the options `-refdcp`, `-incr 1` and `-incr_dir TimingClosure` of the recorded `att1_incr`: Vivado rejected that incremental request, and the recorded placement is that of the default flow.
Implementation results differ between machines and runs; with a recorded setup slack of 0.000 ns, a repeat may end with a negative slack.
For orientation: opening the checkpoint took about 140 s, `place_design` 4,006 s, `phys_opt_design` 127 s and `route_design` 19,065 s (`recorded/*/flow_log.txt`); the peak memory reported by Vivado was about 12 GB (tool log, not part of the record).

## Staging the records (maintainer step)

`recorded/` was staged after `att2_from_placed` had ended (time in `recorded/STATUS.json`):

```powershell
$env:RGBRN_PRIVATE_RULES = '<untracked private rules file of tools/scrub_paths.py>'    # required by collect_records.py
python -B 6_experiments/timing_closure/collect_records.py --source <directory with the att* folders> --force
python -B 6_experiments/timing_closure/check_timing_closure.py
```

`collect_records.py` copies only wrapper lines, flow logs (as `.txt`), `result.json`, excerpts of the timing summaries, error lines and the Vivado messages on a rejected incremental request, all through `tools/scrub_paths.py`. It does not write `bitstream_record.json`. `recorded/att1_incr/incremental_messages.txt` (the three message lines of the `att1_incr` tool log) was added after that staging and listed in `RECORDED.sha256`; the other recorded files are those of the staging.

## Files

| File | Content |
|---|---|
| `flow.tcl` | non-project implementation flow: place, phys_opt, route, optional post-route phys_opt, reports, bitstream only if timing is met |
| `run_attempt.cmd` | batch launcher of one attempt (console output and exit code kept in the attempt folder) |
| `finalize.py` | result record of a finished attempt with the MEM-binding check |
| `collect_records.py`, `check_timing_closure.py` | staging and check of `recorded/` |
| `recorded/`, `RECORDED.sha256` | the records (text only) and their hashes |
| `bitstream_record.json` | size and SHA-256 of the bitstream and probe file written by `att2_from_placed` |

Differences to the campaign scripts: input checkpoints and output directories are options (the campaign used fixed workspace paths), and a used attempt directory is refused. The gate script and the dry-check scripts of the campaign are not shipped.

## Verification

* `check_timing_closure.py` checks the recorded hashes, the timing lines of each flow log against `recorded/STATUS.json` and the timing excerpts, that an attempt is marked closed only if its `result.json` meets every slack condition, and that an attempt that requested the incremental flow has its Vivado messages recorded (it prints them).
* `check_board_tc.py` compares `bitstream_record.json` with the flow log (path and size) and with the hashes recorded by the board run.
* `flow.tcl`, `run_attempt.cmd` and `finalize.py` of this folder were not executed; the recorded attempts ran the campaign's own versions. No `finalize.py` record exists for the closed attempt, so this folder holds no utilization or power figures for it.
* Full timing reports, checkpoints and the bitstream are not shipped.
