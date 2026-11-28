# V3 model parameters (TGn-B checkpoint; paper configuration)

Six `$readmemh` MEM files of the **V3** TGn-B RG-BRN checkpoint: the checkpoint behind the
paper's TGn-B NMSE and PER results **and** behind the PS-free board bitstream that all board
tests of the paper use (build `jtf3`, `4_fpga/rebuild_board_psfree.ps1 -Weights v3`).

```
bnn_weights.mem     2688 words x 64 bit
bnn_rsign.mem        896 words x 16 bit
bnn_rprelu.mem       896 words x 48 bit
bnn_affine.mem       960 words x 36 bit
bnn_fp_layers.mem   2008 words x 16 bit
bnn_snr.mem          128 words x 60 bit
```

Provenance: copied from the portable V3 release tree
`releases/rgbrn_github_20261013/rgbrn/rtl/rgbrn_fixedpoint/ip/openofdm_rx/verilog/bnn_params/`
(six MEMs; the upstream release README records that all six were regenerated from the selected
TGn-B checkpoint with SHA-256
`b329c62f521a059c60065477a66b6192636bebc4d69c220471132438f74876ca`). The word format and ROM
address map are the same as v6 (`ce_core_rtl_defs.vh`), so the RTL does not change between the
checkpoints; only the ROM contents differ.

Binding to the paper build: after dropping blank lines and `//` comment lines and stripping
whitespace, the six files of this directory have the same content as the six images the paper's
`jtf3` board build injected into its project (`cf_config/params`). SHA-256 of that normalised
text, first 12 hex digits, in the order weights / rsign / rprelu / affine / fp_layers / snr:
`746b8e56fb49`, `744008e96b5a`, `0969dcb6ed9f`, `709018c48b97`, `0ad1d08f6be5`, `d0f38fe8d964`
(comparison made while packaging this repository).

## How to build with V3

Out-of-context CE core (no AMD licence), without touching the default v6 files:

```powershell
.\4_fpga\rebuild_core.ps1 -Stage synth `
  -Params .\hardware\openwifi-hw-cf2r2\channel_first\model\params_v3
```

```bash
./4_fpga/rebuild_core.sh -s synth \
  -p hardware/openwifi-hw-cf2r2/channel_first/model/params_v3
```

The wrapper passes `-params` to `channel_first/scripts/build.tcl`, which freezes the selected
MEMs into the build output and records their SHA-256 in `source_manifest.json`.

PS-free ZCU102 board bitstream of the paper (needs the Viterbi IP licence):

```powershell
.\4_fpga\rebuild_board_psfree.ps1 -Weights v3      # reads this directory
```

For the PS-based board flow (`rebuild_board.ps1`), replace the six files in
`../../../ip/openofdm_rx/verilog/bnn_params/` with this set before running it (the board
source-binding check verifies exactly six MEMs).

Hardware cost is checkpoint-invariant only up to synthesis constant propagation: no
LUT/FF/DSP/BRAM equality is guaranteed between v6 and V3 builds. The routed numbers of the V3
PS-free build are in `../../../../../docs/BOARD_TEST.md` and `../../../../../4_fpga/README.md`.
