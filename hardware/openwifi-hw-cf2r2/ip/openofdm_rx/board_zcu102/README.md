# board_zcu102 - ZCU102 block designs for the channel-first receiver

Tcl flows and helper RTL that build the ZCU102 receiver around the channel-first CE core. Two
block designs are provided; both use the same receiver sources (`../verilog/`), the same bridge
(`ofdm_rx_dma_bridge.v`) and the same 100 MHz receiver / 200 MHz CE clock plan from the 300 MHz
differential board clock through `clk_wiz_0`.

| design | script | what it is | used for |
|---|---|---|---|
| **PS-free JTAG-to-AXI** | `build/build_zcu102_jtag.tcl` (V3 weights) and `build/build_zcu102_jtag_mixed_20261124.tcl` (mixed A-F weights) | no Zynq PS: JTAG-to-AXI master, AXI DMA, IQ and record BRAMs, bridge, receiver with the CE core, MMCM-locked self-reset (`jtag_axi/psfree_reset.v`) and status block (`jtag_axi/psfree_status.v`) | **all paper board tests** (bit-exact CE read-back, board PER, power study, mixed weights); architecture, address map and measured results in [`docs/BOARD_TEST.md`](../../../../../docs/BOARD_TEST.md) |
| PS-based | `build/build_zcu102.tcl` | Zynq UltraScale+ PS8 + SmartConnect + AXI DMA + bridge + receiver | earlier integration flow, driven by `4_fpga/rebuild_board.ps1` |

```
board_zcu102/
  build/build_zcu102.tcl                      PS-based flow: project, BD, synthesis, implementation, bitstream, XSA
  build/build_zcu102_jtag.tcl                 PS-free flow (-variant smoke|full, -stage bd|prepare|synth|route)
  build/build_zcu102_jtag_mixed_20261124.tcl  PS-free flow with the mixed A-F weights (-weights mixed)
  build/ce_analysis.tcl, ce_analysis2.tcl     resource / timing / power of the CE module on a routed checkpoint
  jtag_axi/psfree_reset.v, psfree_status.v    reset and status RTL of the PS-free design (authors' RTL)
  jtag_axi/zcu102_jtag_smoke.xdc              clock-only constraints of the smoke variant
  sim/                                        system-level testbenches and cross-check scripts (see the harness reference below)
  ofdm_rx_dma_bridge.v                        AXI-stream playback/capture bridge (module reference)
  div_gen_xlslice_0_0.v                       RTL replacement of the div_gen xlslice (Dout = Din[55:24])
  zcu102_bnn.xdc                              board pins (300 MHz diff clock, LEDs)
  NOTICE                                      licence classification of this directory
  README.md                                   this file
```

The receiver RTL is read from `../verilog/` (never copied); the nine sub-IP customizations are
copied from `../ip_repo/` into the project and synthesized out of context there, exactly as in
the original openofdm_rx project. The six BNN parameter MEMs are read from `../verilog/bnn_params/`
(v6 default) by the PS-based flow; the PS-free flow copies them from
`../../channel_first/model/params_v3/` (`-weights v3`, the paper configuration),
`../../channel_first/model/params_mixed_af/` (`-weights mixed`) or `../verilog/bnn_params/`
(`-weights v6`) into the project (`cf_config/params`) and records the file sizes in
`weight_images.txt`. Never mix MEM sets.

## Requirements

* Vivado 2025.2, device `xczu9eg-ffvb1156-2-e`.
* ZCU102 board files `xilinx.com:zcu102:part0:3.4` (installed in Vivado).
* Python 3.11+ in `CF_PYTHON` (all Python checks are invoked with it; the Tcl scripts stop with
  a clear message when it is not set).
* AMD Viterbi IP licence (`viterbi_v7_0`) for synthesis/implementation of the receiver; the free
  `blk_mem_gen`, `xfft`, `div_gen` and `complex_multiplier`/LUT ROM IPs are regenerated from the
  shipped XCI/COE. Without the licence the `bd` and `prepare` stages still run.

The scripts refuse output directories outside `openwifi-hw-cf2r2` (and refuse to overwrite
existing ones), so run them through the wrappers in `4_fpga/` or point `-project`/`-out` into
this tree.

## Usage - PS-free design (paper board tests)

Wrappers (print the command with `-DryRun`, never start Vivado in that mode):

