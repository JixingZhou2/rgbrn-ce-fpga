# FPGA packaging validation record

## PS-based receiver and diagnostic

The paper's measured V3 and mixed receivers passed routing, setup, hold,
pulse-width checks, bus-skew checks and DRC. Their measured-build descriptors
and hashes are in [PS build evidence](evidence/ps_routed.json). The prepare and
implementation commands regenerate these configurations from the RTL and IP
customizations in this repository.

| Check executed for this package | Result |
|---|---|
| Vivado 2025.2 RTL-mode V3 preparation from a relocated source-only copy | Passed. Block design and wrapper generated, all six V3 parameter files checked. |
| Vivado 2025.2 RTL-mode mixed preparation through the PowerShell launcher in a fresh output path containing spaces | Passed. The staged mixed MEM bytes match the measured build. |
| Compare both freshly generated block designs to the measured V3 block design | Passed. Component types, nets, interfaces, and addresses agree. Both generated PS init scripts match the measured PS init SHA-256. |
| Compare regenerated V3 MEM values to the measured V3 MEM values | Passed. All weight words agree. The packaged V3 byte hashes differ after a comment edit. |
| Signoff parser on both measured routed report sets | Passed. The sanitized evidence records routed timing, DRC, bus-skew and resources. |
| FPGA Python unit tests | 27 passed. |
| PowerShell and Bash launcher option checks | Passed. The Bash wrapper parsed and resolved the real Windows Vivado batch launcher. |
| Standalone PSAXI diagnostic | Vivado regenerated the block design and bitstream through synthesis, placement and routing. WNS +6.611 ns, WHS +0.027 ns, WPWS +3.656 ns, zero failing endpoints. |
| Fresh V3 implementation from the prepared RTL project | Vivado started the serial project run and queued its out-of-context and top synthesis dependencies. A fresh end-to-end route was still running during packaging. |

The measured implementations are the sources of the recorded timing and board
observations. The clean preparation checks establish portability of the staged
recipes and do not add a new hardware measurement. Build products and raw host
reports stay in the local scratch directory.

## Earlier packaging checks

The sections below record earlier OOC and optional JTAG-to-AXI verification. The
OOC-linked DCP board preparation discussed below is a separate build exercise.

## Environment

| item | value |
|---|---|
| Host tool | AMD Vivado v2025.2 (64-bit), SW Build 6299465, IP Build 6300035 |
| Device | `xczu9eg-ffvb1156-2-e` |
| Python | 3.12.14 (`CF_PYTHON` env var) |
| OS / shell | Windows, PowerShell 5.1 for the `.ps1` wrappers; Vivado batch for Tcl |
| Core configuration | `-interface stream -period 5 -profile 64`, B64/M4 maps, OOC |
| Parameters | v6 (default, `ip/openofdm_rx/verilog/bnn_params/`) |
| Validation output root | `4_fpga/_build_test/` (deleted after validation; git-ignored) |

All commands below were run from the repository root or from
`4_fpga/_build_test/`; `CF_PYTHON` was exported in the shell for every run.

## 1. CE core prepare — PASS

Command (identical to `rebuild_core.ps1 -Stage prepare`):

```
vivado -mode batch -notrace \
  -source <repo>/hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface stream -period 5 -profile 64 -stage prepare \
           -out <repo>/4_fpga/_build_test/prepare
```

Result: exit code 0, marker `CF-BUILD-PREPARED`, elapsed ≈ 1.5 min
(23:23:27–23:25:01 local).  The first attempt failed before this because the
shipped `channel_first/ip` layout was flattened; it was corrected to the
`cf_bram*/cf_bram*.xci` layout that `build.tcl` globs, and the prepare re-run
passed.  The committed tree is the corrected layout.

Captured artifact summary:

* `CF-BUILD-SNAPSHOT: 41 SHA256-verified inputs` (14 active RTL files, 18 XCIs,
  6 MEMs, 3 workflow scripts).
