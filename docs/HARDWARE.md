# Channel-first CE microarchitecture and FPGA build flow

This document describes the channel-first ("CF2") channel-estimation engine that
the manuscript's FPGA claims are about: its feature-map dataflow over Block
Memory Generator (BMG) banks, the per-map `BANKS` configuration, the
`cf_map` transaction contract, the two-phase block-interleaved schedule, the
stream interface, the 100 MHz RX / 200 MHz CE integration and the build entry
points.

**Provenance.** The engine described here is the RTL shipped in
[`hardware/openwifi-hw-cf2r2/channel_first/`](../hardware/openwifi-hw-cf2r2/channel_first/README.md)
(`ce_cf_accelerator.sv`: two engines, two spatial stripes per map, `ENGINE_PE = {64,64}`), with the
cycle counts of Sec. IV of the manuscript, which are recorded in
`6_experiments/dse/results/` and `7_paper_results/data/`. The design-space sweep varies the
PE count and bank profile of this engine.
Build command syntax is that of [`4_fpga/README.md`](../4_fpga/README.md), the entry point shipped in
this repository.

The cycle counts and resource figures below are RTL-simulation and implementation
results; the board evidence (bit-exact read-back, PER, measured power) is in
[`BOARD_TEST.md`](BOARD_TEST.md), [`POWER_MEASUREMENT.md`](POWER_MEASUREMENT.md) and `5_board/`.
Nothing here is a gate-level PER result. See section 11.

---

## 1. What the engine computes

| Item | Value |
|---|---|
| Subcarrier positions per frame | 64 |
| Hidden channels | 64 |
| Residual blocks | 7, two binary convolutions each |
| Block-boundary feature maps | 8, 24-bit signed fixed point with 10 fractional bits |
| Intra-block intermediate maps | 7, 1-bit (post-RSign) |
| Engines | 2, shared by the 7 blocks: engine 0 owns blocks 0-3, engine 1 owns blocks 4-6 |
| Processing elements | per engine `ENGINE_PE` = 64 channel-parallel PEs (deployed) or 32, each with two spatial lanes (even and odd FFT bins): 256 PE datapaths deployed |
| Binary PE pipeline | 8 stages |
| Pair queue | `QDEPTH` = 16 |
| Isolated latency, deployed (RTL simulation) | 1,417 cycles: frontend 410, seven blocks of 129, eight hand-overs of 2, backend 87, one output cycle (7.09 us at 200 MHz) |
| Saturated output interval, deployed (RTL simulation) | 673 cycles (phase 1: 412, phase 0: 261) |

The datapath is:

```text
 two LTF inputs + tag
        |
        v
   frontend  (normalise / SNR / stem)
        |
        v
   map 0  (24-bit boundary map)
        |
        v
   7 x residual block on 2 engines:  conv1 -> binary map -> conv2 + skip
        |
        v
   map 7  (24-bit boundary map)
        |
        v
   backend  (output BN / head / fixed-point restore)
        |
        v
   H / noise / SNR / gate / tag
```

An engine reads and writes an even/odd pair of columns as one transaction. With
32 PEs per engine adjacent output channels are folded over two clocks; with 64 PEs
a column is computed at once. Coefficients, bins, residuals and
valid flags are aligned to their computation stage. The frontend registers the
selected raw input and the stem input/weights separately, and shifts the SNR
`go`/bin/tone flags and their wait intervals to match; the backend registers the
existing fixed-point result between the output BN and the head multiply. All
arithmetic widths, rounding, saturation and parameter formats are unchanged from
the reference model.

**Where the storage actually lives.** Full feature maps go through
`cf_map.sv` -> `cf_bram.sv` -> the `cf_bram*_d*.xci` BMG instances, i.e. real
block RAM. The convolution sliding window, the small column queues, the frame
context and the stream-interface buffers are registers or LUT RAM; the
parameters are `$readmemh`-initialised ROMs. Not all storage in the engine is
BMG, and the engine is not described that way here. The C++ DPI model is used
only by simulation testbenches and by reference-check blocks excluded under
`SYNTHESIS`; the synthesizable datapath computes independently.

## 2. Channel-first address mapping

One logical operation reads or writes the 64-channel column of one `bin`. With
`WIDTH` the scalar bit width, `LANES` adjacent channels per physical word and
`BANKS` the number of banks:

