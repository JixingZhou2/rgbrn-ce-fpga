# SYSMON operating point during the 160-batch PER campaign (context for the power measurement)

The Vivado hardware manager exposes the PL and PS System Monitors (`xczu9_0/SYSMON`, `arm_dap_1/SYSMON`) as `hw_sysmon` nodes: die temperature and supply
**voltages**, no current channel. They therefore cannot produce a power number; the power of the paper is the INA226 measurement in [`../`](../README.md).
This record documents the thermal / electrical operating point of the same campaign (V3 PS-free bitstream, 160 batches, 0 failures).
The `important_limit` sentence in the recorded `e1_sysmon_measurement.json` (and in its copy under `7_paper_results/data/supplementary/`)
states that the paper's power values remain Vivado vectorless estimates; the record predates the INA226 measurement, which supersedes
that sentence. The recorded files are kept as produced.

| quantity | idle (6 samples) | load (324 samples) | file |
|---|---|---|---|
| PL die temperature | 33.28 degC mean (31.7-34.2) | 33.88 degC mean (33.2-34.2) | `e1_sysmon_measurement.json` |
| PL VCCINT | 0.844 V | 0.8442 V mean (0.844-0.847): no droop at the 10 mV resolution | idem |

The recorded `load` group (the same in the copy under `7_paper_results/data/supplementary/`) has 324 samples: the 320 taken before and after the 160 batches and the 4 `post-run-idle` samples taken after the last
batch. Their tag also starts with `post-`, so the driver of the recorded run counted them as load and reported 0 `post_run_idle` samples (fixed in `run_e1_sysmon.py`; the recorded files are kept as produced).
Recomputed from `sysmon.csv` without those 4 rows, the mean PL die temperature is 33.8797 degC (recorded 33.8790) and the mean PS die temperature 34.6453 degC (recorded 34.6432); the other 12 means agree to
4 decimals and every minimum and maximum is unchanged, so the table holds at its printed precision. The `sysmon_csv` field of the JSON names an `e1_sysmon/` subfolder; the recorded file is `sysmon.csv` here.

`sysmon.csv` holds the raw samples (before / after every batch plus a short idle baseline); `e1_sysmon_per_result.json` is the campaign result of the same session.

| File | Purpose |
|---|---|
| `run_e1_sysmon.py` | driver: prepares the job, starts the batch Tcl through Vivado, parses `sysmon.csv`, writes the measurement JSON (run products go to `work/power/sysmon/`) |
| `e1_sysmon_per.tcl` | batch campaign Tcl of the board harness extended by a SYSMON read before / after every batch (sources `5_board/harness/hwaxi_lib.tcl`) |
| `e1_power_logger.py` | SCPI logger for a bench power instrument on the 12 V input. **Not used for any number of the paper** (no instrument was attached); it fixes the protocol for such a measurement |

Needs the board, Vivado 2025.2, the V3 bitstream and the IQ cohort asset; `$env:RGBRN_JTAG_SERIAL` selects the cable. The Tcl reads SYSMON and writes PL BRAM only.