* `build_config.json`: `interface=stream`, `banks=[64,4,...]`, `period_ns=5`,
  `clock_site=BUFGCE_X0Y48`, `mode=out_of_context`, `stage=prepare`.
* `source_manifest.json`: parameters directory resolves to
  `hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params` (v6).
* The 18 `read_ip` calls emitted the expected
  `[Vivado 12-13650] IP ... has been moved from its original location` warnings
  (the XCIs are read from the frozen build snapshot, not from `ip/`); these are
  informational.

## 2. CE core synthesis — PASS

Command (`rebuild_core_synth.ps1` / `rebuild_core.ps1 -Stage synth`):

```
vivado -mode batch -notrace \
  -source <repo>/hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface stream -period 5 -profile 64 -stage synth \
           -out <repo>/4_fpga/_build_test/synth
```

Result: exit code 0, marker `CF-BUILD-COMPLETED`, elapsed ≈ 61 min
(23:29:07–00:30:23 local).

Build-created log/report excerpts of interest:

* `CF-BUILD-SNAPSHOT: 41 SHA256-verified inputs` (`$readmem` of all six MEMs
  reported successful during elaboration).
* `synth_design -top cf_profile_top -part xczu9eg-ffvb1156-2-e -mode
  out_of_context -flatten_hierarchy rebuilt`.
* `build_result.json`:

```json
{"architecture":"channel_first_spatial2_grouped","spatial_lanes":2,"banks_per_lane":true,"engine_pe":[64,64],"engine_owners":[[0,1,2,3],[4,5,6]],"status":"COMPLETED","stage":"synth","period_ns":5,"setup_slack_ns":1.417,"hold_slack_ns":-0.047,"RAMB18E2":1080,"RAMB36E2":0,"map_RAM18_equivalents":1080,"DSP48E2":1831,"blackbox_count":0,"LUT_primitives":228377,"FF_primitives":169286,"timing_reports_require_review":true,"synthesis_threads":1}
```

* `reports/utilization_synth_flat.rpt` top rows:
  
  ```
  | CLB LUTs                  | 177681 | ... | 274080 | 64.83 |
  |   LUT as Logic            | 166776 |
  |   LUT as Memory           |  10905 |
  | CLB Registers             | 169286 | ... | 548160 | 30.88 |
  | CARRY8                    |   8121 | ... |  34260 | 23.70 |
  | Block RAM Tile            |    540 | ... |    912 | 59.21 |
  |   RAMB18E2 only           |   1080 |
  | DSPs                      |   1831 | ... |   2520 | 72.66 |
  ```
  Flat report; blackbox cells: 0.  The hierarchical report
  (`reports/utilization_synth.rpt`) breaks the same counts down per engine/PE;
  the map-specific BRAM inventory is `map_bram_inventory_synth.json`
  (15 maps x 2 spatial lanes, 64/4 banks per map = 1,080 RAM18-equivalents, all
  synthesized as RAMB18E2).
* `reports/timing_synth.rpt` (setup/hold, OOC clock `clk`, 5 ns):
  
  ```
  Clock Summary: clk  {0.000 2.500}  5.000 ns  200.000 MHz
  Design State: Synthesized (out of context)

    WNS(ns) TNS(ns) TNS Fail  WHS(ns)  THS(ns) THS Fail  WPWS(ns) TPWS Fail
     1.417   0.000        0   -0.047  -67.050      4130     1.958         0
  ```
  TNS/THS total endpoints 706,604; WPWS total endpoints 188,129.
  All setup paths are met at post-synthesis (WNS +1.417 ns, 0 failing endpoints);
  `check_timing_synth.rpt` reports 0 unconstrained internal endpoints, 0 no-clock
  endpoints and 0 pulse-width violations.  **Hold is not
  met in the post-synthesis OOC estimate** (WHS −0.047 ns, THS −67.050 ns,
  4,130 failing endpoints).  This is the ordinary synthesis-stage estimate with
  Vivado's hold clock/jitter model and no place-and-route; hold is a
  place-and-route sign-off quantity and the earlier routed r1 build reported WHS
  +0.010 ns.  A synthesis-only run therefore does not close hold and this is not
  a sign-off.

