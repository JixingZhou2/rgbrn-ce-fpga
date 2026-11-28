# Board bitstreams (not distributed)

The four PS-free bitstreams of the board experiments are 26.5 MB each. They are **not distributed** because they
contain AMD IP (`NOTICE.md` section 4): build your own with `build-board-psfree` and place it in this directory
(`5_board/bitstreams/`; `*.bit` is git-ignored). The harness also finds bitstreams through
`$env:RGBRN_BITSTREAM_DIR` or `release/`. This file records name, size and SHA-256 of the files that produced the
recorded results; `release/assets.json` carries the same values for the three catalogued archives (the timing-closed
mixture bitstream has no archive; its hash is also quoted in the entry `bitstream_mixed_af_200`). A rebuild is
functionally equivalent but not byte-identical.

| File (asset name) | Size (B) | SHA-256 | Used by |
|---|---:|---|---|
| `zcu102_jtag_full.bit` | 26,510,915 | `b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1` | Earlier PS-free TGn-B experiments: CSI read-back (6 cases), reference cases, PER campaign, paired export, power measurement; TGn-B side of the A-F campaign |
| `zcu102_jtag_mixed.bit` (built as `zcu102_jtag_full.bit` in the mixed-weight build directory) | 26,510,915 | `7bd2762d0aa2fc540fb31db0fd65acdbbfae4084a8d859043eaf5d41ab845e44` | first mixture build (2026-11-24): `6_experiments/mixed_weights`, first run of the A-F campaign (`board_af2`) |
| `zcu102_jtag_mixed_tc.bit` (built as `zcu102_jtag_full.bit` in the output directory of the timing-closed implementation; no release archive) | 26,510,915 | `8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93` | timing-closed mixture build (2026-11-26): `6_experiments/board_tc` (A-F main stage, sanity batches, CSI read-back) |
| `zcu102_jtag_smoke.bit` | 26,510,915 | `0e9b53739b0c6224fb5c3d7b3d94c6600e8853e2ab7bfd8cbef0f0e9a507109e` | `smoke_check.py` (JTAG-to-AXI / BRAM / MMCM bring-up, 12 checks) |
| `zcu102_jtag_full.ltx` (identical for the four builds) | 1,053 | `94e904718aaf44b4b1b26af2e4844bb0f5d2d3acc40e6a9d3a8a89b8619837df` | probe file for `program_hw_devices`; optional, the harness continues without it |

Hashes were computed with `Get-FileHash -Algorithm SHA256` on the files of the build directories
(`results/jtag_full_200`, `results/jtag_mixed_200`, `results/jtag_mixed_200_r2`, `results/jtag_smoke_200` of the research
workspace); the `.ltx` files of the four builds have the same hash. The mixed-weight bitstreams carry the same file name
`zcu102_jtag_full.bit` in their build directories; the names above avoid the clash.

## What the files are

* **Device and tool**: Xilinx Zynq UltraScale+ `xczu9eg-ffvb1156-2-e` (ZCU102), Vivado 2025.2; bitstream
  header `system_wrapper;UserID=0XFFFFFFFF;Version=2025.2`.
* **`zcu102_jtag_full.bit`**: `-variant full -weights v3 -ce-mhz 200` build of
  `board_zcu102/build/build_zcu102_jtag.tcl` (PS-free design, V3 TGn-B weights). Routed with
  WNS +0.096 ns / WHS +0.010 ns, 0 failing endpoints, 100 MHz receiver / 200 MHz CE clocks; CLB LUT 217,928,
  CLB FF 218,881, DSP48E2 1,731, RAMB18 1,087, RAMB36 146 (see `docs/BOARD_TEST.md` section 4 and
  `7_paper_results/data`). Timing numbers re-read from the routed `timing_summary_impl.rpt` of the build.
* **`zcu102_jtag_mixed.bit`**: same RTL and block design, the six `bnn_*.mem` images replaced by the mixed
  A-F export (first mixture build). Its board tests pass; **setup timing is not met**: WNS -0.172 ns, TNS -165.418 ns,
  2,541 failing endpoints (CE clock), WHS +0.010 ns (`timing_summary_impl.rpt` of the build). It produced the A-F board
  outcomes first; it is not a timing-clean product.
* **`zcu102_jtag_mixed_tc.bit`**: the synthesised mixture design of the first build (its `opt_design` checkpoint), placed
  and routed again on 2026-11-26 (`6_experiments/timing_closure`). **All user timing constraints are met** at 100 MHz
  receiver / 200 MHz CE clocks: WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns (excerpt of the routed timing summary in
  `6_experiments/timing_closure/recorded/`). On the board it reproduced the A-F main-stage outcomes and the CSI read-back
  of the first build (`6_experiments/board_tc`).
* **`zcu102_jtag_smoke.bit`**: clock/reset/JTAG-to-AXI/BRAM infrastructure without the receiver; routed
  WNS +3.029 ns, WHS +0.010 ns.

## Licence of the bitstreams

The receiver tree compiled into the full and the two mixed bitstreams is derived from openwifi-hw (AGPL-3.0) and
OpenOFDM (Apache-2.0) with the authors' channel-first CE core added (see `NOTICE.md` and `LICENSES/`).
A bitstream built from that tree is an object form of an AGPL-3.0 work: whoever conveys one must offer the
corresponding source (this repository at the tagged release) and the build recipe (`4_fpga/`). The files
embed no AMD generated libraries beyond what Vivado 2025.2 inserts under the user's licence; they contain
no workstation path, user name, host name or cable serial (each file was scanned for these literals with
`tools/scrub_paths.py --check`: 0 hits). The licence
assignment of the repository is in `NOTICE.md`.

## Verify / rebuild

```powershell
Get-FileHash 5_board\bitstreams\zcu102_jtag_full.bit -Algorithm SHA256     # compare with the table
python -B tools\fetch_assets.py --verify                                    # all release assets
.\run.ps1 build-board-psfree -Weights v3                                           # rebuild (Vivado 2025.2; recorded build about 3 h)
```

A rebuild produces a different, not bit-identical netlist and bitstream; the numbers of this repository
belong to the SHA-256 values above. After a rebuild, check the injected weights with
`python -B 5_board\golden\provenance_check.py --check-params-dir <project>\cf_config\params` (must print
`V3_NUMERIC` for the V3 build) and repeat the measurements you rely on.
