# ZCU102 programmable-logic power

The final manuscript reports INA226 measurements from the timing-closed V3 build with a Zynq processing system, DDR, AXI DMA, bridge, receiver and RG-BRN estimator. The values sum the regulator-output power of VCCINT, VCCBRAM, VCCAUX, VCC1V2 and VCC3V3.

| Window | Readings | Mean PL power (W) | Sample SD (W) |
|---|---:|---:|---:|
| Configured idle, after reset release | 233 | 2.9553 | 0.0079 |
| TGn-B replay, 1,600 packets | 684 | 2.6686 | 0.0865 |
| Idle after replay | 233 | 2.6190 | 0.0084 |

The replay window was 58.768 s. The 2,976,000 IQ samples occupy 0.1488 s at 20 Msps, or 0.2532 % of that window. The sum is for the complete configured PL design at this duty, including DMA. The bare-metal logger on A53 #0 sampled the eight monitors with no I2C read errors during the accepted capture. The other A53 cores stayed halted.

## Reproduce

```powershell
.\run.ps1 board-ps
```

The offline command recomputes the power from the binary dump and phase marks included with the [PS board records](../5_board/ps/README.md), and checks the replay and pairing. The same board guide documents starting the local logger image and rerunning the capture on dedicated hardware. The earlier [PS-free measurement](../6_experiments/power/README.md) is retained as a historical experiment.
