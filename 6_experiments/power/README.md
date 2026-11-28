# Measured board power: ZCU102 INA226 rail monitors read through the PS, logged during the 160-batch PER campaign

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

On the earlier PS-free platform the measured PL mean was **2.768 W** (printed 2.77 W) on the PL rails of the
complete platform over a 1,600-packet run including its start-up, a repeat of the 160-batch packet campaign (mean of 977 samples: VCCINT 2.206 W, VCCAUX 0.362 W, the other three PL rails 0.199 W), 3.043 W (3.04 W) programmed and idle between configuration and the run,
2.706 W (2.71 W) idle after the run (the measured PL states span 2.706-3.043 W), and 1.44 W on the three monitored PS rails. The Vivado vectorless estimate of the same routed build is 4.894 W (PL only), so the measured
PL power is 56.6 % (campaign) to 62.2 % (programmed idle) of it. The sum of the eight monitored rails is 4.210 W under load and 4.483 W programmed idle (a different quantity: it includes the PS rails and is not compared with the PL-only estimate).
The measured value is the power at the **regulator outputs of the monitored rails** (P = V_bus x |V_shunt / R_shunt| per INA226 channel), not wall power;
the 12 V input and the MGT rails are not part of the sums. Packets stream 0.2 % of the run (derived below), so the figure is that of the configured platform with the receiver idle most of the time, not an activity-resolved packet power.

| phase (samples, ~12 Hz) | PL rails (W) | PS rails (W) | recorded in |
|---|---|---|---|
| PL not programmed (1,013) | 1.620 | 1.432 | `sc_power_measurement.json` `phases` |
| bitstream programming (309) | 1.711 | 1.438 | idem |
| programmed, idle (250; 20 s) | 3.043 | 1.440 | idem |
| 160-batch PER campaign (977) | 2.768 | 1.442 | idem |
| idle after the campaign (53) | 2.706 | 1.442 | idem |

PL rails = VCCINT (2 mOhm shunt), VCCBRAM, VCCAUX, VCC1V2, VCC3V3 (5 mOhm); PS rails = VCCPSINTFP, VCCPSINTLP, VCCPSAUX (5 mOhm); shunt values from the ZCU102 device tree.
Sum of the eight rails: 4.210 W under load, 4.483 W programmed idle. The programmed-idle state of the free-running design draws more than the packet campaign
(2.768 W vs 3.043 W). The free-text `note` inside `sc_power_measurement.json` (and `SC_POWER_SUMMARY.md`) reads "2.72 W vs 3.04 W"; that rounding is not supported by the
statistics of the same file, which this repository follows (see the phase statistics in this directory). The bitstream is the PS-free V3 build (`bitstream_v3_full_200`, SHA-256
`b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1`); the campaign passed 160/160 batches (`sc_run2/sc_campaign_result.json`,
`sc_run2/campaign_batches.csv`). 2,602 log samples, 0 I2C errors.

## How the campaign figure is composed (derived from the tracked files)

* **Share of the campaign time that packet samples occupy: 0.2 %** (Sec. VI-D: "packets streaming 0.2% of the run"). The 160 batches stream 2,976,000 IQ samples (sum of `samples` in `sc_run2/campaign_batches.csv`; 16,200 to 21,000 per batch) at 20 Msps = 0.149 s, and every batch adds the
  bridge drain of 20,000 receiver clocks at 100 MHz = 0.2 ms (`bridge_drain` of `5_board/harness/run_per_campaign.py`, which prepares the job): streaming alone is 0.149 s of the 72.176 s of summed batch times (0.206 %), and with the drain 0.181 s (0.25 %; `elapsed_ms`; `batch_total_ms` of
  `sc_run2/sc_campaign_result.json`). The rest of a batch is JTAG transfer and polling, with the receiver idle.
