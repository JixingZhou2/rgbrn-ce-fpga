# ZCU102 System Controller power measurement over JTAG (2026-11-24)

Goal: measure the board power rails for real (instead of Vivado vectorless estimates)
without an external V/I instrument, by running a small bare-metal *System Controller*
application on the Zynq UltraScale+ PS that reads the on-board INA226 telemetry, and
loading / reading it through JTAG.

## Why the PS is needed

The ZCU102 power monitors (TI INA226) hang off PS I2C0 through the PCA9544 mux
U60 (address 0x75, Linux nxp,pca9544):

| mux channel | rails |
|---|---|
| 0 (PS_PMBUS, reg 0x04) | VCCPSINTFP 0x40, VCCPSINTLP 0x41, VCCPSAUX 0x42, VCCPSPLL 0x43, MGTRAVCC 0x44, MGTRAVTT 0x45, VCCPSDDR 0x46, VCCOPS 0x47, VCCOPS3 0x4a, VCCPSDDRPL 0x4b |
| 1 (PL_PMBUS, reg 0x05) | VCCINT 0x40 (2 mOhm shunt), VCCBRAM 0x41, VCCAUX 0x42, VCC1V2 0x43, VCC3V3 0x44, VADJ_FMC 0x45, MGTAVCC 0x46, MGTAVTT 0x47 |
| 2 | MAX20751 PS regulators |

These are on PS I/O, not reachable from the PS-free PL test design.  The PS is used as
a *system controller* only: it does not touch the PL data path.

## Contents

| path | purpose |
|---|---|
| ps_app/ | new bare-metal AArch64 application (System Controller): Xilinx iicps driver + PS I2C0 polling of the 8 rails above (5 PL + 3 PS), logs bus/shunt registers into a DDR ring buffer at 0x01000000 |
| ps_app/build.py | builds ps_app/build/app.elf with the Vitis aarch64-none-elf toolchain (no Vitis platform/BSP needed) |
| psu/psu_init.tcl | PS initialisation extracted from the ZCU102 v6/g3 XSA (identical psu_init for both) |
| sc_boot.xsdb | JTAG watcher: waits for a clean power-on (healthy A53 DAP), halts all A53 cores before Linux boots, runs psu_init, downloads app.elf, starts it, verifies the log header |
| program_pl.tcl | (re)programs the jtf3 V3 bitstream on the PL over JTAG |
| run_sc_power_campaign.py | programs the PL, waits 20 s for a programmed-idle window, runs the 160-batch PER campaign with -no-program, then dumps the PS DDR power log over JTAG and computes phase statistics |
| logs/, sc_run/ | boot/campaign logs, campaign CSV/JSONL, power_log.bin |

## Run sequence

1. Board powered off.  xsdb sc_boot.xsdb is running and waiting.
2. Power on; the watcher halts the A53s in the boot ROM / early FSBL, runs
   psu_init, downloads app.elf, starts it (the app runs with MMU off, so all
   later JTAG reads are physical).
3. python run_sc_power_campaign.py:
   - xsdb reads the app header (count/errors/status),
   - programs the jtf3 bitstream and reads the count right after programming,
   - 20 s programmed idle, reads the count again,
   - runs the 160-batch PER campaign with -no-program,
   - reads the end count, dumps the power log over JTAG, splits samples into
     phases and sums the PL/PS rail powers (P = Vbus * Vshunt / Rshunt).

## Limits

- INA226 reports bus and shunt voltages; power is computed as V*I with the shunt
  values from the ZCU102 device tree (VCCINT 2 mOhm, others 5 mOhm).
- Only the rails with INA226 monitors are measured; the 12 V input and the MGT rails
  are not part of the PL/PS sums (MGT rails were not used by this design).
- The measured value is regulator-output power for each rail, not wall power.