Note: `-stage synth` timing is a post-synthesis estimate on an out-of-context
5 ns clock with 2 % setup uncertainty and 10 % I/O delay budgets; it is **not**
the paper's routed board-timing sign-off.

## 3. Core netlist export for the board flow — PASS

Input: `synthesized.dcp` from section 2.

```
vivado -mode batch -notrace \
  -source <repo>/hardware/openwifi-hw-cf2r2/channel_first/scripts/export_synth_for_board.tcl \
  -tclargs -input <repo>/4_fpga/_build_test/synth/synthesized.dcp \
           -out <repo>/hardware/openwifi-hw-cf2r2/channel_first/board_export_validate
```

Result: exit code 0, marker `CF-BOARD-EXPORT-PASS`, ≈ 11 min
(00:30:45–00:41:31 local).  `export_result.json`:

```json
{"status":"PASS","timing_constraints_cleared":true,"physical_data_excluded":true,
 "blackbox_count":0,"clocked_register_count":196661,"RAMB18E2":1080,"RAMB36E2":0,
 "DSP48E2":1831,"FF_primitives":169286,"LUT_primitives":228643,
 "internal_post_synthesis_setup_slack_ns":1.417,
 "internal_post_synthesis_hold_slack_ns":0.070,
 "internal_timing_report_status":"GENERATED_POST_SYNTHESIS_ONLY",
 "board_timing_not_yet_validated":true}
```

The export first printed `CF2-EXPORT-ARCHITECTURE-PASS` (source/architecture
checks) and wrote `cf_profile_top_netlist.dcp` (≈ 96.9 MB),
`ce_cf_stream_netlist.dcp` (≈ 12.5 MB), stubs, `ports.tsv` and
`source_manifest.json`.  The internal register-to-register hold slack of this
checkpoint is **+0.070 ns**; the −0.047 ns WHS in section 2 is the
all-path/OOC-I/O hold figure, not an internal reg-to-reg failure.  Hold remains a
place-and-route sign-off quantity and the earlier routed r1 build reported +0.010 ns.

## 4. ZCU102 board prepare (`-ce-mode dcp`) — PASS with a handled IP-retry quirk

```
vivado -mode batch -notrace \
  -source <repo>/hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102.tcl \
  -tclargs -stage prepare -ce-mode dcp -ce-mhz 200 \
           -project <repo>/hardware/openwifi-hw-cf2r2/channel_first/board_impl_200_validate \
           -out     <repo>/hardware/openwifi-hw-cf2r2/results/validate_board_dcp
```

Result: the flow ran to its completion marker
`CF-BOARD-PREPARED ... (100 MHz RX + 200 MHz CE; no synthesis claim)` at
23:33:38 and created the board project
(`channel_first/board_impl_200_validate/zcu102_channel_first.xpr`) with the
ZCU102 board part `xilinx.com:zcu102:part0:3.4`.

What succeeded before the marker:

* Python source selection (`cf2_board_sources.py`) passed with the 14-file core
  closure, receiver default binding `PASS_FIXED_RECEIVER_CORE_DEFAULTS`, and
  exactly six v6 MEMs (7,576 parameter words).
* 87 source files added; 18 CF2 XCIs + 9 receiver sub-IP XCIs imported and
  generated; block design `system` created, validated, generated and wrapped
  (module references `openofdm_rx` and `ofdm_rx_dma_bridge`).
* Clock profile validation passed: MMCM `CLKFBOUT_MULT_F=4`,
  `CLKOUT0_DIVIDE_F=12` → RX 9.999 ns/100 MHz; `CLKOUT1_DIVIDE=6` → CE
  4.9995 ns/200 MHz.
* Shared-source re-check passed (`--check-binding`).

