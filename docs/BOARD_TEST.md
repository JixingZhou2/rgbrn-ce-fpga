# Historical PS-free JTAG-to-AXI board test (ZCU102)

The [PS board flow](../5_board/ps/README.md) supplies the final paper's measurements. This page records the optional earlier platform and its own results.

How the full channel-first receiver was driven on a real ZCU102 **without the
Zynq PS**, and what the resulting build and runs show. The method is documented
so that the platform can be rebuilt and re-driven. The harness, case lists, golden
record streams, recorded campaign data and analysis are shipped in
[`5_board/`](../5_board/); the IQ cohort is a release asset (15.0 MB). The bitstreams are **not distributed**
because they embed AMD IP ([`NOTICE.md`](../NOTICE.md), section 4); their names and hashes are recorded in
[`5_board/bitstreams/ASSETS.md`](../5_board/bitstreams/ASSETS.md). Console, `hw_server` and Vivado logs are not shipped (see section 9).

**Provenance.** Everything below is taken from the board sessions of 2026-11-21 (platform bring-up,
reference cases, PER campaign), 2026-11-24 (six-case CSI read-back, mixed weights) and 2026-11-25
(power measurement); the recorded run data are shipped in [`5_board/`](../5_board/README.md)
and [`6_experiments/`](../6_experiments/README.md), their file-by-file origin is
[`5_board/SOURCES.md`](../5_board/SOURCES.md). No number here was re-measured for
this package; the board-free checks that re-derive them from the shipped records are listed in
[`5_board/README.md`](../5_board/README.md).

---

## 1. Why remove the PS

The 2026-11-20 board session left the PS/DAP path unusable: an AXI AP transaction
error wedged the DAP, `rst -dap` / `rst -srst` / `rst -por` all failed, and the
PL registers stayed in reset because `pl_resetn0` (EMIO GPIO bank 5 bit 31 in
that design) is only released by the FSBL sequence, which a JTAG-only session
never runs. The PL JTAG TAP itself was healthy - bitstream download always
worked.

The PS-free architecture removes the Zynq PS from the block design completely:

* no PS, no DAP, no boot image, no `pl_resetn0` - only the PL JTAG TAP is used;
* IQ input and event-record output live in **on-chip AXI BRAMs**, so no DDR;
* the same AXI DMA + `ofdm_rx_dma_bridge` + full openofdm receiver + channel-first
  CE core (V3 TGn-B weights) as the PS design;
* the clock still comes from the on-board USER SI570 (300 MHz) through the MMCM
  (100 MHz AXI/receiver, 200 MHz CE);
* reset comes from **MMCM locked + a cycle counter** (`psfree_reset`), never from
  the PS.

## 2. Block design

### 2.1 Smoke variant (`-variant smoke`)

```text
user_si570_sysclk (300 MHz differential)
        |
    clk_wiz_0 (MMCM) -- clk_out1 100 MHz --> psfree_reset_100 -> aresetn
        |            -- clk_out2 200 MHz --> psfree_reset_200 -> ce_reset
        |            -- locked -----------> both reset blocks + status
        v
jtag_axi_0 (AXI4 master, 32-bit, BSCANE2/USER1)        [hw_axi over JTAG]
        |
    sc_jtag (SmartConnect, 1 SI x 3 MI)
        +--> iq_ctrl  + iq_mem   AXI BRAM 256 KB, 32-bit  @0x0000_0000
        +--> rec_ctrl + rec_mem  AXI BRAM 256 KB, 64-bit  @0x0004_0000
        +--> psfree_status_0     AXI4-Lite status/scratch @0x0008_0000
```

### 2.2 Full variant (`-variant full`)