```powershell
.\4_fpga\rebuild_board_psfree.ps1 -Stage bd -DryRun     # block-design validation only
.\4_fpga\rebuild_board_psfree.ps1                       # route: synth + impl + bitstream + .ltx + reports
.\4_fpga\rebuild_board_psfree_mixed.ps1                 # same flow with the mixed A-F weights
```

The command the wrappers run (BOARD_TEST.md, section 3, with `-notrace` added), with `CF_PYTHON`
set and from `4_fpga/build/` with full paths, because Vivado writes `vivado.log` and `vivado.jou`
into its working directory (`verify` rejects them in tracked folders):

```powershell
vivado -mode batch -notrace -source <repo>/hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102_jtag.tcl `
    -tclargs -stage route -variant full -weights v3 -ce-mhz 200 -jobs 4 `
    -project <new project dir> -out <new output dir>
```

Use `hardware/openwifi-hw-cf2r2/channel_first/jt_<name>` and `hardware/openwifi-hw-cf2r2/results/<name>`
(full paths), as the wrappers do by default: the script accepts only folders inside the hardware
tree, and `verify` skips these two while it reports files in other new folders there.

Stages: `bd` (block design validated, marker `JTAG-BD-VALID`), `prepare` (`JTAG-BOARD-PREPARED`),
`synth` (`JTAG-BOARD-SYNTHESIZED`), `route` (`JTAG-BOARD-DONE`, bitstream + `.ltx` + reports in
`-out`). Variant `smoke` builds the infrastructure-only design (no receiver); `full` the complete
test architecture. Every stage logs to `<out>/build_log.txt`; a failure prints `BUILD-FAIL`.

Implementation numbers of a finished build are extracted without copying the Vivado reports
(which contain host and path lines) by `4_fpga/extract_impl_numbers.py`.

## Usage - PS-based design

Two CE integration modes:

* `-ce-mode dcp` - board project with the CE core as a black-box stub; the already-synthesized
  core netlist is linked later by `channel_first/scripts/implement_board.tcl`. This is the flow
  driven by `4_fpga/rebuild_board.ps1`.
* `-ce-mode rtl` - the board project re-elaborates the CF2 core RTL inside the receiver module
  reference. Simpler to start, but it re-synthesizes the core as part of board synthesis.

Stages (`-stage prepare|synth|route`) and examples:

```powershell
# run from 4_fpga/build/ with CF_PYTHON set (Vivado writes vivado.log / .jou into the current folder)
# DCP mode: prepare the board project only (no synthesis; usable without the
# Viterbi licence), then implement with implement_board.tcl
vivado -mode batch -notrace -source <repo>/hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102.tcl `
  -tclargs -stage prepare -ce-mode dcp -ce-mhz 200 `
  -project <repo>/hardware/openwifi-hw-cf2r2/channel_first/board_impl_200 `
  -out     <repo>/hardware/openwifi-hw-cf2r2/results/zcu102_board_200

# RTL mode: full synthesize + implement + bitstream + XSA (Viterbi licence!).  Give -project and -out:
# the default project folder, ip/openofdm_rx/zcu102_channel_first, lies in the tracked tree
vivado -mode batch -notrace -source <repo>/hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102.tcl `
  -tclargs -stage route -ce-mode rtl -ce-mhz 200 `
  -project <repo>/hardware/openwifi-hw-cf2r2/channel_first/board_impl_200_rtl `
  -out     <repo>/hardware/openwifi-hw-cf2r2/results/zcu102_board_200_rtl
```

Completion markers: `CF-BOARD-PREPARED` (prepare), `CF-BOARD-SYNTHESIZED` (synth), `BUILD-DONE`
(route, bitstream + `.xsa` written to the `-out` directory). Every stage logs to
`<out>/build_log.txt`; route-stage reports (timing, utilization, DRC, clocks, IO, power) are
written next to it.

## Files intentionally not packaged

`build/run_build.bat`, the xsim project files `sim/board_vlog.prj` / `board_vhdl.prj` and
`sim/board_run.tcl` (generated or workstation launchers), the AMD-generated Viterbi functional
netlist used by the system simulation (generate it with your own licensed Vivado and pass it to
`sim/mk_sys_sim.tcl -viterbi`), and every run output (records, logs, reports, bitstreams, `.xsa`).
The receiver RTL testbenches (`dot11_tb.v`, `dot11_side_ch_tb.v`) remain in `../verilog/`.

## Licences

