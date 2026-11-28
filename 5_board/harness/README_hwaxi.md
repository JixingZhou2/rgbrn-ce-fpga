# JTAG-to-AXI board harness -- PS-free ZCU102 design (Vivado 2025.2)

Harness for the PS-free test architecture of **openwifi-hw-cf2r2**: the Zynq
UltraScale+ PS is replaced by a Vivado **JTAG-to-AXI master** (jtag_axi) plus
two AXI BRAMs (IQ input buffer, event-record output buffer).  The AXI DMA,
ofdm_rx_dma_bridge, the openofdm receiver and the channel-first CE core
(V3 TGn-B weights) are driven entirely over JTAG with create_hw_axi_txn.

This file is the API-level reference of the harness in `5_board/harness/` (what the Tcl layer does, the
verified Vivado 2025.2 `hw_axi` semantics, JSON schemas, robustness rules).  The campaign view
(PER, CE, power) is in [`../README.md`](../README.md); the PER/paired drivers are described in
[`README.md`](README.md).  The "runs/", "logs/" and "evidence" paths quoted in sections 4 and 8 refer to
run directories of the 2026-11-21 bring-up session; they are not shipped (run products are never
tracked), only their results are summarised here and in [`../../docs/BOARD_TEST.md`](../../docs/BOARD_TEST.md).

* Board: ZCU102, JTAG chain Digilent cable (serial in `$RGBRN_JTAG_SERIAL`, empty = first cable) -> xczu9_0 + arm_dap_1
  (the harness selects xczu9_0 and refuses to touch arm_dap_1).
* The **board is a single shared resource**: run the harness only when nobody else uses the cable.
  "-dry 1" never touches the board and is safe anytime.
* Expected bitstreams:
  * smoke: `5_board/bitstreams/zcu102_jtag_smoke.bit (+ .ltx, own build)`
  * full : `5_board/bitstreams/zcu102_jtag_full.bit (+ .ltx, own build)`

---

## 1. Files

| file | purpose |
|---|---|
| `hwaxi_lib.tcl` | reusable Tcl library: hardware-manager bring-up (open manager, connect `localhost:3121`, open target, select `xczu9_0`, program `.bit``+``.ltx`, `refresh_hw_device`, `get_hw_axis`, `reset_hw_axi`), single/burst 32-bit read/write with 256-beat chunking, poll helpers, records-file writer, mini JSON reader/writer, result-JSON emitter, `RESULT_JSON:` line |
| `smoke_check.tcl` | smoke-design self test: status ID/lock/reset/scratch, IQ BRAM 32-bit and REC BRAM 64-bit write+readback (>= 1 KB each, both halves), 100 MHz / 200 MHz counter liveness, write counter, burst-length probe, chunked 4 KB test. Prints `CHECK <id> PASS/FAIL`. |
| `board_case_hwaxi.tcl` | full-design case runner driven by a resolved job JSON: IQ words -> IQ BRAM, replay the `tb_system.sv` register sequence, settle, run, poll END + DMA idle, read counters and `S2MM_LENGTH`, read the record BRAM, write the 16-hex-digits-per-line records file, print `RESULT_JSON`. |
| `board_case.py` | Python driver: parses a user case JSON + board_stim-style stimulus (`I Q` per line -> `(I16<<16)|Q16`), writes the IQ hex file and the resolved job JSON, runs the Tcl in batch Vivado with a **hard timeout**, validates the records file, writes `board_result.json`. |
| `smoke_check.py` | Python wrapper for `smoke_check.tcl` with hard timeout and `smoke_result.json`. |
| `hwaxi_run.py` | shared runner: builds a `.bat` launcher, runs batch Vivado with a hard timeout, kills the process tree on timeout (`taskkill /F /T`), parses `RESULT_JSON:` and `CHECK` lines.  No board access itself. |
| `self_test.py` | board-free self test (86 checks in the shipped version; no hardware, no Vivado): stimulus parsing/IQ packing/register sequence/job build/records validation, expectation checks, comparator golden-vs-golden, both full cases prepared end to end, `board_case.py --no-run`, launcher+timeout+parser tests, and a full `-dry 1` execution of both Tcl scripts in Python's embedded Tcl 8.6. |
| `probe_txn_format.tcl` | diagnostic: dumps the raw `DATA` property, `list_property` and `report_hw_axi_txn` format of read transactions for `-len 1/2/4/8` (read-only; does not program the device). Used to verify the multi-beat DATA format on hardware. |
| `cases/` | full-design case JSONs (`m7_snr22_b000.json`, `m7_snr20_b000.json`) with expectations and comparator wiring. |
| `api_help/` | the scripts that print the Vivado 2025.2 `help` output behind the API section below (the captured text is not distributed). |
| `tcl_check.py` | board-free Tcl checks: every `.tcl` below `5_board/` must be a complete script that byte-compiles, and `board_per_batch.tcl`, `board_case_hwaxi.tcl`, `smoke_check.tcl` are executed with `-dry 1` in Python's embedded Tcl 8.6 (no Vivado). |
| `board_per_batch.tcl`, `run_per_campaign.py`, `run_paired_per.py` | the PER campaign and paired-packet drivers, see [`README.md`](README.md). |
| *(run products)* | job JSONs, IQ word files, records, result JSONs and logs are written to `<repo>/work/board_runs/` (git-ignored), never next to the sources. |