```text
physical_word_width = WIDTH x LANES
GROUPS              = 64 / (BANKS x LANES)
channel             = (group x BANKS + bank) x LANES + lane
address             = bin x GROUPS + group
depth_per_bank      = 64 x GROUPS
```

| Feature map | WIDTH | LANES | Physical word | Legal `BANKS` | `GROUPS` per column |
|---|---:|---:|---:|---|---|
| Block-boundary / residual map | 24 | 1 | 24 bit | 1, 2, 4, 8, 16, 32, 64 | `64 / BANKS` |
| Intra-block binary map | 1 | 16 | 16 bit | 1, 2, 4 | `4 / BANKS` |

Each boundary map is split into an even-bin and an odd-bin stripe
(`cf_map_spatial.sv`, two `cf_map` instances), so one pair transaction returns the
columns of bins 2j and 2j+1; the formulas above apply within a stripe's column.

Example: a binary map with 4 banks covers all 64 channels with the 4 16-bit
words at one address; with 1 bank the same column is read as 4 groups in
sequence. Different banks hold **disjoint channel ranges** - they are *not*
`BANKS` replicas of the whole map. Reducing the bank count increases the depth
and the number of serial read rounds, and the physical BRAM primitive count also
depends on the BMG width/depth configuration.

## 3. The `cf_map` transaction contract

* A request accepted at clock edge `t` returns read data valid at `t + GROUPS + 1`.
* The write acknowledgement for the same request is valid at `t + GROUPS`.
* The minimum accept interval between consecutive requests is `GROUPS` cycles.

The BMG instances use native simple dual port (SDP) storage. The scheduler
guarantees read/write ownership of one boundary map within one phase; this is a
scheduling property, not a claim that the physical storage is a single-port
primitive.

Because the request latency is a function of `GROUPS`, and `GROUPS` is a
function of the per-map bank count, changing `BANKS` changes the engine's cycle
counts. That is why a bank configuration is validated as a whole (section 4)
rather than treated as a free knob.

## 4. The 15-entry `BANKS` vector and the three configurations

`BANKS[0:14]` are ordered:

```text
full0, binary0, full1, binary1, ..., full6, binary6, full7
```

Even indices configure the 8 24-bit maps; odd indices configure the 7 binary
maps. The three configurations that are compared in the manuscript are:

| Name | Full / binary banks | Full parameter value |
|---|---|---|
| Performance | 64 / 4 | `64,4,64,4,64,4,64,4,64,4,64,4,64,4,64` |
| Balanced | 32 / 2 | `32,2,32,2,32,2,32,2,32,2,32,2,32,2,32` |
| Resource | 16 / 1 | `16,1,16,1,16,1,16,1,16,1,16,1,16,1,16` |

`--banks` (verification entry point) and `-profile` (build entry point) accept
either a single count or all 15. Single-value expansion is:

* `64` -> the default performance configuration;
* `32` -> full = 32, binary = 4;
* `16` -> full = 16, binary = 4;
* `1` -> all 15 entries = 1 (the smallest accepted configuration, intended for
  resource/latency exploration of the standalone engine; it cannot meet the
  current RX integration deadline).

The generic CE RTL, its simulation and the standalone synthesis accept the
per-map configuration above. **The full-RX DCP assembly entry accepts only the
64/4 configuration**, the one whose deadline has been validated: before and after
the build the adapter's actual `BANKS` is bound against the core DCP
configuration, and an adapter-only edit, an instance parameter override or a
mismatched DCP link is rejected. Standalone results at other bank counts are
therefore not a deadline or physical-timing pass for the full receiver.

## 5. Two-phase block-interleaved schedule

The scheduler's unit of map ownership transfer is one complete residual block,
numbered from 0:

| Phase | Tasks that may start together |
|---|---|
| 0 | blocks 0, 2, 4, 6 |
| 1 | frontend, blocks 1, 3, 5, backend |

Tasks in the same phase use disjoint source/destination boundary maps. A block
may start only when its source map is valid and its target map is free; the
frontend needs a pending input and a free map 0; the backend needs a valid map 7
and a reserved output slot. This lets different frames sit at different
non-adjacent layers, but it never lets one frame bypass an adjacent-layer data
dependency.

The scheduler executes **SELECT -> RUN -> COMMIT**:

1. **SELECT** - choose the set of tasks for the current phase from the
   block/map ownership state (sources valid, targets free, output slot
   available).