See `NOTICE` in this directory and `../NOTICE` for the per-file classification: the authors'
original RTL carries `SPDX-License-Identifier: Apache-2.0`, the openwifi-derived receiver files
are AGPL-3.0, OpenOFDM-derived files keep Apache-2.0, and the AMD IP customizations are
regenerated by the user.

---

## Harness reference (PS-based design): block design, DMA playback harness

> **Scope of this file in the repository.** It documents the receiver harness of the original
> **PS-based** ZCU102 design (`build/build_zcu102.tcl`, flow `4_fpga/rebuild_board.ps1`), the
> simulation helpers in `sim/` and the channel-estimator analysis scripts in `build/`. Every board
> test and every implementation number of the paper uses the **PS-free JTAG-to-AXI design** instead:
> `build/build_zcu102_jtag.tcl` (V3 weights) and `build/build_zcu102_jtag_mixed_20261124.tcl`
> (mixed A-F weights) with the helper RTL in `jtag_axi/`; its architecture, address map, build
> commands and measured results are in [`docs/BOARD_TEST.md`](../../../../../docs/BOARD_TEST.md), and the
> wrappers are `4_fpga/rebuild_board_psfree.ps1`, `4_fpga/rebuild_board_psfree.sh` and
> `4_fpga/rebuild_board_psfree_mixed.ps1`.
>
> Paths of the form `results/...` in the tables below name run directories of the original research
> workspace; those run outputs (logs, records, reports, bitstreams, `.xsa`) are not part of this
> repository. The resource, timing and power figures in the section "Channel estimator resources and
> latency" belong to the earlier PS-based build at 100 MHz and are kept as recorded; the paper
> numbers of the PS-free V3 build are in `docs/BOARD_TEST.md` and `7_paper_results/data`.

The receiver of `ip/openofdm_rx` (BNN channel estimator, synthesis view of `ce_core_dpi.sv`, cosim configuration i2m2:
IMPL 2, MODE 2, LAT 130) is placed in a Vivado block design with the Zynq UltraScale+ PS as an RTL module reference.
There is no RF front end: the ARM core plays IQ samples from DDR into the receiver through an AXI DMA and receives the
decoder events (bytes, FCS, header, PHY length, CSI, preamble detection) as 64-bit records through the same DMA.

## Block design (project ip/openofdm_rx/zcu102_bnn, bd `system`)

```
USER_SI570 300 MHz (AL8/AL7, DIFF_SSTL12) -> clk_wiz_0 -> clk_out1 100 MHz (all PL logic, HPM0 / HP0 clocks)
pl_resetn0 + MMCM locked -> rst_100 (proc_sys_reset)

PS8 M_AXI_HPM0_FPD (32 bit) -> sc_ctrl -> openofdm_rx_0/s00_axi         0xA000_0000  64K
                                       -> ofdm_rx_dma_bridge_0/s_axi    0xA001_0000  64K
                                       -> axi_dma_0/S_AXI_LITE          0xA002_0000  64K
PS8 S_AXI_HP0_FPD (64 bit)  <- sc_mem  <- axi_dma_0 M_AXI_MM2S (32 bit), M_AXI_S2MM (64 bit), 40-bit addresses
PS8 pl_ps_irq0              <- {s2mm_introut, mm2s_introut}   (In1, In0)

axi_dma_0 M_AXIS_MM2S (32 bit {I16,Q16}) -> bridge s_axis -> sample_in / sample_in_strobe -> openofdm_rx_0
openofdm_rx_0 status outputs -> bridge -> m_axis (64-bit records) -> axi_dma_0 S_AXIS_S2MM
bridge led[7:0] -> led_8bits (GPIO LEDs DS38..DS45)
```

AXI DMA: simple mode (no scatter-gather), length register 26 bit, MM2S burst 16, S2MM burst 16.

## Sources

