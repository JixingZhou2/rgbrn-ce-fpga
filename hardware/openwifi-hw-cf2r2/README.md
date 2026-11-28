# openwifi-hw-cf2r2 — channel-first receiver project tree

Portable, machine-independent copy of the channel-first (`cf2r2`) FPGA project
used for the RG-BRN channel-estimation study of the accompanying TCAS-I
manuscript.  It contains everything needed to rebuild the
standalone channel-estimation (CE) core out of context with AMD Vivado 2025.2,
and the Tcl/Python scaffolding to re-run the ZCU102 receiver integration flow.

No bitstream, DCP, XSA, WDB, HDL netlist or Vivado run directory is shipped.
Everything is rebuilt locally from the sources, XCI customizations and the two
model parameter sets below.

```
openwifi-hw-cf2r2/
  channel_first/            standalone CF2 CE core (OOC build flow)
    rtl/                    15 RTL files
    ip/                     18 cf_bram*/*.xci  (free blk_mem_gen IP)
    scripts/                build.tcl + capture/board helpers (13 files)
    model/params_v3/        six MEMs of the TGn-B V3 checkpoint (PAPER configuration)
    model/params_mixed_af/  six MEMs of the TGn A-F mixture weights (Sec. VI-G)
    model/params_v6/        six MEMs of the earlier r1 build (default of the in-tree flows)
    NOTICE                  licence classification (authors' original files)
    README.md
  ip/openofdm_rx/           openofdm receiver RTL + sub-IP customizations
    verilog/                57 receiver RTL/header files
    verilog/bnn_params/     default v6 MEMs (same bytes as model/params_v6)
    ip_repo/                10 XCI + 3 COE + div_gen.v (regenerable, ~270 KB)
    board_zcu102/           ZCU102 block-design Tcl (PS-free JTAG-to-AXI and PS-based), bridge,
                            jtag_axi/ (reset + status RTL), sim/ (testbenches), XDC
    NOTICE                  per-file licence classification of the receiver tree
  NOTICE                    overview of the licences in this tree
  README.md                 this file
```

## Tool and device requirements

| item | value |
|---|---|
| Tool | AMD Vivado 2025.2 (win64). No other version is claimed. |
| Device | `xczu9eg-ffvb1156-2-e` (Zynq UltraScale+ XCZU9EG, speed grade -2) |
| Board (optional, board flow only) | `xilinx.com:zcu102:part0:3.4` (ZCU102 board files) |
| Python | 3.11+ exported as `CF_PYTHON` (used for SHA-256 capture and source/MEM checks) |
| Licences | `blk_mem_gen` is free. The **standalone CE core needs no AMD licence**. The full ZCU102 board project needs the AMD Viterbi IP licence (openofdm_rx `viterbi_v7_0`) and the ZCU102 board files; other sub-IPs (`xfft`, `div_gen`, `complex_multiplier`, LUT ROMs) are free. |
| Clocking of the paper design | CE core 200 MHz, receiver/AXI 100 MHz (225/250 MHz options exist in the board Tcl) |

The original build scripts require the tree to be named exactly
`openwifi-hw-cf2r2/channel_first` (hard-coded name checks); keep the directory
names when relocating the repository.

## Model parameters

Three parameter sets are shipped as six `$readmemh` MEM files each:

* **V3** (**paper configuration**: TGn-B NMSE/PER results and the PS-free board bitstream used by
  all board tests): `channel_first/model/params_v3/`.
* **TGn A-F mixture weights (Sec. VI-G)**, trained on the mixed TGn A-F data:
  `channel_first/model/params_mixed_af/`.
* **v6** (earlier r1 build; default of the in-tree standalone-core and PS-based flows):
  `channel_first/model/params_v6/` and the byte-identical default directory
  `ip/openofdm_rx/verilog/bnn_params/`.

Select V3 for a standalone-core build with `-params <...>/channel_first/model/params_v3`
(`rebuild_core.ps1 -Params ...`); the PS-free board build reads V3 by default
(`rebuild_board_psfree.ps1 -Weights v3`); see `channel_first/README.md`.  Hardware cost
is checkpoint-invariant only up to synthesis constant propagation, so the two
sets may give slightly different post-synthesis LUT/FF numbers; there is no
claimed routed equivalence for a different checkpoint.

## How to build

All commands are collected in `../../4_fpga/README.md`:

* `4_fpga/rebuild_core.ps1` / `.sh` — one command for the routed standalone CE
  core (OOC).  `rebuild_core_synth.ps1` is the faster synthesis-only check.
* `4_fpga/rebuild_board.ps1` / `.sh` — optional complete PS-based ZCU102 flow
  (core synthesis → export → board block design → link + implement); needs the
  vendor IP licence and ZCU102 board files.