* **The 977-sample campaign window contains a step.** The window runs from the header read before the campaign command to the one after the last batch (83.4 s, about 11.7 samples per second). Its first 128 samples (indices 1,572-1,699, about 11 s)
  average 3.052 W, as the programmed-idle state before it; the remaining 849 samples average 2.725 W, and the 53 samples after the campaign 2.706 W. The stored window mean, 2.768 W, is the figure the manuscript quotes. The step happens
  after the campaign command; its cause was not isolated (a hypothesis, not tested: the soft reset at the start of the first batch). Recompute with `power_lib.stats(power_lib.parse_log("6_experiments/power/sc_run2/power_log.bin")["samples"], 1572, 1700)`
  and `(..., 1700, 2549)`.

## Method

The ZCU102 power monitors (TI INA226) sit behind the PCA9544 mux U60 (I2C address 0x75) on PS I2C0: mux channel 0 = PS rails (PMBus), channel 1 = PL rails. The PS-free
test design has no PS, so a small **bare-metal AArch64 "System Controller" application** (`ps_app/`) is loaded into the PS over JTAG. It does not touch the PL data path.
It polls the eight INA226 devices (about 12 Hz; averaging 16, 1.1 ms conversion) and appends the raw bus- and shunt-voltage registers to a ring buffer in DDR at 0x01000000
(32-byte header: magic 'PWOR', version, count, errors, nrails, status; then 36 bytes per sample). The host reads the header between the campaign steps (so every sample is
assigned to a phase by its index) and finally dumps the buffer through the JTAG DAP in the physical address space. The Xilinx I2C driver files in `ps_app/src/iicps/`
carry their original AMD/Xilinx headers (Copyright Xilinx / Advanced Micro Devices, SPDX-License-Identifier: MIT, e.g. `ps_app/src/iicps/xiicps.c` lines 2-4); `main.c`, `startup.S`, the linker scripts and the hal stubs are written by the authors.

## Which scripts produced the recorded data (resolved from the workspace evidence)

The measurement of record is **OCM boot + `run_sc_power_campaign2.py`**; the first plan (`sc_boot.xsdb` / `sc_boot3.xsdb` after `psu_init`, driven by `run_sc_power_campaign.py`) did not
produce data and is not shipped. Evidence read in the research workspace (timestamps are file times of 2026-11-25, local clock = the clock of the JSON `generated` fields):

* The stale `README.md` of the workspace names `sc_boot.xsdb` and `run_sc_power_campaign.py`. The log of that attempt (`logs/sc_auto.log`) ends at 15:37:46 with
  `run_sc_power_campaign.py exit=1` (`mrd` of the log header failed), and the `sc_boot3.xsdb` watcher (`logs/sc_auto3.log`) only reports "still waiting for power-on", last line 15:51:05; it never booted the app.
* `sc_ocm_boot2.xsdb` was generated by `make_ocm_boot_script.py` at 15:56:03 and wrote `BOOT_OK.txt` at 15:56:07 (content `hdr=1347376978 1 11 0 8 2 0 0`: magic 'PWOR', version 1, 11 samples, 0 errors, 8 rails, status 2).
* `sc_run2/` (campaign CSV/JSONL, `power_log.bin`, the per-step xsdb header reads) was written 15:57:32-15:59:51 by `run_sc_power_campaign2.py` (its file time 15:57:31); the resulting
  `sc_power_measurement.json` carries `"schema": "tcas1_supp.sc_power_campaign/2"` and the method string of that script ("System Controller app in OCM (MMU off) ... DDR log read over JTAG PA"),
  and `SC_POWER_SUMMARY.md` states the OCM boot.
* The OCM path writes the PS I2C0 clock/pin-mux registers itself (three physical-address writes at the top of the boot script), so **no `psu_init` is needed**; the workspace `psu_init.{c,h,tcl}`
  (AMD-generated, no licence header) are therefore not shipped.
