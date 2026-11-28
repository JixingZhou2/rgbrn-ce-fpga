# 5_board - ZCU102 board experiments

The paper's PS-based measurements, recorded data, independent verification and XSDB replay scripts are in [the PS board directory](ps/README.md). The material below documents the earlier optional PS-free platform and its historical controls.

## Historical PS-free platform

Stage 5 of the reproduction chain: the full channel-first receiver (RG-BRN channel estimator inside the
openwifi 802.11 receiver) runs on a ZCU102 and is driven over JTAG only. A Vivado `jtag_axi` master writes
the IQ stream into an on-chip BRAM, an AXI DMA and a replay bridge feed the unmodified receiver at its
20 Msps rate, and 64-bit event records (BYTE, FCS, header, PHY length, **CSI = the estimated channel
words**, sync, END) are DMA-ed into a second BRAM and read back over the same JTAG port. There is no Zynq
PS, no DAP, no boot image and no DDR in the test platform; a PS appears only in the opt-in power read-out
(section "Power" below). The platform itself (block design, address map, clocks, bitstream facts) is documented in
[`docs/BOARD_TEST.md`](../docs/BOARD_TEST.md).

## What the board experiments show

| Claim | Evidence in this directory | Re-verify without a board |
|---|---|---|
| The board reproduces the RTL receiver and CE core **event for event**: the full 64-bit record streams of all six read-back cases (6 x 2,701 records, 1,280 CSI payloads each) are byte-identical to the RTL-simulation record probes; two of the probes are the golden streams | `golden/`, `ce_coverage/board_records/`, `ce_coverage/rtl_reference/<case>/model_records.txt` | `python -B 5_board\golden\compare_records.py --case m7_snr22_b000 --board 5_board\ce_coverage\board_records\m7_snr22_b000_records.txt` (record by record) |
| The channel estimates read back from the board are **bit-identical** to the RTL receiver's H stream on six cases (3 x MCS7, 3 x MCS3): 6 x 1,280 = **7,680 CSI words, 0 payload and 0 sample-index mismatches** | `ce_coverage/` | `python -B 5_board\ce_coverage\run_ce_checks.py --out-dir work\ce_checks` |
| Board PER over **1,600 packets** (8 points x 200 packets, one JTAG session, one programming): `UNDERFLOW = 0`, `DROPS = 0`, all eight points inside the Wilson 95 % interval of the C++ behavioural PER; 160/160 packets of the overlapping batches agree with the RTL campaign | `per_campaign/` | `python -B 5_board\per_campaign\analysis\compare_board_per.py` |
| Measured on-board power of the configured design | `6_experiments/power` (method, data, limits), summary in section "Power" below | `6_experiments/power` |
| The same RTL with replaced weights (mixed A-F set) runs on the board; the A-F main-stage outcomes (4,800 packets) are reproduced on a timing-closed mixture build | `6_experiments/mixed_weights` (uses `harness/` and `ce_coverage/` drivers), `board_af2`, `board_tc` | `python -B 6_experiments/board_tc/check_board_tc.py` (see those directories) |

## Directory map

```text
5_board/
  harness/       Tcl + Python hardware-manager drivers (board_case, board_per_batch, run_per_campaign,
                 run_paired_per, smoke_check, hwaxi_lib), self_test.py, tcl_check.py, cases/, api_help/
  golden/        RTL golden record streams, reference.json, compare_records.py, provenance tools
  per_campaign/  160-batch case list, recorded campaign data, analysis (Wilson CI, C++/RTL comparison), paired export
  ce_coverage/   CE read-back: 6 board record streams, 6 RTL reference captures and record probes, 6 stimuli,
                 comparators, drivers
  bitstreams/    ASSETS.md: names, sizes, SHA-256 of the four bitstreams (the files are not distributed)
  SOURCES.md     where every shipped file came from (original path, SHA-256 before / after path scrubbing)
```

Never in git: the bitstreams, which are not distributed (build them with `build-board-psfree`;
`bitstreams/ASSETS.md`), and the release asset IQ cohort `iq_cohort_8x200` (160 stimuli, 36.5 MB; extract into
`per_campaign/iq_cohort/`). Everything else listed above is tracked.

## Prerequisites and configuration