Tcl entry points take only `-key value` pairs (from Vivado `-tclargs`); the
Python wrappers build those command lines for you.

---

## 2. Verified Vivado 2025.2 hw_axi Tcl API

Captured with batch Vivado 2025.2 (tool version `2025.2`, embedded Tcl
`8.6.13`) using `api_help/help_hwaxi.tcl`, `help2_hwaxi.tcl` and `help3_hwaxi.tcl`;
each writes a text file (`hwaxi_help.txt`, `hwaxi_help2.txt`, `hwaxi_help3.txt`)
that is AMD documentation text and is not distributed here: run the scripts on your
installation to obtain it.  **No hardware was connected for these captures** (only
`open_hw_manager`, which loads the commands in-process).

### 2.1 Hardware-manager commands load with `open_hw_manager`

In batch mode `help create_hw_axi_txn` returns *"No topics matched"* until
`open_hw_manager` has been called (output of `help_hwaxi.tcl`), then all
hardware commands and their help topics are available
(output of `help2_hwaxi.tcl`).  The harness therefore calls
`open_hw_manager` before using any hardware command.

### 2.2 create_hw_axi_txn

```
create_hw_axi_txn  [-address <arg>] [-data <arg>] [-size <arg>] -type <arg>
                   [-len <arg>] [-burst <arg>] [-cache <arg>] [-id <arg>]
                   [-force] [-quiet] [-verbose] <name> <hw_axi>
```
* `-type` is the only required option: `READ` or `WRITE` (lower case accepted).
* `-len` = **number of data words**, default 1 (NOT bytes).  AXI4 limits a burst
  to 256 beats; the harness chunks every transfer at `-max-beats` (default 256).
* `-data` = hex data words for WRITE, e.g. `-data {11112222 33334444}` for
  `-len 2`.
* **`-size` is deprecated in 2025.2**: the help says *"Deprecated.  Data word
  size in bits.  This is now automatically set based on the IP core
  properties."*  The harness **does not pass `-size`**; the JTAG-to-AXI core is
  configured as 32-bit (`CONFIG.M_AXI_DATA_WIDTH {32}` in
  `build_zcu102_jtag.tcl`), so every data word is one 32-bit AXI beat and a
  burst of `-len N` transfers `4*N` bytes.  (The older advice "use `-size 4`" is
  wrong for this Vivado version: `-size` is in bits and ignored.)
* `-force` overwrites an existing transaction of the same name, so the harness
  reuses two transaction names (`hwaxi_rd`, `hwaxi_wr`) for every burst.
* `-address` is a hex string without an `0x` prefix in the help examples;
  the harness uses `format %08x` (`-address 00080000`).

### 2.3 run_hw_axi / status

```
run_hw_axi  [-queue] [-quiet] [-verbose] <hw_axi_txns>...
```
* Runs the transaction(s) and blocks until they complete.  `-queue` can queue up
  to 16 read + 16 write transactions for lower overhead; the harness runs one
  burst at a time for deterministic logging and error handling.
* Transaction result properties are `STATUS.RRESP`, `STATUS.BRESP`,
  `STATUS.AXI_READ_BUSY/DONE`, `STATUS.AXI_WRITE_BUSY/DONE` (documented in
  the `reset_hw_axi` help).  The harness reads them defensively with `catch` and
  fails on `SLVERR``/``DECERR``/``TIMEOUT``/``ERROR` values (the properties are
  reported in the log the first time).
* **Read data retrieval (verified on hardware 2026-11-21)**: the transaction
  object's **`DATA` property** (`get_property DATA <txn>`) is the read data.
  For `-len N` it returns **one concatenated hex string, 8 hex digits per
  32-bit beat, in DESCENDING beat order** (last beat first).  Hardware probe
  (`probe_txn_format.tcl`, IQ BRAM words 0..3 = `{11111111 22222222 33333333
  44444444}`, read `-len 4` at address 0):
  ```
  get_property DATA        -> "44444444333333332222222211111111"   (32 chars)
  -len 2                   -> "2222222211111111"
  -len 8                   -> "88888888...11111111"                (64 chars)
  -len 1                   -> "11111111"
  list_property <txn>      -> CLASS CMD.ADDR CMD.BURST CMD.CACHE CMD.ID
                              CMD.LEN CMD.SIZE DATA HW_AXI NAME TYPE
  report_hw_axi_txn        -> "       0  11111111 22222222 33333333 44444444"
                              (address column then ASCENDING bus order)
  ```
  `CMD.SIZE=32`, `CMD.LEN` = beats, `CMD.BURST=INCR`.  `hwaxi_lib.tcl`
  (`_prop_words`) strips the blob, splits it into 8-hex-digit beats and
  reverses it to bus order; if the property instead arrives as a list of words
  it is used as-is.  Fallback is `report_hw_axi_txn`, parsed as address column +
  ascending words.  Both the property names found on the first transaction and
  the raw report are written to the run log.  A read that does not return
  exactly the expected number of words is an explicit error; every bulk check
  compares **all** words (any mismatch fails the check).
* A read that returns fewer words than requested is an explicit error
  (`short read at address 0x...: expected N words, got M`) - never silently
  truncated.