```text
jtag_axi_0 (S00) ---+
axi_dma_0 M_AXI_MM2S (S01) ---+--> sc_jtag (3 SI x 6 MI) --> registers / BRAMs
axi_dma_0 M_AXI_S2MM (S02) ---+

M00 -> iq_ctrl / iq_mem       IQ BRAM 256 KB, 32-bit    @0x0000_0000
M01 -> rec_ctrl / rec_mem     record BRAM 256 KB, 64-bit @0x0004_0000
M02 -> openofdm_rx_0          s00_axi                    @0x000A_0000
M03 -> ofdm_rx_dma_bridge_0   s_axi                      @0x0008_0000
M04 -> axi_dma_0              S_AXI_LITE                 @0x0009_0000
M05 -> psfree_status_0        s_axi                      @0x000B_0000

axi_dma_0 M_AXIS_MM2S (32-bit IQ {I16,Q16}) -> bridge s_axis -> openofdm_rx
bridge m_axis (64-bit records) -> axi_dma_0 S_AXIS_S2MM -> record BRAM

clock: clk_out1 100 MHz -> AXI, jtag_axi, DMA, bridge, openofdm_rx s00_axi
       clk_out2 200 MHz -> openofdm_rx ce_clk (channel-first CE core)
reset: psfree_reset_100/aresetn -> interconnect/IP aresetn
       psfree_reset_200/reset  -> openofdm_rx ce_reset (active high)
```

The 32-bit JTAG master to 64-bit DMA record buffer path is why a SmartConnect
with mixed data widths is used; the smoke variant exercises exactly that width
conversion on hardware.

### 2.3 Address map (JTAG AXI 32-bit space)

| Base | Size | Content |
|---|---|---|
| `0x0000_0000` | 256 KB | IQ BRAM, 32-bit words `(I16 << 16) \| Q16`, little endian |
| `0x0004_0000` | 256 KB | record BRAM, 64-bit DMA beats: record `R` at `A` = `R[31:0]`, `A+4` = `R[63:32]` |
| `0x0008_0000` | 64 KB | full: `ofdm_rx_dma_bridge` registers / smoke: `psfree_status` |
| `0x0009_0000` | 64 KB | full: AXI DMA registers |
| `0x000A_0000` | 64 KB | full: `openofdm_rx` registers |
| `0x000B_0000` | 64 KB | full: `psfree_status` |

`psfree_status` ID = `0x5053_4652` ("PSFR"); bridge ID = `0x0FD1_2409`.

### 2.4 Clock and reset

* `clk_wiz_0`: differential SI570 300 MHz -> MMCM -> `clk_out1` 100 MHz,
  `clk_out2` CE_MHZ (200 MHz for the channel-first core), with `locked` used.
* `psfree_reset.v` (two instances): asynchronously asserts while `mmcm_locked` is
  low, then releases synchronously **HOLD_CYCLES = 511** cycles after lock;
  outputs both `aresetn` (AXI) and `reset` (active-high CE).
* `psfree_status.v`: AXI4-Lite diagnostics - `[0]` MMCM locked, `[1]` aresetn,
  `[2]` ce_reset, `[15:8]` synchronised CE counter bits, a 100 MHz free counter, a
  CE-domain counter, RW scratch, a write-transaction counter, and the ID. This is
  how the hardware-manager transactions prove bring-up without a PS.

## 3. Building the bitstream

The build script is
`hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102_jtag.tcl`
(variants `smoke`/`full`, stages `bd`/`prepare`/`synth`/`route`). The one-command wrappers
are `.\run.ps1 build-board-psfree -Weights v3` (equivalently `4_fpga/rebuild_board_psfree.ps1`) for the historical
bitstream and `.\run.ps1 build-board-psfree -Weights mixed` (`4_fpga/rebuild_board_psfree_mixed.ps1`, script
`build_zcu102_jtag_mixed_20261124.tcl`) for the mixed A-F weights; both refuse existing
directories, check the injected MEM images and extract the implementation numbers
(`4_fpga/extract_impl_numbers.py`). The recorded run of the mixed-weight flow (2026-11-24) missed setup timing
(WNS -0.172 ns); a timing-closed implementation of that design and its board run are described in
[`MIXED_WEIGHTS.md`](MIXED_WEIGHTS.md). The raw Tcl call (the wrappers add `-notrace`) is run from
`4_fpga/build/` with full paths, because Vivado writes `vivado.log` and `vivado.jou` into its working
directory and `verify` rejects them in tracked folders:

```powershell
$repo = (Get-Location).Path                      # start in the repository root
$viv  = Join-Path $env:VIVADO 'bin\vivado.bat'   # here VIVADO is the install directory
$env:CF_PYTHON = 'C:\Python312\python.exe'       # Python 3.11+, read by the Tcl script
$hw   = Join-Path $repo 'hardware\openwifi-hw-cf2r2'
$tcl  = Join-Path $hw 'ip\openofdm_rx\board_zcu102\build\build_zcu102_jtag.tcl'
New-Item -ItemType Directory -Force "$repo\4_fpga\build" | Out-Null
Push-Location "$repo\4_fpga\build"

# block-design validation only
& $viv -mode batch -source $tcl -tclargs -stage bd -variant full -weights v3 `
    -project "$hw\channel_first\jt_bd" -out "$hw\results\jt_bd"

# full build: synth + impl + bitstream + .ltx + reports
& $viv -mode batch -source $tcl -tclargs -stage route -variant full -weights v3 `
    -ce-mhz 200 -jobs 4 -project "$hw\channel_first\jt_full" -out "$hw\results\jt_full"
Pop-Location
```

The script refuses to overwrite an existing project or output directory; each
build uses a fresh short project path and a results directory.

**Weights.** The six `bnn_*.mem` images are copied from the V3 TGn-B validation
run into the project's `cf_config/params`, which `cf_board_config.vh` makes the
`CE_PARAM_DIR`. The in-tree `ip/openofdm_rx/verilog/bnn_params` stays v6; the
provenance checker reports `V3_NUMERIC` only for the injected directory, so the
build's parameter injection is checkable independently of the design.

## 4. Resulting bitstream facts

| Artifact / metric | Smoke (`-variant smoke`) | Full (`-variant full`) |
|---|---|---|
| Bitstream | `zcu102_jtag_smoke.bit`, 26,510,915 B | `zcu102_jtag_full.bit`, 26,510,915 B |
| Bitstream SHA-256 | `0E9B53739B0C6224FB5C3D7B3D94C6600E8853E2AB7BFD8CBEF0F0E9A507109E` | `B355228FCE9F7C441D0B2ADFA0916A6A5A4A85B7004B35D5E5BBFCC042AEA8C1` |
| Probes | `.ltx`, SHA-256 `94E904718AAF44B4B1B26AF2E4844BB0F5D2D3ACC40E6A9D3A8A89B8619837DF` | same `.ltx` SHA-256 |
| Routed setup | WNS +3.029 ns, 0 failing endpoints | WNS **+0.096 ns**, TNS 0 |
| Routed hold | WHS +0.010 ns | WHS **+0.010 ns**, THS 0 |
| Clocks | 100 MHz (10 ns), 200 MHz (5 ns), SI570 300 MHz (3.333 ns) | same |
| DRC | no violations | warnings only |
| Resources | - | CLB LUT 217,928 (79.5 %), CLB FF 218,881 (39.9 %), CARRY8 11,179, Block RAM tiles 689.5 / 912 (75.6 %: 146 RAMB36 including both 256 KB AXI BRAMs, 1,087 RAMB18) |
| Power | - | **vectorless estimate** 4.894 W at 29.8 C junction (PL only); the board was also **measured** (INA226 rails over a PS read-out, section 10): PL rails 2.706-3.043 W |
| Parameter readmem | - | 12 readmem messages for the six V3 MEMs, 0 failures, 0 black boxes |

Full-build wall clock: implementation 19:53 -> 22:00, `write_bitstream` 4m27s.

## 5. Driving it from the host: `hw_axi`