Known quirk: during sub-IP target generation, `atan_lut` fails its first
`generate_target` customization (`ERROR: [IP_Flow 19-3477] Update of parameter
'MODELPARAM_VALUE.C_INIT_FILE_NAME' failed`).  `build_zcu102.tcl` retries with
the absolute COE path (its own designed fallback, log line
`==   Coe_File now atan_lut.coe, C_INIT_FILE_NAME atan_lut.mif`), generation
then succeeds and the flow continues.  Vivado nevertheless returns exit code 1
because it counts the handled ERROR message; the wrapper therefore accepts a
non-zero Vivado exit when the expected completion marker is present
(`rebuild_board.ps1` / `.sh` print a warning in that case).  This is an
environment/tool behaviour, not a repository defect, and it does not affect the
standalone core flow.

Limits: `-stage prepare` does not synthesize, so the AMD Viterbi IP licence is
not exercised there.  The prepared project contains the receiver sub-IPs as OOC
runs; synthesis/implementation is where the licence is required (see section 6).

## 5. Routed CE core (`-stage route`)

**NOT RUN.**  The packaging window was used for the prepare,
synthesis, export and board-prepare runs above; a routed OOC run needs roughly
1–2 h.  The command is the same flow with `-stage route`
(`rebuild_core.ps1` default).  No routed DCP, timing sign-off or resource
numbers for a routed state are claimed.

## 6. Full board implementation (`implement_board.tcl -stage route`)

**NOT RUN.**  It needs the AMD Viterbi IP licence for the receiver
(`viterbi_v7_0`) and several hours.  Licence probe on this host:
an AMD `Hardware_Evaluation` licence for the Viterbi IP is installed (`viterbi@2014.10`) and an out-of-context `synth_ip` of `viterbi_v7_0` completed with 0 errors (`VITERBI-LICENSE-PROBE: OK`), but this is an evaluation licence (not a production licence) and the full board implementation was not attempted (several hours).

This earlier DCP-link check ended at ZCU102 project preparation. The present
PS-based paper builds use the RTL flow documented above.

## 7. Wrapper smoke tests

* `rebuild_core.ps1 -Stage prepare` was executed end-to-end through
  PowerShell (`-ExecutionPolicy Bypass`) against the real Vivado installation:
  it resolved the script/tool paths, ran the Tcl flow, found
  `CF-BUILD-PREPARED`, printed the output directory and exited 0.  (The test
  output directory `4_fpga/build/core_prepare_*` was deleted afterwards.)
* `rebuild_core_synth.ps1` only forwards to `rebuild_core.ps1 -Stage synth`; its
  PowerShell syntax was parsed successfully.  The full synthesis was executed
  through the direct command of section 2, not through this wrapper.
* The earlier four-step DCP-link wrapper passed a PowerShell syntax parse.
  Its core synthesis, netlist export and board preparation were executed
  individually as described above.

## 8. Absolute-path scan and binary hygiene

* `hardware/openwifi-hw-cf2r2/` was scanned for host paths (the workspace
  root, the Python installation directory, `Anaconda`, the legacy project folder): no remaining
  host path in shipped sources.  The original workspace's hard-coded absolute
  Python fallbacks were replaced by the required `CF_PYTHON` environment
  variable in all Tcl entry points.
* No `.dcp`, `.bit`, `.xsa`, `.wdb`, `.runs/`, `.gen/`, `.cache/`,
  `.ip_user_files/`, `__pycache__/`, vendor `hdl/` or netlists were committed;
  all validation outputs were deleted (see section 9).

## 9. Cleanup

The following were deleted after their results were recorded above:

* `4_fpga/_build_test/` (prepare/synth/board-prepare/licence-probe runs)
* `4_fpga/build/core_prepare_*` (wrapper smoke test)
* `hardware/openwifi-hw-cf2r2/channel_first/board_impl_200_validate/`
* `hardware/openwifi-hw-cf2r2/channel_first/board_export_validate/`
* `hardware/openwifi-hw-cf2r2/results/validate_board_dcp/`

No generated file from validation remains in the repository.

## 10. How to reproduce these checks

