# channel_first — standalone CF2 channel-estimation core (Vivado 2025.2)

This directory is the self-contained channel-first ("CF2") channel-estimation
core of the RG-BRN channel-first estimator.  It is a grouped, spatial-2
implementation of
the fixed-point BNN channel estimator: two engines of 64 PEs, 15 channel maps,
and a native block-RAM map built from the 18 `cf_bram*` IP cores that are shipped
here as XCI files.

The core is built **out of context (OOC)** on device `xczu9eg-ffvb1156-2-e`; it
does not need the ZCU102 board part, board files or any vendor licence
(`blk_mem_gen` is a free IP).  A board-level integration flow is available in
`../ip/openofdm_rx/board_zcu102` and is driven from `../../4_fpga`.

```
channel_first/
  rtl/                 15 RTL files (11 top-level + arithmetic/ 4)
    arithmetic/        ce_bnn_layers.sv, ce_bnn_prepost.sv, ce_snr_pc.sv,
                       ce_core_rtl_defs.vh (parameter ROM map / word formats)
  ip/                  18 × cf_bram*/*.xci  (block-memory-generator IP, 443 KB)
  scripts/             the Tcl/Python build workflow (13 files)
  model/params_v6/     six BNN parameter MEMs of the earlier (r1) build; default of the in-tree flows
  model/params_v3/     six BNN parameter MEMs of the TGn-B V3 checkpoint (paper configuration)
  model/params_mixed_af/ six BNN parameter MEMs of the TGn A-F mixture weights (Sec. VI-G)
  NOTICE               licence classification of this directory
  README.md            this file
```

## Requirements

* AMD Vivado 2025.2 (the flow was developed and validated with Vivado 2025.2;
  no other version is claimed).
* Python 3.11 or newer.  The build scripts invoke Python for the
  SHA-256-frozen source capture and for the MEM/architecture checks and read it
  from `CF_PYTHON`.  The wrappers find it (`RGBRN_PYTHON`, `CF_PYTHON`,
  `HWAXI_PYTHON` or `PATH`) and set `CF_PYTHON`; a direct `vivado` call needs it
  set:
  * PowerShell: `$env:CF_PYTHON = 'C:\Python312\python.exe'`
  * bash: `export CF_PYTHON=/path/to/python3.11+`
* No AMD licence is required for this OOC core build (only the free
  block-memory-generator IP is instantiated).

## One-command rebuild

From `4_fpga/`:

```powershell
$env:CF_PYTHON = 'C:\Python312\python.exe'
.\rebuild_core.ps1 -Vivado 'C:\Xilinx\Vivado\2025.2\bin\vivado.bat'
```

or on a bash host:

```bash
export CF_PYTHON=/path/to/python3.11+
./rebuild_core.sh -v /path/to/vivado
```

`rebuild_core.ps1` runs `scripts/build.tcl` with the frozen paper configuration
`-interface stream -period 5 -profile 64 -stage route`.  Use
`rebuild_core_synth.ps1` (or `-Stage synth`) for a faster synthesis-only check.

Direct invocation (what the wrappers do), with `CF_PYTHON` set and from
`4_fpga/build/` (create it if needed): Vivado writes `vivado.log` and
`vivado.jou` into its working directory, and `verify` rejects them in tracked
folders.

```
vivado -mode batch -notrace -source ../../hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface stream -period 5 -profile 64 -stage prepare|synth|route \
  -out <fresh-directory> [-params <six-MEM-directory>]
```

Stages and completion markers:

| stage | what it does | marker | output |
|---|---|---|---|
| `prepare` | capture + SHA-256-freeze RTL/XCI/MEMs, create OOC project, read IPs | `CF-BUILD-PREPARED` | `source/`, `source_manifest.json`, `build_config.json` |
| `synth` | `synth_design -mode out_of_context`, primitive/BRAM inventory | `CF-BUILD-COMPLETED` | `synthesized.dcp`, `build_result.json`, `reports/` |
| `route` | prepares, synthesizes, `opt/place/phys_opt/route_design` | `CF-BUILD-COMPLETED` | `routed.dcp`, `build_result.json`, `reports/` |