No PS, no Vitis, no software application. One Vivado hardware-manager session
performs everything:

```tcl
open_hw_manager
connect_hw_server -url localhost:3121
open_hw_target
current_hw_device [get_hw_devices xczu9_0]          ;# never arm_dap_1
set_property PROGRAM.FILE <bit>  [current_hw_device]
set_property PROBES.FILE  <ltx>  [current_hw_device]
program_hw_devices [current_hw_device]
refresh_hw_device -update_hw_probes false [current_hw_device]

get_hw_axis                       ;# -> hw_axi_1, AXI4_Full
reset_hw_axi [get_hw_axis hw_axi_1]
create_hw_axi_txn wr0 [get_hw_axis hw_axi_1] -type write \
    -address 00000000 -len 256 -data <hex words>
create_hw_axi_txn rd0 [get_hw_axis hw_axi_1] -type read  \
    -address 00040000 -len 256
run_hw_axi [get_hw_axi_txn wr0]
get_property DATA [get_hw_axi_txn rd0]
```

Verified 2025.2 semantics (these differ from older documentation):

* `-len` is the number of **data words**, not bytes; `-size` is deprecated.
* the commands are `get_hw_axis` and `reset_hw_axi`.
* the transaction's `DATA` property is **one concatenated hex string**, 8 hex
  digits per 32-bit beat, in **descending beat order**, while
  `report_hw_axi_txn` lists the same words in ascending bus order. Any consumer
  must normalise both and fail on a word-count or word-value mismatch.
* 256-beat bursts were measured as the maximum and are verified word by word; a
  256 KB BRAM is therefore moved in many transactions, each with
  millisecond-scale JTAG overhead.

### 5.1 Per-case register sequence

Mirrors the PS testbench `board_zcu102/sim/tb_system.sv`:

1. bridge soft reset, `REC_MASK = 0xBE`, `DRAIN = 20000`;
2. `openofdm_rx` constants;
3. DMA S2MM armed first, DMA MM2S second;
4. settle;
5. bridge `CTRL` run;
6. poll bridge `STATUS[4]` (END);
7. poll DMA S2MM idle;
8. read `PKTS` / `FCS_OK` / `RECORDS` / `DROPS` / `S2MM_LENGTH`;
9. read `S2MM_LENGTH/8` 64-bit records from `0x0004_0000`.

For the PER campaign the same sequence runs with `REC_MASK = 0` (END only) and a
4096-byte S2MM buffer, because only the counters and the END record are needed.
The record mask is **type-indexed** (`ev_valid[t] = strobe & r_mask[t]`), so FCS
records need bit 2 (`0x04`), not bit 1 (`0x02`); `0x02` enables BYTE records and
can saturate the S2MM buffer before END drains. That mistake was made, diagnosed
and fixed during the campaign; it is recorded here because it is the one
non-obvious trap in the register sequence.

## 6. Smoke bring-up result (PS-free infrastructure)

12/12 checks PASS with the smoke bitstream, total wall time 32 s including
programming the bitstream from scratch:

| Check | Result |
|---|---|
| program + `hw_axi` discovery | PASS (`hw_axi_1`, AXI4_Full, after one `refresh_hw_device`; `reset_hw_axi` OK) |
| status ID | PASS (`0x50534652` at `0x0008003C`) |
| MMCM/reset bits | PASS (value `0x0000b103`: locked = 1, aresetn = 1, ce_reset = 0) |
| scratch RW | PASS (5 patterns) |
| IQ BRAM 32-bit | PASS (512 words written and read back at `0x0000_0000`) |
| record BRAM 64-bit halves | PASS (128 records, low at `A`, high at `A+4`) |
| record BRAM streams paired | PASS (256 x 64-bit records written as a 32-bit stream and re-paired) |
| 100 MHz counter | PASS (advances between reads) |
| 200 MHz CE counter | PASS (advances) |
| write-transaction counter | PASS (increments on an accepted write) |
| burst limit | PASS (256-beat burst written, read in one transaction, compared word by word) |
| IQ BRAM 4 KB chunked | PASS (1,024 words across chunked bursts) |