2. **RUN** - let them execute. A phase may last many cycles.
3. **COMMIT** - every started task must have drained its read responses, its
   arithmetic pipeline and its write acknowledgement before the map valid bits
   are committed and the phase flips.

That drain is a **global completion barrier (fence)**. It is not per-cycle
alternation between layers, and it does not let a task that finishes early cross
into the next phase. The drain is also why the queue credits and the write
acknowledgements are separate events: the queue reserves capacity when a whole
column is issued and returns credit when `cf_map` accepts that column, while the
write acknowledgement participates in the completion barrier. One cannot
substitute for the other.

Each valid boundary map carries a `cf_context_t` with that frame's base complex
value, RMS, SNR, gate, noise and tag. When a block completes, the context moves
downstream with the feature-map ownership; output slots hold a frame's result
during backpressure. Reset clears the map valid bits, the in-flight state and the
contexts, so stale BRAM contents can never be mistaken for a valid new frame.

### 5.1 Inside one block

`conv1` produces the binary intermediate map, then `conv2` reads it while the
original 24-bit source map is retained and read for the residual add. The two
convolutions of a block **reuse the engine's PEs**; they do not compute
simultaneously. Each convolution reads 96 columns as 48 pair requests in the order
`48..63, 0..63, 0..15`: 16 warm-up pairs, then 32 output pairs, through a
34-column binary window that shifts two columns per response and supports the
model's mixed dilation and circular padding. The request interval follows from the
`GROUPS` values of the maps involved and is further bounded by write-back credits
and backpressure.

### 5.2 Scheduler semantics

The scheduling unit is a whole residual block, and the two convolutions inside a
block run serially on the engine's PEs. Frames overlap, and non-adjacent blocks
are isolated by map ownership; ownership transfers at the end of a phase. The two
engines each serialize the blocks they own within a phase. With the 64/4 bank
profile, doubling the PE count from 32 to 64 per engine shortens each block from
193 to 129 cycles.

## 6. Stream and whole-frame interfaces

Both top levels use a single clock `clk` and an active-high synchronous `rst`,
and accept data on a `valid && ready` handshake. When a transfer is not accepted,
the producer must hold `valid` and the associated data stable.

| Interface | `ce_cf_accelerator` (whole frame) | `ce_cf_stream` (stream) |
|---|---|---|
| Input data | `in_y1`, `in_y2`, 2048 bit each = 64 complex words | `in_y1`, `in_y2`, 32 bit each per beat; **64 valid handshakes per frame** |
| Input order | bin `n` at `[32*n +: 32]` | natural FFT bin order 0..63 |
| Complex word format | `{signed I16, signed Q16}` | same |
| Frame marker | 32-bit `in_tag` | 32-bit `in_tag`, constant for the whole frame; `in_last` is 1 only on the 64th handshake |
| Output data | `out_h` 2048 bit, one handshake per frame | `out_h` 32 bit, 64 handshakes, `out_last = 1` on the last |
| Output metadata | `out_tag`, `out_noise` (32 bit); `out_snr`, `out_g` (16 bit) | every output beat carries the same frame's fields |

* `out_snr` is in **1/16 dB** units, as in the original interface.
* `out_g` is the **Q15** reliability gate.
* The stream interface has separate one-frame input and output buffers; the core
  can additionally hold other frames at different block boundaries.
* Under output backpressure the output data, `last` and the metadata all remain
  stable.
* `input_protocol_error` is a sticky error bit cleared by reset. An early
  `last` discards that frame; a missing `last`, or a tag change mid-frame,
  discards input until the next `last` so that the frame boundary is recovered.
* The stream interface does **not** include the receiver clock-domain conversion
  or the original openwifi control-signal adaptation. That is the adapter's job
  (section 7).

## 7. RX integration: 100 MHz RX / 200 MHz CE, CDC adapter, readiness bound at cycle 1708, completion at cycle 1775

`ce_core_cf_adapter.sv` exchanges inputs and results between the 100 MHz receiver
and the CE engine through an **asynchronous FIFO**. The result must be ready by the
**readiness bound at RX cycle 1708** (17.08 us), and the adapter preserves the
receiver's fixed completion of the write-back at **RX cycle 1775** (17.75 us). A
missed bound or a protocol error fails the simulation.

Recorded behaviour of this integration (200 MHz CE / 100 MHz RX; values of
`7_paper_results/data/latency_constants.json` and `rtl_facts.json`, RTL simulation):