### 2.4 Other commands used (full help text: run `api_help/help2_hwaxi.tcl`)

```
open_hw_manager [-quiet] [-verbose]
connect_hw_server [-url <arg>] [-cs_url <arg>] [-quiet] [-verbose]      ; default localhost:3121
open_hw_target [-jtag_mode <arg>] [-xvc_url <arg>] [-auto_calibrate] [-quiet] [-verbose] [<hw_target>]
get_hw_targets / current_hw_target / get_hw_devices / current_hw_device
program_hw_devices [-mpsoc_reset <arg>] [-skip_reset] [-disable_eos_check] ... [<hw_device>]
refresh_hw_device [-update_hw_probes <arg>] [-disable_done_check] [-force_poll] ... [<hw_device>]
get_hw_axis [-of_objects <args>] [-regexp] [-nocase] [-filter <arg>] [-quiet] [-verbose] [<patterns>]
get_hw_axi_txns [-of_objects <args>] ... [<patterns>]
reset_hw_axi [-quiet] [-verbose] [<hw_axis>...]
delete_hw_axi_txn [-quiet] [-verbose] <hw_axi_txns>...
report_hw_axi_txn [-w <arg>] [-t <arg>] [-quiet] [-verbose] <hw_axi_txns>...
```
* There is **no `get_hw_axes` and no `reset_hw_axis` command** in 2025.2
  (`info commands hw_axi*` lists only `create_hw_axi_txn delete_hw_axi_txn
  get_hw_axi_txns get_hw_axis refresh_hw_axi report_hw_axi_txn reset_hw_axi
  run_hw_axi`).  Use `get_hw_axis` (plural objects) and `reset_hw_axi`.
* `hw_device` writable properties: `PROGRAM.FILE`, `PROBES.FILE`,
  `PROGRAM.OPTIONS`, ... (from `list_property -class hw_device`).
  `hw_target` properties: `DEVICE_COUNT HW_JTAG IS_OPENED IS_STAPL NAME TID`.
* `reset_hw_axi` is required before starting a new transaction sequence
  (documented in `report_hw_axi_txn` help); the harness calls it after
  programming and after a failed burst-length probe.
* `report_hw_axi_txn` defaults: `-t x4` (4-byte hex), `-w 8` bytes per line.

### 2.5 Read/Write width and burst limits

* JTAG-to-AXI master: `M_AXI_DATA_WIDTH = 32`, `M_AXI_ADDR_WIDTH = 32`,
  `M_AXI_ID_WIDTH = 1` (from `build_zcu102_jtag.tcl`), so one data word is one
  32-bit beat.
* AXI4 maximum burst = 256 beats.  `-len` is limited to 256 by the harness
  (`-max-beats`); larger transfers are chunked and short reads are errors.
* The harness probes the largest working single-transaction read burst on the
  smoke design (256/128/64/.../1) and records it as `max_burst_beats` in
  `smoke_result.json`.

---

## 3. Board flow actually executed

```
open_hw_manager
connect_hw_server -url localhost:3121
get_hw_targets                                  ; filtered by -cable / -target
current_hw_target <target>; open_hw_target
get_hw_devices                                  ; log every device + PART + IDCODE
current_hw_device <xczu9_0>                     ; PART xczu9*, NEVER arm_dap_*
set_property PROGRAM.FILE  <bit> [current_hw_device]
set_property PROBES.FILE   <ltx> [current_hw_device]        ; if the .ltx exists
program_hw_devices [current_hw_device]
refresh_hw_device -update_hw_probes false [current_hw_device]
get_hw_axis                                     ; each hw_axi logged (NAME, PROTOCOL)
reset_hw_axi  <hw_axi>
create_hw_axi_txn -force -type read|write -address <hex> -len <words> [-data <hex...>] hwaxi_rd|hwaxi_wr <hw_axi>
run_hw_axi <txn>
get_property DATA <txn>                         ; read data (report_hw_axi_txn fallback)
close_hw_target; disconnect_hw_server
```

`arm_dap_1` is logged but never selected, and the code refuses to run if the
selected device name matches `arm_dap*`.

### Address map (jtag_axi 32-bit space)

| base | size | content |
|---|---|---|
| `0x0000_0000` | 256 KB | IQ BRAM, 32-bit words `(I16<<16)|Q16`, little endian |
| `0x0004_0000` | 256 KB | record BRAM, 64-bit DMA beats: record R at A = word A (R[31:0]) then word A+4 (R[63:32]) |
| `0x0008_0000` | 64 KB | full: ofdm_rx_dma_bridge regs / **smoke: psfree_status** at +0x00..+0x3C |
| `0x0009_0000` | 64 KB | full: AXI DMA regs (+0x00 MM2S_DMACR, +0x04 MM2S_DMASR, +0x18 MM2S_SA, +0x1C MM2S_SA_MSB, +0x28 MM2S_LENGTH, +0x30 S2MM_DMACR, +0x34 S2MM_DMASR, +0x48 S2MM_DA, +0x4C S2MM_DA_MSB, +0x58 S2MM_LENGTH) |
| `0x000A_0000` | 64 KB | full: openofdm_rx regs (+0x00 start, +0x04, +0x08, +0x0C, +0x10, +0x14, +0x48, +0x7C git rev) |
| `0x000B_0000` | 64 KB | full: psfree_status (+0x00 lock/aresetn/ce_reset, +0x04 100 MHz counter, +0x08 CE counter, +0x0C scratch, +0x10 write counter, +0x3C ID 0x50534652) |