This proves, on hardware and with no PS/DAP involvement: the PL JTAG TAP path,
`hw_axi` discovery with the `.ltx`, the SI570 -> MMCM clock tree, the MMCM-locked
counter self-reset in both domains, the SmartConnect (including the 32-bit
master to 64-bit BRAM width conversion) and AXI BRAM read/write.

## 7. Full receiver: reference cases on hardware

Both cases use 16,200 samples / 10 transmitted packets, with the V3 weights and
`REC_MASK = 0xBE`, `DRAIN = 20000`, `TAIL_ZEROS = 0`, `STROBE_DIV = 5`.
Programming the 26.5 MB bitstream takes 23.3-23.4 s per case; a whole case runs
in 28.8 s / 28.6 s.

| Item | `m7_snr22_b000` | `m7_snr20_b000` |
|---|---|---|
| Status | **PASS** | **PASS** |
| `PKTS` / `FCS_OK` | 10 / 8 | 10 / 7 |
| `SAMPLES` / `RECORDS` / `DROPS` / `UNDERFLOW` | 16200 / 2701 / 0 / 0 | 16200 / 2701 / 0 / 0 |
| `S2MM_LENGTH` | 21,608 B | 21,608 B |
| Bridge ID / status ID | `0x0FD12409` / `0x50534652` | same |
| END record | `f0003f4800003f48` | same |
| IQ full readback (16,200 words) | 0 mismatches | 0 mismatches |
| Record-stream SHA-256 | `61FC5EF8...` == golden | `EB44FECA...` == golden |
| Golden comparator | PASS, 18/18 checks, `full_stream_identical` | PASS, 18/18 checks, `full_stream_identical` |

The 2,701-record streams are **byte-identical** to the RTL golden streams: the
JTAG-driven board reproduces the V3 TGn-B receiver/CE behaviour event for event,
including the 1,280 CSI payloads per case (the CE channel estimates) and the FCS
pass/fail pattern (22 dB: failures at packets 3 and 9; 20 dB: failures at 3, 8
and 9). Per-type sequences (timestamp + full payload, in order), per-type counts,
the single last END record and the counters are mandatory; cross-type record
order is an implementation detail of the bridge's round-robin merge and is
reported for information only.

### 7.1 PER campaign

The same platform was then used for the 8-point x 200-packet PER campaign
(1,600 packets, one `hw_axi` session, one bitstream programming). Headline
result: 160/160 batches and 1,600/1,600 packets measured, `UNDERFLOW = 0`,
`DROPS = 0`; all eight points fall inside the C++ behavioural Wilson 95 %
interval and 160/160 overlapping packet pairs agree with the separate RTL
campaign. Per-point numbers and the harness are in
[`5_board/README.md`](../5_board/README.md); the case list, recorded data and analysis
are in [`5_board/per_campaign/`](../5_board/per_campaign/). The CSI read-back was extended
to six cases (3 x MCS7, 3 x MCS3; 7,680 words, 0 mismatches against the RTL receiver),
see [`5_board/ce_coverage/`](../5_board/ce_coverage/).

## 8. Known limitations of the platform

* The block design intentionally keeps `psfree_reset` as a module reference, so
  Vivado reports `CRITICAL WARNING [BD 41-1348]` (reset not from a
  `proc_sys_reset`). That is the point of the architecture: the reset is
  async-assert / sync-release by construction and is proven by the status
  register on hardware.
* One JTAG scan chain is shared by the JTAG-to-AXI master and the auto-inserted
  debug hub; no ILA/VIO was added (that would need a different USER chain).
* Throughput: one `hw_axi` transaction has millisecond-scale JTAG overhead. IQ
  (16,200 words) and 5,402 record words per case are moved in 256-beat bursts.
