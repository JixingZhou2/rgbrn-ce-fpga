# FPGA builds and timing verification

The board experiments use the PS8 and DDR-to-PL DMA design on the ZCU102. The receiver runs at 100 MHz and the channel-estimation core at 200 MHz. The V3 weights serve the TGn-B experiment and the mixed weights serve the TGn A–F experiment. The recorded timing, resources and hashes are in [PS build evidence](evidence/ps_routed.json). The [board replay instructions](../5_board/ps/) use the generated artifacts. The PS-free JTAG-to-AXI implementation is available as an optional lab tool.

## Prerequisites

- AMD Vivado 2025.2, part `xczu9eg-ffvb1156-2-e` and ZCU102 board files `xilinx.com:zcu102:part0:3.4` for the full receiver. The PSAXI diagnostic only needs the part and IP catalog.
- Python 3.11 or newer. Set `RGBRN_PYTHON` to an interpreter if Python is unavailable on `PATH`. The wrappers also support `CF_PYTHON` and `HWAXI_PYTHON`.
- A Viterbi IP license for full receiver synthesis and implementation. The recorded PS builds used AMD's hardware evaluation IP. The OOC channel-estimation core and PSAXI diagnostic do not use the Viterbi decoder.
- Allow several hours and 20–30 GB of working space for a full receiver build. Use a short path on Windows to keep generated Vivado paths manageable.

The wrappers accept the Vivado launcher, its `bin` directory, or its installation directory. Without an explicit option they use `VIVADO`, `CF_VIVADO`, `HWAXI_VIVADO`, or the launcher on `PATH`.

## 1. PS-based ZCU102 build

From the repository root, run either the PowerShell or Bash commands below.

```powershell
.\4_fpga\rebuild_board.ps1 -Weights v3 -Vivado 'C:\Xilinx\Vivado\2025.2'
.\4_fpga\rebuild_board.ps1 -Weights mixed -Vivado 'C:\Xilinx\Vivado\2025.2'
```

```bash
bash 4_fpga/rebuild_board.sh -w v3 -v /path/to/Vivado/2025.2
bash 4_fpga/rebuild_board.sh -w mixed -v /path/to/Vivado/2025.2
```

| PowerShell | Bash | Effect |
|---|---|---|
| `-Weights v3\|mixed` | `-w v3\|mixed` | Selects all six MEM images. Default is V3. |
| `-Stage prepare\|synth\|route` | `-s prepare\|synth\|route` | Generates the RTL project and PS initialization, runs synthesis, or completes place and route. Default is route. |
| `-Out <dir>` | `-o <dir>` | Uses a fresh work directory. The default is `work/ps_board_<weights>_<timestamp>`. |
| `-ReusePrepared` | `--reuse-prepared` | Continues a successful preparation in the explicit output directory. Supply the same weights. |
| `-DryRun` | `-n` | Shows the selected stage and output paths. |

The flow builds the receiver directly from RTL and device-specific IP configurations. It does not load a prebuilt CE netlist. Vivado creates the block design, project-local copies of the model images, and generated PS initialization. The synthesis logs must confirm that the receiver read those six files. V3 uses `Explore` optimization, `Auto_1` placement, `AggressiveExplore` physical optimization, and `NoTimingRelaxation` routing. The mixed build uses the optimized checkpoint, `AltSpreadLogic_high` placement, `AggressiveExplore` physical optimization, and `AlternateCLBRouting` routing. Project runs are serial. The mixed non-project flow requests four threads.

`build_result.json` records the completed stage and the file hashes. A `PASS` result from the route stage requires all routable nets to be routed, no DRC errors, nonnegative setup/hold/pulse-width slack, and met bus-skew constraints. It also verifies PS8, clock periods and the absence of black boxes. The validated local files are `artifacts/system_wrapper.bit` and `artifacts/psu_init.tcl`. Use the hashes from that build's JSON for replay. The recorded experiment hashes identify the images used in the paper. The repository distributes the recipes and verification data. Vivado generates the project, DCP, bitstream and PS initialization in the work directory.

## 2. One-command CE core rebuild (validated)

```powershell
# full OOC implementation: synth + opt/place/phys_opt/route
.\rebuild_core.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat'

# faster synthesis-only check (≈ 25–65 min on one synthesis thread)
.\rebuild_core_synth.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat'
```

```bash
./rebuild_core.sh -v /path/to/vivado               # route
./rebuild_core_synth.sh -v /path/to/vivado         # synthesis only
```

Under the hood (the original command and arguments, usable directly with
`CF_PYTHON` set).  Run it from `4_fpga/build/` (create it if needed): Vivado
writes `vivado.log`, `vivado.jou` and other files into its working directory, and
`verify` rejects them in tracked folders.