```powershell
$env:CF_PYTHON = 'C:\Python312\python.exe'
$viv = 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat'
.\4_fpga\rebuild_core.ps1 -Stage synth -Vivado $viv        # section 2
.\4_fpga\rebuild_core.ps1 -Vivado $viv                     # section 5 (route)
.\4_fpga\rebuild_board.ps1 -Stage prepare -Vivado $viv     # current PS project
```

## 11. Addendum: PS-free board scripts (repository packaging pass, 2026-11-25)

Added after sections 1-10 were recorded.  This pass ran **no Vivado, no board and no
build**; it checked the new scripts statically.

| item | check | result |
|---|---|---|
| `rebuild_board_psfree.ps1`, `rebuild_board_psfree_mixed.ps1` | PowerShell parser (`[System.Management.Automation.Language.Parser]::ParseFile`), `-DryRun` output, refusal of existing directories and of directories outside `hardware/openwifi-hw-cf2r2` | 0 parse errors; dry run prints the BOARD_TEST.md command line and creates nothing |
| `rebuild_board_psfree.sh`, `rebuild_board_psfree_mixed.sh` | read through only (`bash` is not usable on the packaging host: the Windows launcher stub cannot start) | **not executed** |
| `build_zcu102_jtag.tcl`, `build_zcu102_jtag_mixed_20261124.tcl`, `ce_analysis.tcl`, `ce_analysis2.tcl`, `mk_sys_sim.tcl` | `info complete` in the Tcl 8.6 interpreter embedded in Python (`tkinter`); no absolute workstation path; `CF_PYTHON` pattern | pass |
| the two `build_zcu102_jtag*.tcl` scripts | sourced with every Vivado command stubbed out (stage `prepare`, `-weights v3`, `v6`, `mixed`): the real `cf2_board_sources.py` contract (13 compilation units, receiver default binding, six parameter MEMs) and the copy of the six MEM images from `channel_first/model/params_{v3,mixed_af}` and `verilog/bnn_params` ran without error; stopped at the first Vivado IP step (`no IP definition xilinx.com:ip:clk_wiz`, expected with the stubs) | pass up to that step; the block design, synthesis and implementation were **not** exercised |
| `extract_impl_numbers.py` | 15 unit tests on scrubbed report excerpts (`tests/fixtures/`), and a run over the complete reports of the recorded build | pass; headline numbers equal the report values (LUT 217,928, FF 218,881, DSP 1,731, RAMB36 146, RAMB18 1,087, WNS +0.096 ns, WHS +0.010 ns, 4.894 W) |
| SPDX / NOTICE coverage of every `.v/.sv/.vh/.svh` under `ip/openofdm_rx` | `tests/test_build_scripts.py` | pass |

Commands (repository root; no external tools needed):

```powershell
python -B 4_fpga\tests\test_extract_impl_numbers.py    # 15 tests
python -B 4_fpga\tests\test_build_scripts.py           # 12 tests
```

The parameter images of the PS-free build are the V3 images of `channel_first/model/params_v3`;
they have the same content as the images injected into the recorded build (blank lines and `//`
comment lines dropped, whitespace stripped, SHA-256 of the six normalised files equal;
details in `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3/README.md`).

## 12. Addendum: wrapper revision (2026-11-26)

Added after section 11.  The PowerShell and bash wrappers of this folder were revised: shared
tool lookup (`tools/resolve_tools.ps1`, `resolve_tools.sh`: the option value, then `VIVADO`,
`CF_VIVADO`, `HWAXI_VIVADO`, then `PATH`; an option that does not resolve is an error),
`-notrace` on every Vivado call (so the dry-run command of section 11 now includes it),
completion markers counted only at the start of a log line, Vivado run in `4_fpga/build/`, and
a non-zero exit when a run fails or its marker or a required product is missing.  These changes
were checked with stub tools on scratch copies only: **no Vivado was run**, and the bash scripts
were **not executed**.  Sections 7 and 11 refer to the earlier versions of the wrappers.
