# Board harness (PS-free JTAG-to-AXI, ZCU102)

Vivado 2025.2 hardware-manager scripts that program the PS-free bitstream once and then drive the
full channel-first receiver over the PL JTAG TAP (`jtag_axi` master, IQ BRAM in, record BRAM out). No
Zynq PS, no DAP, no boot image, no DDR, no Vitis application. The platform is described in
[`../../docs/BOARD_TEST.md`](../../docs/BOARD_TEST.md); the API-level reference of the Tcl layer (verified
`hw_axi` semantics, JSON schemas, robustness rules) is [`README_hwaxi.md`](README_hwaxi.md).

## Files

| File | Purpose |
|---|---|
| `hwaxi_lib.tcl` | shared Tcl library: hardware-manager bring-up (selects `xczu9_0`, never `arm_dap_1`), 32/64-bit burst read/write in 256-beat chunks, polling, record export, mini JSON reader/writer, `RESULT_JSON` emitter |
| `hwaxi_run.py` | shared Python launcher: writes a `.bat`, runs batch Vivado under a hard timeout, kills the process tree it started on timeout, parses `RESULT_JSON` / `CHECK` lines |
| `board_case.py`, `board_case_hwaxi.tcl` | one full-design case: IQ words -> IQ BRAM, the `tb_system.sv` register sequence, run, poll END and DMA idle, read counters and the record stream, run the golden comparator (`../golden/`) |
| `board_per_batch.tcl` | ONE hardware-manager session for a job of many batches (PER campaign, paired export): programs the bitstream once, loops the batches, writes a CSV row and a JSONL line per batch as it goes; a failing batch is recorded and the campaign continues; `-dry 1` prints the plan with no hardware access |
| `run_per_campaign.py` | driver of the 160-batch PER campaign (8 points x 20 batches x 10 packets): validates case list, stimulus hashes, sample counts and the bitstream hash, builds IQ word files and the job, runs the single session with a hard timeout, verifies the row counts, writes `summary.json` |
| `run_paired_per.py` | driver of the 16 b000/b001 batches with `REC_MASK = 0x04` (FCS records): exports one record stream per batch and one row per FCS record |
| `smoke_check.py`, `smoke_check.tcl` | 12-check bring-up test of the smoke bitstream (status ID, MMCM/reset bits, scratch, IQ and record BRAM write/readback, counters, burst limit) |
| `probe_txn_format.tcl` | read-only diagnostic of the `hw_axi` transaction `DATA` format |
| `self_test.py` | board-free self test, **86 checks** (stimulus parsing, IQ packing, register sequence, job build, records validation, expectations, comparator golden-vs-golden, both full cases prepared end to end, runner/timeout/parser, `-dry 1` execution of two Tcl scripts in the embedded Tcl); the Tcl dry-run checks are skipped when Python has no tkinter |
| `tcl_check.py` | board-free Tcl check: syntax/byte-compile of every `.tcl` below `5_board/`, `-dry 1` execution of `board_per_batch.tcl`, `board_case_hwaxi.tcl`, `smoke_check.tcl` in Python's embedded Tcl 8.6 |
| `cases/` | the two full-design reference cases (`m7_snr22_b000.json`, `m7_snr20_b000.json`) |
| `api_help/` | Tcl scripts that print the Vivado 2025.2 `help` text of the `hw_axi` commands (basis of `README_hwaxi.md` section 2; the captured text is AMD documentation and is not distributed) |

## Configuration (no machine path is baked in)

| Setting | How |
|---|---|
| Vivado | `$env:VIVADO` / `$env:CF_VIVADO` / `$env:HWAXI_VIVADO` (install directory, `vivado.bat` or its `bin` folder), or `vivado.bat` on `PATH`; `--vivado` comes first (a value that names no launcher is an error; no other installation is used) |
| JTAG cable | `$env:RGBRN_JTAG_SERIAL` (substring of the Vivado `hw_target` name; empty = first cable) or `--cable`; the scripts never contain a serial |
| `hw_server` | the drivers start `hw_server` only if `localhost:3121` is closed, and stop **only the instance they started** (a running one is never stopped). Lookup order: `$env:HW_SERVER_BAT`; `hw_server.bat` / `hw_server` on `PATH`; `hw_server.bat` in the `bin` folder of the selected Vivado (`--vivado`, else `VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO`, else the `vivado` on `PATH`) |
| Repository root | automatic (`5_board/harness/../..`); `$env:RGBRN_ROOT` overrides |
| Bitstream | your own build (not distributed), looked up in `$env:RGBRN_BITSTREAM_DIR`, `5_board/bitstreams/`, `release/`; or `--bit`. A `bit` / `ltx` entry of a case file that names a file in `5_board/bitstreams/` (the shipped cases) stands for this lookup; any other path is used as written |
| IQ cohort | release asset, `5_board/per_campaign/iq_cohort/` or `--cohort-dir` / `$env:RGBRN_COHORT` |
| Run products | `<repo>/work/` (git-ignored): `work/board_runs`, `work/board_per`, `work/board_paired`; sources and recorded results are never overwritten |