`psfree_status` ID = `0x5053_4652` ("PSFR"); bridge ID = `0x0FD1_2409`.

### Register sequence for a full case (exact order and constants of tb_system.sv:362-393)

`board_case.py` writes exactly this order (RX block, then bridge, then DMA S2MM,
then DMA MM2S) with the tb_system.sv line numbers recorded next to each value:

```
# openofdm_rx configuration = dot11_tb constants           tb_system.sv:362-370
rx +0x04 = 0x00000001   slv_reg1: bit0 force_ht_smoothing=1    :363
rx +0x08 = 0x00400000   slv_reg2: dc_running_sum_th[23:16]=0x40 :364
rx +0x0C = 100                                               :365
rx +0x10 = 0x06A4E001                                        :366
rx +0x14 = 0x00000304                                        :367
rx +0x48 = 22                                                :368
rx +0x00 = 1, then 0                                         :369,370
# bridge: soft reset, records all but EQ, configurable drain    :372-375
bridge +0x00 = 0x00000002
bridge +0x18 = 0x000000BE
bridge +0x1C = 20000 (= TB_DRAIN_CYCLES default)
# AXI DMA: S2MM armed first                                     :377-381
DMA S2MM: +0x30 = 0x00001001, +0x48 = rec_base (0x00040000),
          +0x4C = 0, +0x58 = rec_bytes (0x00040000)
# then MM2S                                                     :382-385
DMA MM2S: +0x00 = 0x00001001, +0x18 = iq_base (0x00000000),
          +0x1C = 0, +0x28 = 4 * samples
settle >= 2 ms (default 5 ms), then bridge +0x00 = 0x00000001 (run)
poll bridge +0x04 until bit4 (END), then DMA +0x34 until (v & 0x1002) == 0x1002
read bridge +0x00/0x04/0x24/0x28/0x2C/0x30/0x34/0x38/0x3C, DMA +0x04/0x34/0x58
S2MM_LENGTH -> record bytes; records = bytes/8, read from 0x00040000
```

**Do not "optimize" the two openofdm_rx writes**: `+0x04` is slv_reg1 (bit0
force_ht_smoothing must be 1; writing `0x00400000` there sets bit22 only,
i.e. turns smoothing off and legitimately changes PER/CSI vs the golden RTL
run), while `+0x08` is the separate slv_reg2 that gets `0x00400000`.  A
regression test in `self_test.py` asserts both values and the tb_system order,
and an obsolete `overrides.rx_config.cfgfreq` key is rejected with a clear
error.

The whole sequence can still be overridden with a
`"sequence": [{ "addr": "...", "value": "..." }]` block in the case file.

### Records file format

One 64-bit record per line, 16 lowercase hex digits, in DMA order - the same
format as `board_zcu102/sim/sys_records.txt` (`tb_system.sv` writes
`%016h` lines).  The last record is the bridge END record
`{4'hf,4'h0,samples[23:0],samples}`: bits 63:56 = `0xF0`,
bits 55:32 = `samples & 0xFFFFFF`, bits 31:0 = `samples`.

---

## 4. Usage

### 4.1 Dry run (no board, safe anytime)

```
python self_test.py                       # 86 board-free checks, no Vivado
python tcl_check.py                       # Tcl syntax + embedded-Tcl -dry 1 of all three scripts
python board_case.py --case cases\m7_snr22_b000.json --no-run   # prepare job + IQ words only
python smoke_check.py --dry               # batch-Vivado dry run (starts Vivado, never opens hardware)
```
Or call the Tcl directly:
```
vivado.bat -mode batch -nolog -nojournal -notrace -source smoke_check.tcl -tclargs -dry 1 -bit dummy.bit -ltx dummy.ltx -outdir runs\dry\smoke -name smoke_dry
```

### 4.2 Smoke check on the smoke bitstream (board must be free)

```
python smoke_check.py --bit 5_board\bitstreams\zcu102_jtag_smoke.bit --ltx 5_board\bitstreams\zcu102_jtag_smoke.ltx --name smoke_run1
```
Prints one `CHECK <id> PASS|FAIL ...` line per check and writes
`<repo>/work/board_runs/<name>/smoke_result.json`.  Exit codes: 0 PASS, 1 FAIL/ERROR,
2 TIMEOUT, 3 DRY_RUN.

### 4.3 Full-design case

```
python board_case.py --case my_case.json --timeout-s 1800
```
Case JSON example (`my_case.json`; relative paths resolve against the case file
directory, then the repository root, then this harness directory):

```
    {
      "schema": "board.case/1",
      "name": "case1",
      "stimulus": "board_stim.txt",
      "max_samples": 32768,
      "bit": "5_board/bitstreams/zcu102_jtag_full.bit",
      "ltx": "5_board/bitstreams/zcu102_jtag_full.ltx",
      "timeout_s": 1800,
      "addresses": { "iq_base": "0x00000000", "rec_base": "0x00040000" },
      "rec_bytes": 262144,
      "settle_ms": 5,
      "end_timeout_ms": 120000,
      "dma_timeout_ms": 120000,
      "poll_interval_ms": 20,
      "verify_iq_words": 16,
      "end_record_check": 1,
      "overrides": { "drain_cycles": 20000, "rec_mask": 190 },
      "sequence": [],
      "read_regs": []
    }
```