* Reproduction of the boot image (compile only, no hardware): rebuilding `ps_app/build_ocm.py` from the shipped sources with the Vitis 2025.2 AArch64 toolchain and feeding `app_ocm.bin` to
  `make_ocm_boot_script.py` yields a script with **0 differing lines** compared with the tracked `sc_ocm_boot2.xsdb` (checked in the packaging session).

## Files

| Path | Content |
|---|---|
| `sc_power_measurement.json` | the recorded measurement: step header counts, per-rail statistics per phase, summary |
| `SC_POWER_SUMMARY.md` | headline numbers as a list |
| `sc_run2/` | `power_log.bin` (raw dump), `campaign_batches.csv` / `campaign_runs.jsonl` (160-batch campaign), `sc_campaign_result.json` |
| `analyze_power_log.py`, `power_lib.py` | recompute every phase statistic from `power_log.bin` and the header counts, compare with the recorded numbers (no hardware) |
| `ps_app/` | bare-metal sources (`src/main.c`, `startup.S`, linker scripts, I2C driver, hal stubs), `build_ocm.py` (measurement of record), `build.py` (DDR variant), `toolchain.py` |
| `make_ocm_boot_script.py`, `sc_ocm_boot2.xsdb` | generator of the boot script and the recorded script (it embeds the exact 5,632-byte image that was run) |
| `program_pl.tcl`, `run_sc_power_campaign2.py` | PL programming and the campaign driver (steps documented in the script header) |
| `sysmon/` | on-chip SYSMON temperature / rail-voltage record of the same campaign (operating point only; SYSMON has no current channel) |

## Reproduce

Offline (seconds): `python -B 6_experiments/power/analyze_power_log.py` recomputes the five phase statistics and the eight headline numbers from `sc_run2/power_log.bin`; it prints `RESULT: PASS` when all equal the recorded
values (checked in the packaging session).

On the board (opt-in, see the safety note):

```powershell
python -B 6_experiments/power/ps_app/build_ocm.py                       # needs the Vitis AArch64 toolchain ($env:VITIS) -> work/power/ps_app/build_ocm/
python -B 6_experiments/power/make_ocm_boot_script.py                   # -> work/power/sc_ocm_boot.xsdb  (or use the tracked sc_ocm_boot2.xsdb)
New-Item -ItemType Directory -Force work/power | Out-Null
$env:SC_BOOT_OK = "$PWD\work\power\BOOT_OK.txt"                         # otherwise written to the current folder, where verify lists it
xsdb work/power/sc_ocm_boot.xsdb                                        # board powered, hw_server on localhost:3121; writes BOOT_OK.txt
python -B 6_experiments/power/run_sc_power_campaign2.py --dry           # shows the tools / bitstream / job it would use
python -B 6_experiments/power/run_sc_power_campaign2.py                 # programs the PL, runs the campaign, dumps and analyses the log
```

Requirements: ZCU102 on JTAG, Vivado 2025.2 + xsdb (`$env:VIVADO`, `$env:VITIS` or `$env:XSDB`), the V3 bitstream (`5_board/bitstreams/`), the IQ cohort asset
(`5_board/per_campaign/iq_cohort`), optionally `$env:RGBRN_JTAG_SERIAL`.

**Safety note.** This measurement is the only experiment of the repository that touches the processing system: the boot script halts Cortex-A53 core 0 over the DAP, writes three PS clock/pin-mux registers and the OCM, resets that core
and lets it run the app; every later read halts and resumes it for the duration of a memory read. Do not run it while Linux or another JTAG session uses the board; it overwrites the PS state until the next power cycle. All
other board scripts write to PL BRAM only. No warranty (see `LICENSES/`).

## Limits

INA226 gives bus and shunt voltage; the shunt values are those of the device tree. Only monitored rails are measured. The result is regulator-output power per rail. The sample rate (about 12 Hz) averages over the
campaign; instantaneous packet-level power is not resolved.