## Without a board

None of these starts Vivado or opens hardware:

```powershell
python -B 5_board\harness\self_test.py                      # 86 checks; writes to work\board_runs\
python -B 5_board\harness\tcl_check.py                      # Tcl syntax + embedded-Tcl -dry 1
python -B 5_board\harness\board_case.py --case 5_board\harness\cases\m7_snr22_b000.json --no-run
python -B 5_board\harness\run_per_campaign.py --prepare-only    # needs the IQ cohort
python -B 5_board\harness\run_paired_per.py   --prepare-only    # needs the IQ cohort
python -B 5_board\golden\compare_records.py --case m7_snr22_b000 --board 5_board\golden\golden_m7_snr22_b000_records.txt
```

`--dry` of the drivers (`run_per_campaign.py --dry`, `run_paired_per.py --dry`, `smoke_check.py --dry`,
`board_case.py --dry`) runs the same Tcl scripts with `-dry 1` inside batch Vivado: Vivado starts, the plan
is printed, no `connect_hw_server` / `program_hw_devices` is issued. `tcl_check.py` covers the same code
without Vivado.

## With a board

Needs a ZCU102 on JTAG, Vivado 2025.2 and your build of the bitstream (not distributed); the IQ cohort for the PER drivers.
The board is a single shared resource: do not run two drivers at once.

```powershell
$env:VIVADO = '<Vivado 2025.2 install dir>'
$env:RGBRN_JTAG_SERIAL = ''          # optional: select one of several cables
python -B 5_board\harness\smoke_check.py --bit 5_board\bitstreams\zcu102_jtag_smoke.bit     # smoke bitstream
python -B 5_board\harness\board_case.py --case 5_board\harness\cases\m7_snr22_b000.json     # full bitstream, one case
python -B 5_board\harness\run_per_campaign.py                                                # 160 batches
python -B 5_board\harness\run_paired_per.py                                                  # 16 batches, FCS export
python -B 5_board\harness\run_per_campaign.py --max-batches 2                                # quick smoke, one programming
```

Safety: the harness writes to PL BRAMs and AXI registers only, selects `xczu9_0` and never touches the
ARM DAP, and every Vivado invocation is under a hard wall-clock timeout (`taskkill /F /T` of the launched
process tree only). The scripts come without warranty; check the address map in
`../../docs/BOARD_TEST.md` before adapting them to another design.

## Recorded results (2026-11-21, exact bitstream `zcu102_jtag_full.bit`, SHA-256 `B355228F...A8C1`)

* Reference cases: `m7_snr22_b000` and `m7_snr20_b000` PASS; 2,701-record streams byte-identical to the
  RTL golden streams (golden comparator PASS, 18/18 checks each).
* PER campaign: 160/160 batches, 1,600/1,600 packets, `UNDERFLOW = 0`, `DROPS = 0`, 170.5 s in one session;
  paired export: 16/16 batches, 160/160 packet rows, 47.0 s, board flags agree with the RTL campaign on
  160/160 packets. Per-point results and the analysis are in
  [`../per_campaign/README.md`](../per_campaign/README.md); six-case CSI read-back in
  [`../ce_coverage/README.md`](../ce_coverage/README.md).
* Power was measured separately (PS read-out of the board's INA226 monitors, see
  [`../README.md`](../README.md) and `6_experiments/power`); this harness stays PL-only.

## Lessons recorded during bring-up

* The record mask is type-indexed (`ev_valid[t] = strobe & r_mask[t]`): FCS records need bit 2 (`0x04`);
  `0x02` enables BYTE records and can saturate the S2MM buffer before END drains.
* The case list of the PER campaign stored `samples = 16200` for every batch; the MCS3 assets carry 21,000
  samples per batch (10 packets x 2,100). The drivers derive the sample count from the stimulus (cross-checked
  with `packet_manifest.json`) and treat the case-list field as advisory; with the wrong truncation only 7
  complete packets fit and the board correctly reported `PKTS = 7`.