Stimulus: same file the RTL simulation uses (`board_zcu102/sim/board_stim.txt`
format): each accepted line has two decimal integers `I Q` (int16).  The parser
matches `tb_system.sv` `$sscanf(line,"%d %d %d")` semantics exactly (a line with
a third integer is skipped, trailing non-integer junk is ignored).  Word =
`(I16 << 16) | Q16`.  The IQ BRAM holds at most 65536 samples.

Outputs in the run directory:

| file | content |
|---|---|
| `<name>_iq_words.hex` | IQ words written to the BRAM (8 hex digits/line) |
| `<name>_job.json` | resolved job passed to the Tcl runner |
| `<name>_records.txt` | records read from the record BRAM (16 hex digits/line) |
| `<name>_hwaxi.log` | Tcl-side log of every hardware operation |
| `<name>_result.json` | Tcl `RESULT_JSON` (raw hardware facts) |
| `<name>_vivado.log` | full batch Vivado console |
| `board_result.json` | combined result of the case (schema below) |

Direct Tcl invocation of the case runner (useful for debugging a prepared job):

```
vivado.bat -mode batch -nolog -nojournal -notrace -source board_case_hwaxi.tcl -tclargs -case runs\case1\case1_job.json -outdir runs\case1 -name case1 -bit ... -ltx ... -dry 1
```

Add `-no-program 1` to reuse the PL configuration already loaded (skips
`program_hw_devices` and only refreshes the device).

### 4.4 Self test

```
python self_test.py
```
86 checks, exit 0 on success: stimulus parser vs `tb_system.sv` semantics, IQ
packing, default register sequence, job JSON, records validation, expectation
checks, golden-comparator integration (golden vs golden), both full-case JSONs
prepared end to end, launcher and hard-timeout kill, `RESULT_JSON` parsing, and
a full `-dry 1` run of both Tcl scripts in Python's embedded Tcl 8.6 (no
Vivado, no board).

### 4.5 Full-design cases (ready to run, `cases/`)

Two full-design cases are prepared (16200 samples / 10 packets / 2701 records /
S2MM_LENGTH 21608 each):

| case file | stimulus (sha256 verified) | expected |
|---|---|---|
| `cases/m7_snr22_b000.json` | `5_board/ce_coverage/stimuli/m7_snr22_b000.txt` (`62dae1f5...`) | PKTS=10 FCS_OK=8 |
| `cases/m7_snr20_b000.json` | `5_board/ce_coverage/stimuli/m7_snr20_b000.txt` (`d09555b3...`) | PKTS=10 FCS_OK=7 |

Both: samples=16200, records=2701, S2MM_LENGTH=21608, DROPS=0, UNDERFLOW=0.
Run with the full-design bitstream:

```
python board_case.py --case cases\m7_snr22_b000.json
python board_case.py --case cases\m7_snr20_b000.json
```

What the runner does for a full case:

1. programs the full `.bit` (+`.ltx`), selects `xczu9_0`, `get_hw_axis`, `reset_hw_axi`;
2. writes the 16200 IQ words (64 bursts of 256 beats) and then **verifies the
   whole IQ buffer by reading all 16200 words back and comparing against the
   generated IQ hex file** (`verify_iq_full: 1`; a first-16 + last-16 mode is
   available with `verify_iq_full: 0`).  Any mismatch fails the case;
3. replays the register sequence, settles >= 2 ms, starts the run;
4. polls bridge STATUS bit 4 (END) and DMA `(v & 0x1002) == 0x1002`;
5. reads all counters/registers, `S2MM_LENGTH`, then 2701 records from the
   record BRAM and writes the 16-hex-digit records file;
6. evaluates the case `expect` block against the hardware facts and records the
   results as `CHECK expect_<name> PASS/FAIL` in `board_result.json`;
7. runs the **golden comparator** `5_board/golden/compare_records.py`
   and records its verdict/json under `"comparator"` in `board_result.json`
   (overall case status is FAIL if the comparator fails; `--no-compare` skips it);
8. records per-phase timings (`"timings"`: program, IQ write, IQ verify,
   register sequence, END wait, DMA wait, records read, Tcl total, Vivado wall),
   the burst length used (`"burst_len_words"`) and the IQ verification facts
   (`"iq_verify"`).

Comparator can also be invoked by hand (exit 0 PASS / 1 FAIL / 2 input error):

```
python 5_board\golden\compare_records.py --case m7_snr22_b000 --board runs\<name>\<name>_records.txt --samples-written 16200 --drops 0 --underflow 0 --json runs\<name>\compare_result.json
```

---

## 5. JSON schemas

### hwaxi.result/1 (printed by the Tcl scripts, one line `RESULT_JSON: {...}`)