The Tcl scripts refuse to overwrite an existing output directory, and the
`prepare`/`synth`/`route` results are self-describing JSON:

* `build_result.json` — setup/hold slack, `RAMB18E2`, `RAMB36E2`, `DSP48E2`,
  LUT/FF primitive counts, `map_RAM18_equivalents`.
* `reports/utilization_*.rpt`, `reports/timing_*.rpt`,
  `reports/route_status.rpt`, `reports/drc.rpt` (flat + hierarchical,
  synthesis and routed where applicable).

Repository build outputs default to `4_fpga/build/…`; the original scripts also
accept any fresh directory inside this `channel_first` tree.  Of those, `verify`
skips only `project/`, `jt_*`, `board_impl_*`, `board_export_*` and
`board_route_*` and reports files in others, so build inside the tree under
`project/<name>`.

## Model parameters (V3 = paper configuration; v6 = default of the in-tree flows)

The **paper configuration is the V3 TGn-B checkpoint** in `model/params_v3/`: it is the
checkpoint of the paper's TGn-B NMSE/PER results and of the PS-free board bitstream used for all
board tests. The TGn A-F mixture weights (Sec. VI-G) are in `model/params_mixed_af/`.

The default parameter directory of the standalone-core and PS-based flows is still
`../ip/openofdm_rx/verilog/bnn_params`, which contains the six earlier **v6** MEM files
(`bnn_weights.mem`, `bnn_rsign.mem`, `bnn_rprelu.mem`, `bnn_affine.mem`, `bnn_fp_layers.mem`,
`bnn_snr.mem`).  Byte-identical copies are kept in `model/params_v6/`. The PS-free build
(`4_fpga/rebuild_board_psfree.ps1`) reads `model/params_v3/` by default (`-Weights v3`).

Select V3 for a standalone-core build per build without editing the tree
(same working directory):

```
vivado -mode batch -source ../../hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface stream -period 5 -profile 64 -stage synth \
  -out <fresh-directory> \
  -params <repo>/hardware/openwifi-hw-cf2r2/channel_first/model/params_v3
```

or with the wrapper: `.\rebuild_core.ps1 -Params ..\hardware\openwifi-hw-cf2r2\channel_first\model\params_v3`.

Notes:

* The parameter files are `$readmemh`-initialized ROMs and are captured into the
  build output; a build is bound to the exact six MEMs it recorded
  (`source_manifest.json`, and per-MEM SHA-256 in `core_binding.json` of the
  board flow).
* Hardware cost is checkpoint-invariant only up to synthesis constant
  propagation: the two checkpoints have the same word formats and ROM sizes, so
  LUT/FF/DSP/BRAM counts are expected to be identical or nearly identical, but
  no cycle-accurate or post-synthesis equivalence is claimed for the other
  checkpoint.

## Scripts

| file | role |
|---|---|
| `build.tcl` | standalone OOC build (`prepare`/`synth`/`route`), SHA-frozen source capture, BRAM inventory, JSON result |
| `capture_build_sources.py` | copies the 14 active RTL files + 18 XCIs + 6 MEMs into the build output and binds their SHA-256 |
| `cf2_shared_config.py` | architecture identity (2 lanes, engines 64/64, owners 4/3) and exact active-RTL closure |
| `cf2_architecture.py` | JSON architecture/source-closure checks used by the board flow |
| `cf2_board_sources.py` | board-flow source selection: Tcl variables for the 13 core compilation units, receiver binding, parameter MEM checks |
| `cf2_parameter_layout.py` | six-MEM layout + strict `$readmemh` parser used by `cf2_board_sources.py` |
| `receiver_architecture_binding.py` | binds the receiver adapter to the literal B64/M4 core default |
| `export_synth_for_board.tcl` | strips the OOC clock/physical model and exports the frozen `cf_profile_top` netlist for board integration |
| `implement_board.tcl` | links the exported core into the ZCU102 board project and implements it |
| `board_clock_profile.py`, `board_bank_binding.py`, `audit_implementation.py` | clock-profile capture/validation, bank-binding policy and utilization-report parsing used by the board flow |
| `create_ip.tcl` | optional: (re)generates the 18 `cf_bram*` XCIs from the free `blk_mem_gen 8.4` IP |