* The board is a single shared resource; after the runs the PL holds the full
  PS-free bitstream and `hw_server` is stopped.
* The platform exercises the PL only. It says nothing about the PS, the boot
  image, DDR or the PS/DAP path that it replaces.

## 9. Reproducing the platform

The harness, the case lists, the golden record streams and the recorded results are shipped
([`5_board/`](../5_board/)); the IQ cohort is a release asset, the bitstreams are not distributed. To re-run the
platform you need:

1. a ZCU102, a JTAG cable and Vivado 2025.2 (with the Viterbi IP licence for the full
   receiver build); set `$env:VIVADO` and optionally `$env:RGBRN_JTAG_SERIAL`;
2. a bitstream: your own build (`.\run.ps1 build-board-psfree -Weights v3 -Run`) with the six V3 `bnn_*.mem` images
   (`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3`; check the injected directory with
   `python -B 5_board/golden/provenance_check.py --check-params-dir <dir>`, expected
   `V3_NUMERIC`), placed in `5_board/bitstreams/` or passed to the driver. A rebuild is functionally equivalent but not
   byte-identical to the recorded file (`5_board/bitstreams/ASSETS.md`: name, size, SHA-256). `run_per_campaign.py`
   and the paired-PER driver require the recorded SHA-256 of the bitstream file by default; with your own build pass
   `--expect-bit-sha256 <hash of your file>` (the case list keeps the recorded hash). `run_ce_coverage.py` requires
   no particular hash: its summary names the bitstream file used and that file's SHA-256, and keeps the hash of the
   historical bitstream in `expected_bit_sha256`;
3. for the PER drivers, the IQ cohort `iq_cohort_8x200` extracted to
   `5_board/per_campaign/iq_cohort/` (the case list binds every stimulus by SHA-256); the CSI
   cases and the two reference cases need no download, their stimuli are in
   `5_board/ce_coverage/stimuli/`;
4. the RTL golden record streams for the comparator: shipped in `5_board/golden/`;
5. the shared `hwaxi_lib.tcl` and the `board_case` / `hwaxi_run` Python modules: shipped in
   `5_board/harness/`.

Board-free checks of everything above (`self_test.py`, `tcl_check.py`, the comparators and
the `--dry` / `--prepare-only` modes of the drivers) are listed in
[`5_board/README.md`](../5_board/README.md); none of them starts Vivado or opens the hardware.

## 10. What this document does not claim

* **The 4.894 W figure in section 4 is a Vivado vectorless estimate** (PL only, 29.8 C
  junction temperature as a tool assumption). Power was separately **measured** on the
  board: the INA226 monitors of the PL rails (VCCINT, VCCBRAM, VCCAUX, VCC1V2, VCC3V3)
  and of three PS rails were read by a bare-metal program on the PS controller over JTAG
  while the PL ran this bitstream. PL rails 3.043 W configured idle, 2.768 W as the mean
  over the 1,600-packet run (160 batches, including its start-up; packets stream 0.2 % of
  it), 2.706 W idle after it; PS rails 1.44 W; eight monitored
  rails 4.483 W / 4.210 W (`sc_power_measurement.json`, summarised in
  [`5_board/README.md`](../5_board/README.md), data and limits in `6_experiments/power`).
  The measurement covers the monitored regulator-output rails of the whole test platform
  (the 12 V input and the transceiver rails are not monitored) and is not an
  activity-resolved packet-streaming power; the PS is used only for this read-out.
* **No gate-level PER campaign.** The PER evidence is the board measurement of
  section 7.1 plus behavioural RTL simulation; no post-synthesis or post-route
  netlist PER campaign was run.
* **No claim about other bitstreams.** The numbers belong to the exact bitstream
  SHA-256 in section 4, at 100 MHz RX / 200 MHz CE, with the V3 weights.
* **No claim that the record stream proves the PS path.** The PS-based design was
  not driven in this campaign.