* `4_fpga/rebuild_board_psfree.ps1` / `.sh` — the **PS-free JTAG-to-AXI board
  build of the paper** (`ip/openofdm_rx/board_zcu102/build/build_zcu102_jtag.tcl`,
  V3 weights, CE 200 MHz); `rebuild_board_psfree_mixed.ps1` builds the same design
  with the mixed A-F weights. Same licence and board-file requirements.
* `4_fpga/extract_impl_numbers.py` — Vivado utilization / timing / power reports
  to CSV (no host or path lines).

Nothing here is pre-built: the user must run Vivado locally.  The PS-based flow's
output is not signed off.  Board programming and measurement use the PS-free
JTAG-to-AXI platform documented in
[`../../docs/BOARD_TEST.md`](../../docs/BOARD_TEST.md); the bitstreams of the paper
are not distributed (`../../NOTICE.md` section 4; recorded hashes in
[`../../5_board/bitstreams/ASSETS.md`](../../5_board/bitstreams/ASSETS.md) and `release/assets.json`).

## What was verified when this package was assembled

Recorded with commands and logs in `../../4_fpga/VALIDATION.md`:

* `channel_first/scripts/build.tcl -stage prepare` — **PASS**
  (`CF-BUILD-PREPARED`, SHA-256-frozen snapshot of 41 inputs).
* `channel_first/scripts/build.tcl -stage synth` — **PASS**
  (`CF-BUILD-COMPLETED`; see VALIDATION.md for the resource and timing numbers).
* `channel_first/scripts/export_synth_for_board.tcl` — **PASS**
  (`CF-BOARD-EXPORT-PASS`, frozen `cf_profile_top` netlist with the OOC
  clock/physical model removed; see VALIDATION.md).
* `ip/openofdm_rx/board_zcu102/build/build_zcu102.tcl -stage prepare
  -ce-mode dcp -ce-mhz 200` — **PASS** (`CF-BOARD-PREPARED`; the handled
  `atan_lut` COE→MIF retry makes Vivado return exit code 1 even though the
  flow completes — see VALIDATION.md).
* Routed OOC build and the full board route were **not** completed here (run
  time); no routed DCP or bitstream is included.  The host had an AMD
  `Hardware_Evaluation` licence for the Viterbi IP, which is not a production
  licence.

## Licence and provenance

* The receiver (`ip/openofdm_rx/`, derived from OpenOFDM and the openwifi-hw
  receiver) keeps its Apache-2.0 licence text in
  `ip/openofdm_rx/LICENSE.txt`; other receiver files carry upstream notices
  (e.g. the ISC-style notice in `verilog/dpram.v`).  Keep file-level notices
  when redistributing.
* The openwifi-derived receiver files are distributed under the openwifi-hw
  AGPL-3.0 licence, and a bitstream built from this tree (receiver + CE core) is
  an AGPL-3.0 work when conveyed: whoever conveys it must offer the
  corresponding source.
* The authors' original code (the channel-first CE core `channel_first/`, the
  CE core and adapter RTL `ip/openofdm_rx/verilog/ce_*`, `chan_est.v`,
  `cosim_defs.v`, the board harness RTL `board_zcu102/*.v`, `jtag_axi/`, `sim/`)
  is offered under Apache-2.0; the trained weight images (`channel_first/model/`,
  `ip/openofdm_rx/verilog/bnn_params/`) are under CC-BY-4.0.  The per-file
  classification is in `ip/openofdm_rx/NOTICE` (receiver tree) and
  `channel_first/NOTICE`; the repository-level `NOTICE.md` summarises all licences.
* The upstream licence texts are in the repository-level `../../LICENSES/`
  directory (`openwifi-AGPL-3.0.txt`, `openofdm-Apache-2.0.txt`).
* AMD IP customization inputs (`.xci`, `.coe`) are included so that users can
  regenerate the products with their own licensed Vivado installation.
  AMD-generated implementation/simulation libraries, netlists and Vivado
  checkpoints are not part of this repository.  The paper bitstreams built from
  this tree are not distributed; whoever conveys a bitstream built from it must offer
  the corresponding source (AGPL-3.0).
* These inherited licences do not by themselves license the authors' original
  model/training/export contributions; the repository `LICENSE` and `NOTICE.md`
  state their terms.

## Comments kept as recorded

A header comment of `ip/openofdm_rx/verilog/ce_core_dpi.sv` names an interface note of the research workspace that is not shipped (the
interface is the module's port list), and the comment at the `enb` port of one instance in `ip/openofdm_rx/verilog/dot11.v` is a working note
on a simulator fix.  Both stay as they are: apart from the added licence line and modification notice, the two files have the bytes
whose SHA-256 the campaign records of `5_board/golden/` hold.

## Repository size

The complete `openwifi-hw-cf2r2` tree is small (downloads/builds produce the
multi-GB artifacts locally, not here).  Generated `.dcp`/`.bit`/`.xsa`/runs and
Vivado project directories are excluded by the repository `.gitignore`.