```
    {
      "schema": "hwaxi.result/1", "script": "smoke_check|board_case",
      "name": "...", "vivado": "2025.2", "tcl": "8.6.13",
      "started": "YYYY-MM-DDTHH:MM:SS", "dry": 0|1, "url": "localhost:3121",
      "max_burst_beats": 256, "status": "PASS|FAIL|ERROR|DRY_RUN", "error": "",
      "elapsed_s": 1.234,
      "checks": [ {"id":"status_id","status":"PASS","detail":"..."} , ... ],
      ... script-specific: target, device, device_part, device_idcode, hw_axi,
          bit, ltx, iq_base, rec_base, status_base, status_id, sys_counter_first,
          rec_records_pairs_checked, sample_count, end_status, dma_status,
          s2mm_length, records, records_file, reg_<name>, regs,
          burst_len_words, verify_iq_full, iq_verify_mode, iq_verify_words,
          iq_verify_head_words, iq_verify_tail_words, iq_verify_mismatches,
          iq_verify_ok, iq_write_bytes, iq_write_ms, iq_verify_ms, program_ms,
          reg_writes_ms, settle_ms, end_wait_ms, dma_wait_ms, records_read_ms,
          burst_probe (list of {len, ok, ms, note}), ...
    }
```

### board.result/1 (board_result.json)

```
    {
      "schema": "board.result/1", "name": "...", "status": "PASS|FAIL|ERROR|TIMEOUT|DRY_RUN|PREPARED",
      "mode": "hardware|dry|prepare", "started": "...", "finished": "...", "elapsed_s": 12.3,
      "case_file": "...", "job_file": "...", "outdir": "...",
      "stimulus": "...", "stimulus_sha256": "...", "samples": 32768, "iq_bytes": 131072,
      "iq_words_file": "...", "iq_words_sha256": "...",
      "bit": "...", "bit_exists": true, "bit_bytes": 12345678,
      "ltx": "...", "ltx_exists": true,
      "records_file": "...",
      "vivado": {"vivado": "...", "launcher": "...", "log": "...", "exit_code": 0,
                 "timed_out": false, "elapsed_s": 300.0, "timeout_s": 1800.0},
      "tcl_result": { ...hwaxi.result/1... },
      "checks": [ ...CHECK lines... ],
      "records": {"file": "...", "exists": true, "count": 4096, "sha256": "...",
                  "first": ["...x8"], "last": "f0000000....", "end_record_ok": true, "error": ""},
      "expected": {"samples":16200,"pkts":10,"fcs_ok":8,"drops":0,"underflow":0,"records":2701,"s2mm_length":21608},
      "burst_len_words": 256, "verify_iq_full": 1,
      "iq_verify": {"mode":"full","words_checked":16200,"head_words":null,
                    "tail_words":null,"mismatches":0,"ok":1,"ms":180},
      "timings": {"program_ms":...,"iq_write_ms":...,"iq_verify_ms":...,"reg_writes_ms":...,
                  "settle_ms":5,"end_wait_ms":...,"dma_wait_ms":...,"records_read_ms":...,
                  "tcl_elapsed_s":...,"vivado_wall_s":...},
      "comparator": {"enabled":true,"case":"m7_snr22_b000","script":"...compare_records.py",
                     "command":[...],"exit_code":0,"verdict":"PASS","json":"...compare_result.json",
                     "stdout_tail":"...","error":""},
      "error": ""
    }
```

`smoke_result.json` (`smoke.result/1`) is the same shape for the smoke check
without the case/stimulus/records fields.

Exit codes: 0 PASS, 1 FAIL/ERROR, 2 TIMEOUT, 3 DRY_RUN/PREPARED.

---

## 6. Robustness

* **Hard timeout everywhere.**  No Python code ever calls Vivado directly: it
  writes a `.bat` launcher, starts it with `subprocess.Popen`, waits with a
  wall-clock timeout and on expiry runs `taskkill /F /T /PID` so Vivado (and its
  hw_server client process) is killed.  A hung AXI transaction therefore ends
  as `RESULT: TIMEOUT` (exit 2), never as an infinite hang.
* **Every hardware step is wrapped** in the Tcl scripts; a failed check is
  recorded as `FAIL` with the exact error and does not abort the remaining
  checks (except fatal bring-up errors: those become `ERROR`).
* **Always one `RESULT_JSON` line** (stdout + `<name>_result.json`) even on
  errors; the Python drivers use the last such line in the log.
