# Channel-first channel estimation engine (`channel_first`, cf2r2)

This is the pruned, self-contained copy of the channel-first RG-BRN channel
estimation RTL used by `3_simulation/rtl_cosim/`. It is **not** the full receiver
project: only the engine sources, its testbenches, its scripts and the 18 Block
Memory Generator cores are included. The full ZCU102 receiver tree lives in
`hardware/openwifi-hw-cf2r2/`.

## Contents

| Path | Purpose |
|---|---|
| `rtl/` | 14 active grouped-core RTL files: `cf_pkg.sv`, `cf_frontend.sv`, `cf_block_shared.sv`, `cf_map_spatial.sv`, `cf_binary_pe.sv`, `cf_backend.sv`, `cf_bram.sv`, `cf_map.sv`, `ce_cf_accelerator.sv`, `ce_cf_stream.sv` and `rtl/arithmetic/` (`ce_bnn_layers.sv`, `ce_bnn_prepost.sv`, `ce_snr_pc.sv`, `ce_core_rtl_defs.vh`). `cf_block.sv` is the unused paired-baseline alternative. |
| `sim/` | `tb_cf_pipeline.sv` (core numeric/pipeline testbench used by `verify.py`), `tb_cf_stream.sv`, `tb_cf_map.sv`, `tb_cf_rx_adapter.sv` |
| `tests/` | Python checks for the grouped-engine binding and entry contract |
| `scripts/` | `run.py` (one checkpoint → export + simulation entry), `verify.py` (simulation body), `verify_stream.py`, `check_integer_model.py` (complete independent integer network), `check_integer_maps.py` (per-block diagnostic), `cf2_shared_config.py` (architecture/source inventory) |
| `ip/` | 18 `blk_mem_gen` 8.4 cores as `.xci` sources only; Vivado regenerates their output products |
| `model/` | frozen reference v6 parameter export snapshot, see `../README.md` |

## Architecture summary

* Two spatial lanes; each lane owns one grouped physical engine
  (`ENGINE_PE[0:1] = '{64,64}`, owners `[0,1,2,3]` / `[4,5,6]`).
* 15 alternating map configurations: even maps use full-channel banks, odd
  (binary packed) maps use 4-word banks by default (`--banks 64`).
* 64 channels, 64-point FFT bins with the 52 active L-LTF tones, 7 residual
  blocks with fixed mixed dilations, circular padding.
* Reliability gate comes from an SNR proxy ROM; the network maps are produced by
  binary convolution/PReLU blocks and combined in the final BN/head stage.

Parameter widths, tensor layouts, dilation lists and the tone/sign map are fixed
by the C++ exporter; a checkpoint with a different architecture is rejected.

## Running it

Use the packaged wrapper (recommended) from the repository root:

```powershell
$env:CF_VIVADO = '<Vivado>'
python 3_simulation\rtl_cosim\run_rtl_sim.py --checkpoint 2_training\checkpoints\paper_model\model.pt --frames 12
```

The wrapper enforces this directory layout (`.../openwifi-hw-cf2r2/channel_first`),
creates a fresh output directory under `rtl_cosim/verification/` and drives
`run.py`, which in turn calls `verify.py`. Calling `run.py` directly is also
possible; Vivado is taken from `--vivado`, else `$env:VIVADO` / `$env:CF_VIVADO`
/ `$env:HWAXI_VIVADO` or `PATH`, and `--out` must be new and below
`rtl_cosim/verification`, `channel_first/validation` or
`channel_first/project`.

## What is checked

1. **C++ fixed-point bit-exactness** — the testbench drives the RTL and the
   compiled C++ DPI model with the same stimulus and requires identical layer
   maps, final H, noise/SNR/gate scalars, coverage and protocol assertions.
2. **Independent Python integer network** — `check_integer_model.py` recomputes
   the whole fixed-point network from the raw signed LTF inputs using Python
   integers (no C++, no torch, no RTL helpers) and compares all 8 maps, final H
   and 3 scalars; `check_integer_maps.py` remains as a per-block diagnostic from
   the observed stem boundary.
3. **PyTorch FP64 accuracy gate** — FP64 inference of the same checkpoint on
   the same frames requires per-frame NMSE `< -30 dB`, SNR difference
   `< 0.04 dB` and gate difference `< 1e-4`. Fixed-point rounding remains, so
   this is a bounded accuracy statement, not bit-equality with floating point.

Full outputs, runtime and limitations are documented in
`3_simulation/rtl_cosim/README.md`. The measurement scope is CE inputs only; no
BER/PER statistic, board measurement or timing signoff is established here.