```
vivado -mode batch -notrace \
  -source ../../hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface stream -period 5 -profile 64 -stage synth|route \
  -out <fresh-directory>
```

Options (both PowerShell wrappers and the `.sh` equivalent):

| option (ps1 / sh) | default | meaning |
|---|---|---|
| `-Stage` / `-s` | `route` | `prepare`, `synth` or `route` (`rebuild_core_synth.ps1`: `synth` by default, or `prepare`) |
| `-Out` / `-o` | `4_fpga/build/core_<stage>_<timestamp>` | fresh output directory; must not exist |
| `-Params` / `-p` | shipped v6 MEMs | directory with the six `bnn_*.mem` files; use `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` for the TGn-B V3 checkpoint |
| `-Period` / `-P` | `5.0` | core clock period in ns (200 MHz) |
| `-Profile` / `-q` | `64` | bank profile (B64/M4 default), one count or 15 comma-separated counts |
| `-Vivado` / `-v` | `$VIVADO`, `$CF_VIVADO`, `$HWAXI_VIVADO`, `PATH` | `vivado.bat` / `vivado`, the install directory or its `bin` folder; a value that does not resolve is an error |

The build is **out of context** with these frozen constraints
(`build_config.json`): 5 ns clock on `BUFGCE_X0Y48`, 10 % input/output delay
fraction, 2 % setup-only clock uncertainty, no false/multicycle paths, B64/M4
map profile (1080 RAM18-equivalents), two engines of 64 PEs, spatial lanes = 2.

Expected outputs (in the chosen `-Out` directory):

| file | content |
|---|---|
| `build_result.json` | status, stage, setup/hold slack, `RAMB18E2`, `RAMB36E2`, `DSP48E2`, `LUT_primitives`, `FF_primitives`, map RAM18 equivalents |
| `build_config.json` | exact architecture/clock/profile/parameters binding |
| `source_manifest.json` | SHA-256 of every captured source (14 RTL files, 18 XCIs, 6 MEMs, 3 workflow scripts) |
| `synthesized.dcp` / `routed.dcp` | checkpoint of the requested stage |
| `reports/utilization_synth*.rpt`, `utilization_route*.rpt` | flat and hierarchical utilization |
| `reports/timing_synth.rpt`, `timing_route.rpt`, `setup_paths.rpt`, `hold_paths.rpt` | timing summary and worst paths |
| `reports/map_bram_*` (in the build root: `map_bram_primitives_<stage>.tsv`, `map_bram_inventory_<stage>.json`) | actual BRAM primitive inventory per map/spatial lane |

Completion markers: `CF-BUILD-PREPARED` (prepare) and `CF-BUILD-COMPLETED`
(synth/route, printed with setup/hold slack and primitive counts).

The OOC wrappers default to v6. For the paper's TGn-B parameters pass `-Params hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` or the equivalent `-p` option. The mixed parameters are in `model/params_mixed_af`. The content of each set is verified by model word SHA-256 in the PS build evidence.

## 3. Standalone PSAXI diagnostic

The diagnostic instantiates the Zynq PS and a 32-bit AXI BRAM window at `0xA0010000`, timed from `pl_clk0`. The PS board flow above generates the initialization script used by the bring-up harness. Build the diagnostic separately in a scratch working directory.

```powershell
$repo = (Get-Location).Path
New-Item -ItemType Directory -Force "$repo/work" | Out-Null
Push-Location "$repo/work"
vivado -mode batch -notrace -source "$repo/4_fpga/rebuild_psaxi.tcl" -tclargs "$repo/work/psaxi"
Pop-Location
Get-FileHash "$repo/work/psaxi/system_wrapper.bit" -Algorithm SHA256
```

The Bash command uses the same Tcl entry point and accepts the output directory as its sole Tcl argument. Check `PSAXI-BOARD-IMPLEMENTED` in the log and use the local SHA-256 with the board harness.

## 4. Optional PS-free hardware

The JTAG-to-AXI builds are retained for independent lab testing. The full version connects the receiver and DMA to IQ and capture BRAM. The smoke version checks the JTAG/clock/reset infrastructure.

```powershell
.\4_fpga\rebuild_board_psfree.ps1 -Stage route -Weights v3 -Vivado 'C:\Xilinx\Vivado\2025.2'
.\4_fpga\rebuild_board_psfree_mixed.ps1 -Stage route -Vivado 'C:\Xilinx\Vivado\2025.2'
```

The companion `.sh` wrappers accept the same builds. Refer to [validation](VALIDATION.md) for the recorded scope of each flow and to [licensing and source notices](../NOTICE.md) before distributing hardware outputs.