* Deployed engine (64+64 PEs, 64/4 banks): the estimate is ready at RX cycle 849
  (8.49 us), 859 cycles (8.59 us) before the bound; the write-back is done at RX
  cycle 1775. In the RTL system-simulation campaign the equalizer first applies the
  refined estimate to an HT data symbol about 23.3 us after the first L-LTF read
  (23.350 us for each of the 160 packets; per-packet read times in
  `7_paper_results/data/rtl_equalizer_reads.csv`).
* The adapter accepts **one transaction at a time** and stays busy until RX cycle
  1775; a new `start` while busy is a protocol error. The saturated output interval
  of 673 CE cycles describes the standalone engine under saturated traffic.
* Only `CE_MODE=2` (the fixed-point network) is supported by the integration;
  any other value raises an explicit error at build, synthesis and simulation
  entry.

### 7.1 Reset semantics of the adapter

The adapter distinguishes two resets:

* the packet `rst`, sampled by the RX clock. A short pulse that does not cross an
  RX sampling edge is ignored;
* the global `ce_reset`, captured asynchronously, which clears the frame tag and
  releases the tag reset through a two-stage RX chain.

The RX and CE main resets each release through a three-stage chain; the FIFO
reset is registered in the local clock. A valid packet reset cancels the
in-flight transaction and preserves the tag sequence; a reset coincident with
`start` does not accept the transaction and does not consume a tag.

### 7.2 Historical integration tests (2026-10-20)

The tests below used the predecessor design. The deployed engine's verification
is documented in the [full-receiver RTL simulation](../3_simulation/full_receiver_per/README.md)
and the [PS board records](../5_board/ps/README.md).

* 23 complete transactions, 3 reset-cancelled transactions and 3 ignored short
  packet-reset pulses.
* All 23 complete transactions are bit-exact against the C++ reference and
  against the full Python integer network; 19 of them pass the PyTorch float
  threshold. Four boundary inputs are reported separately, two of which do not
  meet the -30 dB NMSE threshold; the note does not claim all 23 pass the float
  threshold.
* A 200 MHz reset-version full RX passed the ref single-packet and v25 20-packet
  regressions (21 packets), and the PS/DDR/DMA system regression passed with the
  same 21 packets; physical timing is verified separately from the route reports.

## 8. Build entry points

### 8.1 Standalone CE core (out of context, no board part, no vendor licence)

```text
# run from 4_fpga/build/ (git-ignored; Vivado writes vivado.log / vivado.jou into the current folder)
vivado -mode batch -source ../../hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl \
  -tclargs -interface core|stream -profile <banks> -period <ns> \
           -stage prepare|synth|route -out <fresh-directory> [-params <six-MEM-directory>]
```

| Stage | What it does | Marker | Output |
|---|---|---|---|
| `prepare` | capture and SHA-256-freeze RTL/XCI/MEMs, create the OOC project, read the IPs | `CF-BUILD-PREPARED` | `source/`, `source_manifest.json`, `build_config.json` |
| `synth` | `synth_design -mode out_of_context`, primitive/BRAM inventory | `CF-BUILD-COMPLETED` | `synthesized.dcp`, `build_result.json`, `reports/` |
| `route` | prepare + synth + opt/place/phys_opt/route | `CF-BUILD-COMPLETED` | `routed.dcp`, `build_result.json`, `reports/` |

The build targets `xczu9eg-ffvb1156-2-e`. It refuses to overwrite an existing
output directory, and every invocation creates a new one. `-period 5` is a 5 ns
time target (200 MHz); `build_result.json` reporting `COMPLETED` only means the
script finished - the setup/hold, unconstrained-path, pulse-width, DRC and route
reports still have to be read.

In this repository the wrappers are
[`4_fpga/rebuild_core.ps1`](../4_fpga/rebuild_core.ps1) (routed) and
[`4_fpga/rebuild_core_synth.ps1`](../4_fpga/rebuild_core_synth.ps1) (synthesis
only), which invoke the frozen `-interface stream -period 5 -profile 64`
configuration. The wrappers find a Python 3.11+ interpreter (`RGBRN_PYTHON`,
`CF_PYTHON`, `HWAXI_PYTHON` or `PATH`) and hand it to `build.tcl` as
`CF_PYTHON`; for a direct call set `CF_PYTHON` yourself.