| file | content |
|---|---|
| board_zcu102/ofdm_rx_dma_bridge.v | playback / capture bridge (module reference) |
| board_zcu102/div_gen_xlslice_0_0.v | RTL equivalent of the xlslice instance of div_gen (Dout = Din[55:24]) |
| board_zcu102/zcu102_bnn.xdc | pins of the clock input and the LEDs |
| board_zcu102/sim/tb_board.v | receiver top level + bridge testbench |
| board_zcu102/build/build_zcu102.tcl | batch build of the PS-based design: project, block design, synthesis, implementation, bitstream, .xsa (needs `CF_PYTHON`; driven by `4_fpga/rebuild_board.ps1`) |
| board_zcu102/build/build_zcu102_jtag.tcl | batch build of the **PS-free** JTAG-to-AXI design used for all paper board tests (`-variant smoke\|full`, `-stage bd\|prepare\|synth\|route`, `-weights v3\|v6`; needs `CF_PYTHON`; driven by `4_fpga/rebuild_board_psfree.ps1`) |
| board_zcu102/build/build_zcu102_jtag_mixed_20261124.tcl | the same flow with `-weights mixed` (mixed A-F weights from `channel_first/model/params_mixed_af`; driven by `4_fpga/rebuild_board_psfree_mixed.ps1`) |
| board_zcu102/jtag_axi/psfree_reset.v, psfree_status.v | MMCM-locked self-reset and AXI4-Lite status block of the PS-free design (authors' RTL) |
| board_zcu102/jtag_axi/zcu102_jtag_smoke.xdc | clock-only constraints of the smoke variant |
| board_zcu102/sim/tb_board.v | receiver top level + bridge testbench |
| board_zcu102/sim/cmp_board.py | compares board_records.txt with the dot11_tb dumps (byte_out / fcs_out / phy_len / preamble detection) |
| board_zcu102/sim/tb_system.sv | system-level testbench of the block design: PS VIP (register access on M_AXI_HPM0_FPD, DDR model behind S_AXI_HP0_FPD), AXI DMA, SmartConnects, receiver, bridge |
| board_zcu102/sim/mk_sys_sim.tcl | creates the xsim scripts of tb_system (sim_1 of the PS-based board project: generate_target simulation, launch_simulation -scripts_only); arguments `-project`, `-viterbi`, `-out`, `-dpi` (the Viterbi functional netlist must be generated by the user with a licensed Vivado) |
| board_zcu102/sim/sys_xcheck.py | cross-validation of one system-simulation case: records vs dot11_tb dumps, CRC-32 of the MPDUs vs fcs_ok, RTL H vs the PyTorch fp64 model (only with `--ckpt` and `--cnn-dir`, see the script header), CE latency |
| board_zcu102/build/ce_analysis.tcl, ce_analysis2.tcl | resource / timing / power reports of the channel estimator on a routed checkpoint (`-tclargs -dcp <routed.dcp> -out <dir>`; the routed checkpoint is produced by a build and is not shipped) |

The receiver RTL is read from `ip/openofdm_rx/verilog` (not copied); the sub-IP xci/coe files of `ip/openofdm_rx/ip_repo`
are copied into `zcu102_bnn/ipsrc` and synthesized out of context there, the openofdm_rx project is not modified.
Every file the receiver RTL `includes is in the project as a Verilog header (module-reference requirement). The module
references are synthesized out of context (runs system_openofdm_rx_0_0_synth_1, system_ofdm_rx_dma_bridge_0_0_synth_1);
the six $readmem parameter files of the BNN core are read from ip/openofdm_rx/verilog/bnn_params in that run.
The project lies one level below `ip/openofdm_rx`, so `CE_PARAM_DIR` ("../../../verilog/bnn_params/") of the synthesis
view resolves from `zcu102_bnn.runs/<run>/` to `ip/openofdm_rx/verilog/bnn_params` exactly as in the openofdm_rx project.

## openofdm_rx registers (base 0xA000_0000), values of dot11_tb

| offset | value | meaning |
|---|---|---|
| 0x04 | 0x0000_0001 | reg1: force_ht_smoothing 1, threshold_scale 1 (bit 8 = 0), watchdog on, power trigger forced |
| 0x08 | 0x0040_0000 | reg2: power threshold 0, dc_running_sum_th 64 |
| 0x0C | 100 | reg3: min_plateau |
| 0x10 | 0x06A4_E001 | reg4: soft decoding, min_signal_len_th 14, max_signal_len_th 1700 |
| 0x14 | 0x0000_0304 | reg5: fft_win_shift 4, small_eq_out_counter_th 48 |
| 0x48 | 22 | reg18: phase_offset_abs_th |
| 0x00 | 1 then 0 | receiver reset pulse |
| 0x7C | read 0xCAFE_0001 | git revision register |

## Bridge registers (base 0xA001_0000)

| offset | name | description |
|---|---|---|
| 0x00 | CTRL | [0] run, [1] soft reset (self-clearing: FIFOs, counters, state) |
| 0x04 | STATUS | [2:0] state (0 idle 1 play 2 tail 3 drain 4 end 5 done), [3] input TLAST seen, [4] END written, [5] underflow seen, [6] record dropped, [7] input FIFO empty, [8] output FIFO empty, [9] run |
| 0x08 | STROBE_DIV | clocks per sample, values below 5 act as 5 (reset 5 = 20 Msps at 100 MHz) |
| 0x0C | RSSI | rssi_half_db (reset 0) |
| 0x10 | FC_MHZ | Fc_in_MHz (reset 5220) |
| 0x14 | TRIG | [0] trigger_mode_setting_en, [1] para_valid, [11:2] para_rx_sensitivity_th (reset 0) |
| 0x18 | REC_MASK | bit t enables record type t (reset 0xBE: all but EQ) |
| 0x1C | DRAIN | idle clocks after the last sample before the END record (reset 20000) |
| 0x20 | TAIL_ZEROS | zero samples appended after the input TLAST (reset 0) |
| 0x24 | SAMPLES | samples presented |
| 0x28 | UNDERFLOW | input FIFO empty when a sample was due (after the first sample) |
| 0x2C | RECORDS | records written (END included) |
| 0x30 | DROPS | records dropped (type FIFO full) |
| 0x34 | PKTS | fcs_out_strobe count |
| 0x38 | FCS_OK | fcs_out_strobe with fcs_ok |
| 0x3C | ID | 0x0FD1_2409 |

LEDs: [0] heartbeat, [1] playing, [2] FCS ok, [3] FCS error, [4] demod_is_ongoing (stretched), [5] underflow seen,
[6] record dropped, [7] END written.

## Record format (S2MM, 8 bytes each, little endian)

`[63:60]` type, `[55:32]` sample index (samples presented so far = iq_count of dot11_tb), `[31:0]` payload

| type | event | payload |
|---|---|---|
| 1 BYTE | byte_out_strobe | {byte_count[15:0], 8'h00, byte_out[7:0]} |
| 2 FCS | fcs_out_strobe | {pkt_rate[7:0], pkt_len[15:0], 7'b0, fcs_ok} |
| 3 HDR | pkt_header_valid_strobe | {pkt_rate, pkt_len, 3'b0, ht_sgi, ht_aggr_last, ht_aggr, ht_unsupport, pkt_header_valid} |
| 4 PHYLEN | fcs_out_strobe | {phy_len_valid, 6'b0, n_ofdm_sym[14:0], n_bit_in_last_sym[9:0]} |
| 5 CSI | csi_valid | csi {I16, Q16} |
| 6 EQ | equalizer_valid | equalizer {I16, Q16} |
| 7 SYNC | preamble detection rising edge | {phase_offset_taken[15:0], 14'b0, long, short} |
| 15 END | end of run (TLAST) | samples presented |

## Simulation results (tb_board, xsim, cosim configuration i2m2)

| case | stimulus | result |
|---|---|---|
| ref | ht_mcs7_gi1_aggr0_len14_pre100_post200_openwifi.txt (1092 samples) | 157 records: BYTE 23, FCS 1 (ok), PHYLEN 1, HDR 1, SYNC 2, CSI 128, END. Byte values and sample indices, FCS, phy_len and preamble detection indices identical to results/bnn_r/r_i2m2_ref (dot11_tb); ce_xcheck PASS; UNDERFLOW 0, DROPS 0 |
| v25 | ber_valch_snr25dB.txt (25840 samples, 20 packets) | 3121 records: BYTE 460, FCS 20 (12 ok), PHYLEN 20, HDR 20, SYNC 40, CSI 2560, END. Identical to results/bnn_r/r_i2m2_v25; ce_xcheck 20/20 PASS; UNDERFLOW 0, DROPS 0 |

Records and logs: results/zcu102/board_sim/<case>. Implementation reports, bitstream and .xsa: results/zcu102.

## System simulation (tb_system.sv, xsim, results/zcu102/sys_sim)

tb_system instantiates `system_wrapper` with the 300 MHz board clock and drives the whole data path as the ARM would:
the stimulus file is converted to 32-bit words and pre-loaded into the DDR model of the Zynq UltraScale+ VIP
(`pre_load_mem_from_file`, IQ buffer 0x0_1000_0000), the receiver / bridge / DMA registers are written through
M_AXI_HPM0_FPD with the run sequence below (S2MM armed first, record buffer 0x0_2000_0000, 1 MB), the bridge STATUS
register is polled until the END record, the S2MM status / length registers and the interrupt lines
(`pl_ps_irq0[1:0]` = {s2mm_introut, mm2s_introut}) are checked, and the records are read back from the DDR model
(`read_mem`) into sys_records.txt. Channel-estimator probes (sys_ce_probe.txt: START / DONE / HVAL with sample index,
cycle, latency, snr_hat_q4, g_q15; sys_ce_y_in.txt; sys_ce_h.txt) and the DPI checker output (ce_xcheck.txt) are
written as in dot11_tb.

Scripts: `mk_sys_sim.tcl` (batch Vivado, once) writes compile.bat / elaborate.bat / tb_system_vlog.prj / tb_system_vhdl.prj
into `<project>.sim/sim_1/behav/xsim`; the original run scripts (not shipped) copied them into a private
directory `<project>.sim/sim_sys/behav/xsim`, installed tb_system.sv, compiled (xvlog --incr), elaborated (xelab with
`-sv_lib dpi -sv_root ce_dpi`) and ran `xsim tb_system_behav -tclbatch run_all.tcl` per case with the stimulus copied
to board_stim.txt; then `sys_xcheck.py <case_dir> <dot11_tb_ref_dir> --json ...` (Python with NumPy; PyTorch only for part 3).

VIP notes (Vivado 2025.2, zynq_ultra_ps_e_vip 1.0 rev 22):
- reset sequence of the product guide is required: `por_srstb_reset(1)`, `fpga_soft_reset(1)` (pl_resetn0 = 0),
  `por_srstb_reset(0)`, later `por_srstb_reset(1)` and `fpga_soft_reset(0)`. Without the POR pulse the sw_clk state
  machines of the VIP (S_AXI_HP0_FPD read / write FSMs, DDR controller, interconnect arbiters) are never initialised
  and DMA reads from the DDR model never return data (forward-progress timeout of the slave read driver).
- `fpga_soft_reset(ctrl)`: pl_resetn<i> = !ctrl[i], i.e. ctrl = 1 asserts the PL reset.
- the DDR write arbiter of the VIP has a `#0` race on an isolated final burst: the last S2MM burst of a run
  (the partial burst that ends with the END record) is not stored in the DDR model and reads back as X. tb_system
  therefore keeps a write monitor on the PS boundary (saxigp2_* of the PS cell, every beat the PS accepted, indexed
  by address) and takes those records from the monitor; all other records are compared with the monitor
  (0 mismatches in both cases).
- hierarchical references from the SystemVerilog testbench into VHDL instances (proc_sys_reset) crash xelab;
  only Verilog / SystemVerilog instances are referenced.

Results (tb_system, xsim, cosim configuration i2m2, VIP DDR latency profile RANDOM):

| case | run | records / packets | checks |
|---|---|---|---|
| ref | 1092 samples, END at cycle 27227, 274 us simulated (2.3 min wall), 69 MM2S read bursts (64 B), 10 S2MM write bursts | 157 records (BYTE 23, FCS 1 ok, PHYLEN 1, HDR 1, SYNC 2, CSI 128, END), PKTS 1, FCS_OK 1, UNDERFLOW 0, DROPS 0, pl_ps_irq0 = 11 after the run, 00 after clearing the IOC bits | records identical to results/bnn_r/r_i2m2_ref (dot11_tb) and to the tb_board run; CRC-32 of the MPDU valid = fcs_ok; ce_xcheck 1/1 PASS (H and scalars identical to the C++ fixed-point model); PyTorch fp64 vs RTL H: NMSE -84.2 dB, 0 LSB; CE start -> done 1775 cycles |
| v25 | 25840 samples, END at cycle 152073, 1.52 ms simulated (16.3 min wall), 1615 MM2S read bursts, 196 S2MM write bursts | 3121 records (BYTE 460, FCS 20 (12 ok), PHYLEN 20, HDR 20, SYNC 40, CSI 2560, END), PKTS 20, FCS_OK 12, UNDERFLOW 0, DROPS 0, pl_ps_irq0 11 -> 00 | records identical to results/bnn_r/r_i2m2_v25; CRC-32 valid on 12/20 MPDUs = RTL fcs_ok on 20/20 packets; ce_xcheck 20/20 PASS; PyTorch fp64 vs RTL H over 20 runs: NMSE median -46.0 dB, worst -37.4 dB (18 dB SNR run), max 7 LSB, snr_hat within 0.03 dB of the model feature, g identical to 4 decimals; CE start -> done 1775 cycles on all 20 runs |

Files per case (results/zcu102/sys_sim/<case>): simulate_sys_<case>.log, sys_records.txt, sys_ce_probe.txt, sys_ce_y_in.txt,
sys_ce_h.txt, ce_xcheck.txt, sys_xcheck.txt, sys_xcheck.json. Compile / elaborate logs: results/zcu102/sys_sim/attempt6.

## Channel estimator resources and latency (results/zcu102/ce_analysis, routed design at 100 MHz)

chan_est_inst: 59442 LUTs (56568 logic, 2320 LUTRAM, 554 SRL), 19407 FFs, 873 DSP48E2, 0 BRAM, 2928 CARRY8, i.e.
21.7 % of the LUTs and 34.6 % of the DSPs of the XCZU9EG, 77 % of the LUTs and 89 % of the DSPs of openofdm_rx.
u_rtl (ce_core_rtl) 56940 LUTs / 18892 FFs / 871 DSPs: 64 PEs 51297 LUTs (780..1273 each, mean 802; g_pe[0] 1273,
g_pe[62], g_pe[63] 873 / 874), 11588 FFs (179..266), 13 DSPs each (832), 28 LUTRAM each (residual RAM); u_snr 2956 LUTs
/ 1317 FFs / 11 DSPs; u_xn 528 / 93 / 12; u_rms 335 / 322; u_win 279 / 400; u_gb65 148 / 9 / 5; u_out 95 / 44 / 5;
own logic of u_rtl (control, parameter ROMs, x ring, bitmap rings) 1627 LUTs (328 LUTRAM, 464 SRL) / 5104 FFs / 1 DSP.
chan_est own logic (capture buffers, H RAM, LS path) 2369 LUTs / 364 FFs / 2 DSPs, noiseEst_inst 137 / 151.
Timing: worst path of the whole design is inside the module, ec_reg[1]_rep__0 -> g_pe[58].u_pe/u_stem/s2_acc0__2 (DSP
A input), slack 1.112 ns, data path 8.45 ns of which 8.25 ns routing (1 LUT level); the 20 worst CE paths are this
control fan-out to the stem DSPs of different PEs (slack 1.11..1.62 ns); no CE <-> rest-of-receiver path among the 60
worst paths; CE minimum period estimate 8.89 ns in this placement. Power (vectorless): chan_est 1.180 W of the 1.498 W of
openofdm_rx (total 5.169 W with PS 2.738 W and static 0.762 W).
Latency (tb_system probes, both cases, 21 runs): core_start -> core_done 1775 cycles = 17.75 us (checker convention
1773), h_valid one cycle later; LS estimate complete in the H RAM at start +130 cycles; network H written at +1712..+1774.
Sample-index timeline per packet (1 sample = 5 cycles = 50 ns): long-preamble detection n, core_start n + 120,
core_done n + 475, HT-SIG header record n + 518, FCS n + 692; core_done is 161 cycles before the HT-LTF burst (about
start + 1936) whose edge tones are written afterwards.


## Run sequence (bare metal or Linux UIO)

1. openofdm_rx registers as above (receiver reset pulse last).
2. Bridge: CTRL = 2 (soft reset), REC_MASK / DRAIN / TAIL_ZEROS if needed.
3. AXI DMA (0xA002_0000): S2MM_DMACR (0x30) = 1, S2MM_DA (0x48) / S2MM_DA_MSB (0x4C) = record buffer,
   S2MM_LENGTH (0x58) = buffer size in bytes (armed before the run, otherwise records back up and are dropped);
   MM2S_DMACR (0x00) = 1, MM2S_SA (0x18) / MM2S_SA_MSB (0x1C) = IQ buffer, MM2S_LENGTH (0x28) = 4 x samples.
   IQ word = (I << 16) | (Q & 0xFFFF), one word per line of the stimulus files (header lines skipped).
4. Bridge CTRL = 1. The run ends with the END record (TLAST); S2MM_DMASR (0x34) bit 1 (idle) is set and
   S2MM_LENGTH then holds the number of bytes received. Flush / invalidate the data cache around both buffers.
5. For the next run: CTRL = 0, CTRL = 2.