* **Missing/short read data is an explicit error** (expected vs actual word
  count), and `SLVERR``/``DECERR``/timeout transaction status properties are
  checked with `catch`.
* **Logs**: complete Vivado console is redirected to `<name>_vivado.log`; the
  Tcl-side per-operation log is `<name>_hwaxi.log`; every generated launcher/job
  is kept in the run directory for reproducibility.
* **No hardware access in `-dry 1`**: the library short-circuits before
  `open_hw_manager`; only pure Tcl logic and the job/stimulus validation run.
* The harness only ever selects the `xczu9*` PL device and refuses `arm_dap*`.

---

## 7. Known limits / notes

* **JTAG throughput** is the bottleneck (a few MB/s at best): 128 KB of IQ
  words and a 256 KB record buffer need hundreds of 256-beat transactions.
  The full-design case with 32768 samples should take tens of seconds of AXI
  traffic, plus ~10-20 s of Vivado startup/programming.  Use `--timeout-s`
  generously (default 1800 s); the harness logs per-burst progress every
  16 bursts.
* IQ BRAM capacity limits a case to 65536 samples; the record buffer to 32768
  records (`rec_bytes` default 262144 = 256 KB).  The AXI DMA
  `C_SG_LENGTH_WIDTH=26` limits a single MM2S length to 67108863 bytes.
* Counter liveness is checked with short busy-wait delays (ms), not with an
  event loop: `after``/``vwait` are avoided so the scripts also work in batch
  mode.  The CE counter read is a non-atomic 2-FF sync of a 200 MHz counter, so
  the check only requires low16/toggle to change between two reads.
* Burst limit: `-len` <= 256 (AXI4).  The smoke test probes 256 first and falls
  back to smaller lengths, reporting the usable value; on the smoke design the
  measured table is 256:OK (11 ms).
* Full-case runtime estimate: 16200 IQ words = 64 write bursts + 64 IQ-verify
  read bursts of 256 beats, plus ~22 record read bursts - a few seconds of AXI
  time.  Programming a 26 MB full bitstream plus Vivado start-up dominates
  (tens of seconds).  `--timeout-s 900` is plenty; smoke took 32 s end to end.
* The full cases also run the golden comparator; the per-case expected counters
  (PKTS/FCS_OK/DROPS/UNDERFLOW/records/S2MM_LENGTH) are checked in
  `board_result.json` as `CHECK expect_*` so a deviation is visible even
  without opening the comparator JSON.
* The board is one shared resource: do not run two harness instances (or a
  Vivado Hardware Manager GUI) against the same cable at the same time; close
  other Hardware Manager sessions before a hardware run.
* `program_hw_devices` on an UltraScale+ device may print `-mpsoc_reset auto`
  messages; with no PS image that is harmless.  If a future bitstream needs
  different programming options, add them in `hwaxi::hw_program`.
* Relative paths in the Tcl scripts are resolved against the process working
  directory (the Python launcher `cd /d` into the run directory); the Python
  drivers pass absolute paths everywhere.

---

## 8. Evidence

### 8.1 Hardware smoke check: PASS 12/12 (2026-11-21, board run 3)

Command (self-contained: programs the smoke bitstream from scratch):

```
python smoke_check.py --bit ...\5_board\bitstreams\zcu102_jtag_smoke.bit --ltx ...\5_board\bitstreams\zcu102_jtag_smoke.ltx --name smoke_run3 --timeout-s 600
```

Result: `RESULT: PASS` in 32 s wall (26.5 MB bitstream programmed, 12/12
checks), evidence `runs/smoke_run3/smoke_result.json` and
`runs/smoke_run3/smoke_run3_hwaxi.log`.  Discovery:
`target=localhost:3121/xilinx_tcf/Digilent/<cable serial>`,
`device=xczu9_0` (PART `xczu9`, IDCODE 24738093),
`hw_axi=hw_axi_1 PROTOCOL=AXI4_Full`.

```
CHECK tcl_selfcheck      PASS  json/format/record-pairing self test ok
CHECK status_id          PASS  ID=0x50534652 at 0x0008003c
CHECK status_lock_reset  PASS  value=0x0000b103 locked=1 aresetn=1 ce_reset=0 ce_sync=0xb1
CHECK status_scratch     PASS  patterns 00000000, ffffffff, a5a5a5a5, 5a5a5a5a, 1234abcd read back correctly
CHECK iq_bram_32         PASS  512 words (2048 bytes) written+read back OK at 0x00000000
CHECK rec_bram_halves    PASS  128 records (2 x 512 bytes) low@A / high@A+4 write+read OK at 0x00040000
CHECK rec_bram_pairs     PASS  256 x 64-bit records (2 KB) written as 32-bit stream and paired back OK
CHECK sys_counter        PASS  advanced 0x148cef35 -> 0x14eeb1ea (+6406837 in ~5 ms)
CHECK ce_counter         PASS  moving 0x8000ef5f -> 0x80006a03 (low16/toggle changed, 200 MHz CE alive)
CHECK write_counter      PASS  incremented 0x00000005 -> 0x00000006 for one accepted write
CHECK burst_limit        PASS  len->(ok,ms) table 256:OK (11 ms); max usable burst = 256 beats
CHECK iq_bram_4k         PASS  1024 words (4 KB) across chunked bursts written+read back OK
```

The burst probe writes a known pattern of <len> words, reads it back in ONE
transaction and compares every word, for 256 down to 1 beats; the table is
stored in `burst_probe` / `max_burst_beats`.

### 8.2 Dry-run / board-free evidence

* `smoke_check.py --dry` -> `RESULT: DRY_RUN`, `tcl_selfcheck PASS`, 11 planned
  checks; evidence: `runs/dry/smoke/smoke_result.json`.
* `board_case.py --dry` (small synthetic case) -> `RESULT: DRY_RUN`, 19 register
  writes planned; evidence: `runs/dry/board/board_result.json`.
* Both full-design case JSONs dry-run in batch Vivado 2025.2:
  `--case cases/m7_snr22_b000.json --dry` and
  `--case cases/m7_snr20_b000.json --dry` -> `RESULT: DRY_RUN` (exit 3),
  job validated with 16200 IQ words / 19 register writes each;
  evidence `logs/dry_m7_snr22_b000.log`, `logs/dry_m7_snr20_b000.log`.
* `self_test.py` -> `RESULT: PASS 86 passed, 0 failed` (includes a full
  `-dry 1` execution of both Tcl scripts in embedded Tcl 8.6, expectation unit
  tests, comparator golden-vs-golden PASS, and both full cases prepared end to end).
* API help captures (not distributed): regenerate with `api_help/help2_hwaxi.tcl` and `api_help/help3_hwaxi.tcl`.

### 8.3 Two operational gotchas found and fixed during bring-up

1. In batch mode the Hardware Manager Tcl commands do **not** exist until the
   first hardware command is invoked (Vivado's `unknown` handler lazy-loads the
   feature).  `info commands open_hw_manager` is empty before that; calling
   `open_hw_manager` works and registers the whole command set.  The library
   calls it first and only then verifies the command list.
2. The multi-beat read format described in section 2.3 (one descending
   concatenated hex blob in the `DATA` property) must be chunked/reversed before
   comparing words; otherwise 1-beat reads work but every multi-beat read
   looks corrupted.  The parser handles this and fails loudly on any count or
   word mismatch.
3. A nested command substitution inside a `format` string with no
   argument (`[format "reg_write %d: [format 0x%08x] ..." ...]`) aborts at the
   substitution itself ("not enough arguments for all format specifiers") and
   only on the hardware path - dry runs that merely printed the register plan
   never executed it.  Fixed by a shared `::bc::reg_write_line` used by BOTH the
   hardware path and the -dry plan, plus dry-path regression checks in
   `self_test.py`.
4. The Tcl side emits register facts as 8-digit hex WITHOUT an `0x` prefix
   ("0000000a"); Python `int(x, 0)` cannot parse those (leading zero / no base).
   `validate_expectations` now parses each fact with an explicit encoding
   (hex32 vs decimal), with a regression test on the exact hardware values
   ("0000000a" -> 10, "00000008" -> 8).

### 8.4 Full-design hardware runs: both cases PASS (2026-11-21)

Bitstream `5_board/bitstreams/zcu102_jtag_full.bit` (26,510,915 B,
sha256 `B355228FCE9F7C441D0B2ADFA0916A6A5A4A85B7004B35D5E5BBFCC042AEA8C1`) with
`zcu102_jtag_full.ltx` (sha256
`94E904718AAF44B4B1B26AF2E4844BB0F5D2D3ACC40E6A9D3A8A89B8619837DF`).  Both cases
programmed fresh, 16,200 IQ words with full readback, 2,701 records.

| item | m7_snr22_b000 | m7_snr20_b000 |
|---|---|---|
| case result | **PASS** (28.8 s) | **PASS** (28.6 s) |
| PKTS / FCS_OK | 10 / 8 | 10 / 7 |
| DROPS / UNDERFLOW | 0 / 0 | 0 / 0 |
| SAMPLES / RECORDS | 16200 / 2701 | 16200 / 2701 |
| S2MM_LENGTH | 21608 | 21608 |
| END record | `f0003f4800003f48` | `f0003f4800003f48` |
| IQ full readback | 16200 words, 0 mismatches, 530 ms | 16200 words, 0 mismatches, 497 ms |
| records sha256 | `61fc5ef8eddab748cda4f5180cbf794fb9b08ad93340dfeaf868f3b2902028d1` (= golden) | `eb44feca0bde2bd50719657caa3eff2171e2bf0eca1036057dc91f5c9adacd34` (= golden) |
| golden comparator | PASS, 18/18 checks true, full_stream_identical=true | PASS, 18/18 checks true, full_stream_identical=true |
| timings ms (program / IQ write / IQ verify / regs / END wait / DMA wait / records read) | 23377 / 977 / 530 / 95 / 53 / 2 / 181 | 23273 / 938 / 497 / 89 / 2 / 2 / 179 |
| burst | 256 beats | 256 beats |
| board_result.json | `runs/m7_snr22_b000_20261121_222304/board_result.json` | `runs/m7_snr20_b000_20261121_222333/board_result.json` |
| compare_result.json | `runs/m7_snr22_b000_20261121_222304/compare_result.json` | `runs/m7_snr20_b000_20261121_222333/compare_result.json` |

The record files are byte-identical to the RTL golden streams (equal sha256),
and the comparator also reports `full_stream_identical=true` for the cross-type record
order.  `hw_server` is stopped after the runs and no Hardware Manager session is left
open.

## 9. Troubleshooting

| symptom | cause / fix |
|---|---|
| `RESULT: ERROR ... no hw_axi objects ...` | wrong `.ltx``/``.bit` pair, or the bitstream has no `jtag_axi`; check the log for the device list and PART |
| `no matching hw_target` | cable not connected / hw_server not running; check `--url localhost:3121` and the cable serial filter `--cable` |
| `target is already open` | another Vivado/Hardware Manager session holds the cable; close it |
| `short read at address ...` | AXI transaction returned fewer words than requested (slave error/timeout); see transaction status lines in `<name>_hwaxi.log` |
| read data all zeros right after programming | MMCM not locked yet: re-run with `-no-program 1` (fast) or check `status_ctrl` bits |
| `RESULT: TIMEOUT` | hard timeout hit; see the tail of `<name>_vivado.log`, increase `--timeout-s` for very large stimuli |
| records file mismatch | compare against the golden `sys_records.txt` (`../golden/`); the harness only reports, it does not judge bit-exactness of records vs the RTL |