`scripts/create_ip.tcl` regenerates the 18 `cf_bram*` XCIs from the free
`blk_mem_gen` 8.4 IP; it is **not** needed for a rebuild, because `build.tcl`
reads the shipped XCIs.

### 8.2 ZCU102 receiver with PS and DDR replay

The final board design uses the Zynq UltraScale+ processing system, its DDR interface, and AXI DMA to replay
the test waveforms. The RX clock is 100 MHz and the channel-estimation clock is 200 MHz. Vivado 2025.2,
the ZCU102 part0 3.4 board files, and an AMD Viterbi IP licence are required.

~~~powershell
.\run.ps1 build-board -Weights v3 -Stage prepare -Run
.\run.ps1 build-board -Weights v3 -Run
.\run.ps1 build-board -Weights mixed -Run
~~~

Each command starts from the shipped RTL and six MEM files of the selected weight set, using a fresh
output directory. The prepare stage creates and validates the block design; the full build synthesises
and routes the design, writes timing reports, and generates the board bitstream and PS initialization
script locally. See the [FPGA build guide](../4_fpga/README.md) for configurable output and strategy details,
and the [PS board guide](../5_board/ps/README.md) to replay or verify measurements. Store working copies
under a short directory on Windows so that Vivado can write its nested constraint paths.

The archived JTAG-to-AXI flow has the separate target build-board-psfree. Its recorded timing and power
belong to that historical test platform.

### 8.3 Parameter binding

`build.tcl` defaults to the six v6 `bnn_*.mem` images in
`ip/openofdm_rx/verilog/bnn_params/`; `-params` selects another directory, for
example `channel_first/model/params_v3`. The six images are `$readmemh`
initialised ROMs and are captured into the build output, so a build is bound to
exactly the six MEMs it recorded (`source_manifest.json`, and per-MEM SHA-256 in
the board flow's build reports). Weights participate in synthesis constant
propagation: changing the checkpoint requires re-synthesis, and the netlist and
timing results used for a board build must be regenerated.

## 9. Files that matter

| Path | Content |
|---|---|
| `channel_first/rtl/` | 15 SystemVerilog files: 11 top-level plus `arithmetic/` (layers, pre/post, SNR PC, `ce_core_rtl_defs.vh` parameter ROM map and word formats) |
| `channel_first/rtl/cf_map.sv`, `cf_bram.sv` | feature-map port and BMG wrapper implementing section 2/3 |
| `channel_first/rtl/cf_block_shared.sv` (the engine instantiated by the accelerator), `cf_block.sv`, `cf_map_spatial.sv` | residual-block engine, per-map `BANKS`; two-stripe map |
| `channel_first/rtl/ce_cf_accelerator.sv`, `ce_cf_stream.sv` | the two top levels of section 6 |
| `ip/openofdm_rx/verilog/ce_core_cf_adapter.sv` | the RX/CE CDC adapter of section 7 |
| `channel_first/ip/cf_bram*/` | 18 `blk_mem_gen` `.xci` customizations |
| `channel_first/model/params_v3`, `params_mixed_af`, `params_v6` | the three parameter sets: TGn-B (V3), TGn A-F mixture, v6 (default of the in-tree flows) |

## 10. Configuration knobs that change the cycle budget

Any change to the following invalidates the recorded cycle counts and must be
re-checked against the RX deadline and against physical timing:

* `ENGINE_PE` (32 or 64 per engine, passed to `PE_COUNT`) and `QDEPTH`;
* the 15-entry `BANKS` vector (section 4);
* the parameter set (V3, A-F mixture or v6) - synthesis constant propagation can
  change the netlist;
* the core clock period.

## 11. What this document does not claim

* The final board replay averaged 2.6686 W on the five monitored PL regulator-output rails over 58.768 s
  (684 readings, 0.2532% packet-streaming duty). The corresponding configured-idle and post-replay windows
  averaged 2.9553 W and 2.6190 W. The scope and raw sample checks are in the
  [power measurement notes](POWER_MEASUREMENT.md).
* No gate-level (post-synthesis or post-route) PER campaign. The PER evidence is
  behavioural RTL simulation plus the board measurement.
* No statement that the standalone core's cycle counts at a non-64/4 bank
  configuration are a full-receiver deadline pass.
* No statement that the fitted 200 MHz result is a maximum frequency, or that a
  rebuilt netlist is bit-identical to the recorded one.