Board-free checks need only Python 3.11+ (standard library). Board runs additionally need a ZCU102 with a
JTAG cable, Vivado 2025.2 (`$env:VIVADO` = install directory, or `vivado.bat` on `PATH`) and the release
assets. Nothing is hard-coded to a machine:

| Variable | Meaning |
|---|---|
| `VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO` | Vivado install directory or `vivado.bat` |
| `RGBRN_JTAG_SERIAL` | JTAG cable serial (substring of the `hw_target` name); empty = first cable |
| `HW_SERVER_BAT` | `hw_server.bat` to start; unset: the one on `PATH`, else the one beside the selected Vivado ([`harness/README.md`](harness/README.md)); started only when `localhost:3121` is closed |
| `RGBRN_BITSTREAM_DIR`, `RGBRN_COHORT`, `RGBRN_ROOT` | override the bitstream directory, the IQ cohort directory, the repository root |
| `RGBRN_WS` | only for the regeneration tools of `golden/` and `per_campaign/analysis/` that read the research workspace |

## Board-free checks (no Vivado, no hardware)

```powershell
python -B 5_board\harness\self_test.py          # 86 checks, all PASS
python -B 5_board\harness\tcl_check.py          # Tcl syntax of all .tcl + -dry 1 of the three Tcl scripts
python -B 5_board\golden\compare_records.py --self-test     # SELFTEST-PASS, 18 comparator checks
python -B 5_board\golden\compare_records.py --case m7_snr22_b000 --board 5_board\golden\golden_m7_snr22_b000_records.txt
python -B 5_board\ce_coverage\run_ce_checks.py --out-dir work\ce_checks    # 6 x PASS, 1,280 words each
python -B 5_board\ce_coverage\run_ce_coverage.py --dry     # prepares the 3 MCS3 board cases
python -B 5_board\harness\run_per_campaign.py --prepare-only     # with the IQ cohort: 160 batches validated
```

