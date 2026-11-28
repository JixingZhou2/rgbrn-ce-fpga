| Config (engine PE / banks) | map RAMB18 | latency (cycles) | latency @200 MHz (us) | CLB LUT | CLB FF | DSP48E2 | RAMB18 | RAMB36 | setup WNS (ns) | hold WHS (ns) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64+64 / b64 | 1,080 | 1,417 | 7.08 | 185,093 | 176,072 | 1,622 | 1,080 | 0 | 1.417 | -0.047 |
| 64+64 / b32 | 540 | 2,105 | 10.53 | 191,203 | 189,413 | 1,622 | 540 | 0 | 1.417 | -0.047 |
| 64+64 / b16 | 270 | 3,547 | 17.73 | 193,017 | 194,645 | 1,622 | 270 | 0 | 1.417 | -0.047 |
| 64+64 / b8 | n/a | 6,403 | 32.02 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 32+32 / b64 | 1,080 | 1,865 | 9.32 | 144,106 | 159,624 | 1,366 | 1,080 | 0 | 1.417 | -0.047 |
| 32+32 / b32 | n/a | 2,119 | 10.60 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 32+32 / b16 | n/a | 3,561 | 17.80 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 32+32 / b8 | n/a | 6,417 | 32.09 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 7x32 (predecessor, single lane) / b64 | 540 | 3,044 | 15.22 | 172,584 | 155,546 | 1,558 | 540 | 0 | 1.181 | -0.047 |

Latency = isolated-frame core latency (output_valid - frontend_launch, frame 0) from the RTL simulation, microseconds at the 200 MHz (5.000 ns) core clock. Resources and slacks = Vivado 2025.2 out-of-context synthesis (xczu9eg-ffvb1156-2-e, 5.000 ns), before opt/place/route. n/a = not synthesised.