`create_ip.tcl` is not needed for a rebuild — `build.tcl` reads the XCIs shipped
in `ip/`.  Run it only if you intentionally want to regenerate them (again from
`4_fpga/build/`):

```
vivado -mode batch -source ../../hardware/openwifi-hw-cf2r2/channel_first/scripts/create_ip.tcl
```

(It creates `channel_first/project/ip_generation` and rewrites `channel_first/ip`;
review the result before committing.  The script's path guard requires the tree
to keep the names `openwifi-hw-cf2r2/channel_first`.)

## Portability notes (differences from the original workspace copy)

The RTL, IP and build logic are unchanged.  Only the packaging scaffolding was
adapted so the tree is machine-independent:

1. All hard-coded host paths were removed.  The original scripts defaulted to
   `<python>`; this release requires the
   `CF_PYTHON` environment variable instead (all four Tcl entry points).
2. `build.tcl` additionally accepts build outputs under the repository's
   `4_fpga/` directory (the original guard only allowed the `channel_first`
   tree and `<workspace>/verification`), so `rebuild_core.ps1` can keep
   multi-GB run outputs outside the hardware source tree.  The guard that the
   tree must be named `openwifi-hw-cf2r2/channel_first` is unchanged.
3. `build.tcl` calls `generate_target synthesis` on the shipped `cf_bram*` XCIs
   before `synth_design` (for `-stage synth`/`route`).  The original workspace
   had pre-generated vendor output products next to each XCI; this repository
   ships only the `.xci` customizations, so the synthesis HDL must be generated
   during the build.  The generated files land in the build output, never in
   `channel_first/ip/`.
4. `cf2_board_sources.py` imports the parameter-layout helper from
   `scripts/cf2_parameter_layout.py` instead of the original workspace's
   `scripts/rtl_checkpoint_export.py`; only `PARAMETER_LAYOUT` and `_read_mem`
   were extracted (verbatim) to avoid importing the training/export stack and
   PyTorch.
5. Generated directories from the original workspace (`.Xil/`, `project/`,
   `b1/ g1/ g2/ p1/ validation/`, `*.dcp`, `*.runs/`, `__pycache__/`, Vivado
   logs) are intentionally not part of this repository.
6. Checkout paths with spaces: single paths are handed to list-taking Vivado
   commands (`read_ip`, `read_verilog`, `read_xdc`, `get_files`, `add_files`,
   `import_ip`) inside `[list ...]` (`build.tcl`, `route_from_synth.tcl`,
   `create_ip.tcl` and the board Tcl scripts).  `build.tcl` also splits
   `-profile` at `:`, because Git Bash passes the 15 comma-separated counts
   through `cmd.exe`, which splits at commas.
7. `cf2_board_sources.py --parameters` names the MEM images that a board build
   injects, so that the PS-free builds record the digests of their `-weights`
   set; `--check-binding` without it accepts the recorded directory if it is one
   of the parameter sets of this tree.

## Verification performed when this package was assembled

See `../../4_fpga/VALIDATION.md` for the recorded commands, logs and results.
In short (Vivado 2025.2, xczu9eg-ffvb1156-2-e, 5 ns OOC clock, B64/M4 default
profile, v6 parameters): `-stage prepare` completed with `CF-BUILD-PREPARED`;
`-stage synth` completed with `CF-BUILD-COMPLETED` and the resource/timing
numbers listed there.  A routed OOC build and the full ZCU102 board
implementation were not completed in this environment (time / vendor IP
licence), so no routed DCP or bitstream is shipped.

## Licences

The RTL, Tcl/Python scripts and MEM images in this directory are the authors' original work. The
code is offered under Apache-2.0; the MEM images under `model/` (trained weights) are under CC-BY-4.0
(see `NOTICE` here and `NOTICE.md` at the repository root). The RTL, with one MEM set, is instantiated
inside the openwifi-derived receiver (`../ip/openofdm_rx`, AGPL-3.0 with OpenOFDM-derived
Apache-2.0 files, see `../ip/openofdm_rx/NOTICE`); a bitstream built from the combined tree is
conveyed under AGPL-3.0. See the repository-level `LICENSES/` directory and `../README.md`.