Run products go to `work\` (git-ignored); the recorded results in the tracked directories are never
overwritten by a default run.

## Running on the board

```powershell
$env:VIVADO = '<Vivado 2025.2 install dir>'          # and optionally $env:RGBRN_JTAG_SERIAL
python -B 5_board\harness\smoke_check.py --bit 5_board\bitstreams\zcu102_jtag_smoke.bit      # bring-up, 12 checks
python -B 5_board\harness\board_case.py --case 5_board\harness\cases\m7_snr22_b000.json      # reference case + golden comparator
python -B 5_board\ce_coverage\run_ce_export.py        # MCS7 CSI read-back
python -B 5_board\ce_coverage\run_ce_coverage.py      # MCS3 CSI read-back
python -B 5_board\harness\run_per_campaign.py         # 1,600-packet PER campaign
python -B 5_board\harness\run_paired_per.py           # per-packet FCS export of 16 batches
```

The board is one shared resource: run one driver at a time. The drivers start `hw_server` only if it is
not running and stop only the instance they started; every Vivado call is under a hard timeout. The
scripts touch PL BRAMs and AXI registers and never the ARM DAP (the opt-in power read-out is the single
exception, see "Power" below). No warranty is given; read `docs/BOARD_TEST.md` before adapting them to other hardware.

## Recorded results (2026-11-21, bitstream `zcu102_jtag_full.bit`, SHA-256 `B355228F...A8C1`)

Routed timing of the bitstream: WNS +0.096 ns, WHS +0.010 ns; 100 MHz receiver, 200 MHz CE; V3 TGn-B
weights. Board PER per point (200 trials each; failures = 200 - sum of `fcs_ok`; Wilson score interval,
z = 1.959964):

| Point | Errors / 200 | Board PER | Board 95 % CI | C++ behavioural PER | Inside C++ CI |
|---|---:|---:|---|---:|---|
| MCS3, 9 dB | 138 | 0.690 | [0.6228, 0.7500] | 0.700 | yes |
| MCS3, 10 dB | 78 | 0.390 | [0.3251, 0.4591] | 0.390 | yes |
| MCS3, 11 dB | 35 | 0.175 | [0.1286, 0.2336] | 0.155 | yes |
| MCS3, 13 dB | 10 | 0.050 | [0.0274, 0.0896] | 0.050 | yes |
| MCS7, 18 dB | 196 | 0.980 | [0.9497, 0.9922] | 0.975 | yes |
| MCS7, 20 dB | 102 | 0.510 | [0.4412, 0.5784] | 0.490 | yes |
| MCS7, 22 dB | 41 | 0.205 | [0.1549, 0.2663] | 0.200 | yes |
| MCS7, 25 dB | 19 | 0.095 | [0.0617, 0.1436] | 0.085 | yes |

The largest board-minus-C++ difference is 2.0 percentage points. The C++ reference is the same-packet
behavioural full-PHY model, not the fixed-point RTL; the per-packet comparison against the behavioural RTL
campaign (batches b000/b001 of every point, 160 packets) agrees on 160/160 packets.

CSI read-back (six cases): `m7_snr20_b000`, `m7_snr22_b000`, `m7_snr25_b000`, `m3_snr9_b000`,
`m3_snr11_b001`, `m3_snr13_b000`; 1,280 words each, 7,680 in total, all identical to the RTL receiver
capture including the sample index. All six record streams are byte-identical to the record probes of the
RTL campaign (`ce_coverage/rtl_reference/<case>/model_records.txt`; those of `m7_snr20_b000` and
`m7_snr22_b000` are the golden streams of `golden/`).

## Power (measured, opt-in)

On-board power was **measured**, not only estimated. A 5.6 KB bare-metal program runs on the PS (loaded
over JTAG into OCM by `xsdb`, no boot image) and reads the board's INA226 monitors of the PL rails
(VCCINT, VCCBRAM, VCCAUX, VCC1V2, VCC3V3) and of three PS rails over I2C while the PL runs the full
bitstream; the log is dumped back over JTAG. Method, data and limits are in `6_experiments/power`.
Results of the recorded run (from `sc_power_measurement.json`, bitstream `B355228F...`, 160-batch campaign
PASS during the measurement):

| State | PL rails | PS rails | Eight monitored rails |
|---|---:|---:|---:|
| configured, idle between configuration and the run | 3.043 W | 1.440 W | 4.483 W |
| during the 160-batch packet campaign (window mean) | 2.768 W | 1.442 W | 4.210 W |
| idle after the campaign | 2.706 W | - | - |

The Vivado vectorless estimate of the same build is 4.894 W (PL only). The measured quantity is the power
at the regulator outputs of the monitored rails of the whole test platform (receiver, estimator, JTAG/BRAM/DMA
infrastructure, VCCAUX and I/O rails included); the input 12 V rail and the transceiver rails are not
monitored. Packets stream for a small part of the campaign wall time (IQ is loaded over JTAG), so the
figures describe the configured design on the board, not an activity-resolved streaming power. An earlier
attempt with the Vivado SYSMON (die temperature and voltages, no current channel) is superseded by this measurement. The power run is
the only experiment in this repository that halts an ARM core over JTAG; it is opt-in and never part of the
checks above.

## Scope and caveats

* PL-only platform: it exercises the receiver and the CE core, not the PS, the boot image or DDR.
* No gate-level (post-route netlist) PER campaign was run for the paper; the PER evidence is this board
  measurement plus behavioural RTL simulation.
* The results belong to the exact bitstream SHA-256 above. A rebuild is not bit-identical and must be
  measured again. Two mixed-weight bitstreams have board results: the first build (2026-11-24; setup timing
  not met, WNS -0.172 ns) and a timing-closed implementation of the same design (2026-11-26; WNS 0.000 ns),
  on which the A-F main-stage outcomes (4,800 packets) and the CSI read-back of three cases of the first build
  were reproduced; see `bitstreams/ASSETS.md`, `6_experiments/mixed_weights` and `6_experiments/board_tc`.
* The recorded JSON files carry the original run's provenance strings (research-workspace paths as
  `<WS>/...`, digests of the original bytes); [`SOURCES.md`](SOURCES.md) lists where each file came from and
  its original and shipped SHA-256. Run logs, `hw_server` logs, job files and IQ word files are not shipped.

## Licence

The harness, drivers and analysis scripts are the authors' own code (licence Apache-2.0; data and
recorded results CC-BY-4.0; see the top-level `NOTICE.md`).
The bitstreams embed the AGPL-3.0 openwifi-derived receiver and AMD IP and are not distributed; whoever conveys a
bitstream built from this tree must offer the corresponding source (see [`bitstreams/ASSETS.md`](bitstreams/ASSETS.md)
and [`NOTICE.md`](../NOTICE.md), section 4).
