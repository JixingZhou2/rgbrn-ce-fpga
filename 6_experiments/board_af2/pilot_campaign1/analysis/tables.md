### Per point and weight set
| point | role | V3 errors/200 | V3 PER [Wilson 95%] | mixture errors/200 | mixture PER [Wilson 95%] | PER difference (mixture - V3) |
|---|---|---:|---|---:|---|---:|
| F 10 dB | primary | 186 | 0.930 [0.886, 0.958] | 164 | 0.820 [0.761, 0.867] | -0.110 |
| F 12 dB | primary | 89 | 0.445 [0.378, 0.514] | 59 | 0.295 [0.236, 0.362] | -0.150 |
| F 14 dB | primary | 29 | 0.145 [0.103, 0.200] | 12 | 0.060 [0.035, 0.102] | -0.085 |
| F 15 dB | anchor | 14 | 0.070 [0.042, 0.114] | 8 | 0.040 [0.020, 0.077] | -0.030 |
| F 16 dB | primary | 11 | 0.055 [0.031, 0.096] | 6 | 0.030 [0.014, 0.064] | -0.025 |
| D 10 dB | primary | 127 | 0.635 [0.566, 0.699] | 118 | 0.590 [0.521, 0.656] | -0.045 |
| D 12 dB | primary | 33 | 0.165 [0.120, 0.223] | 32 | 0.160 [0.116, 0.217] | -0.005 |
| D 14 dB | primary | 9 | 0.045 [0.024, 0.083] | 4 | 0.020 [0.008, 0.050] | -0.025 |
| D 15 dB | anchor | 6 | 0.030 [0.014, 0.064] | 4 | 0.020 [0.008, 0.050] | -0.010 |

### Paired V3 vs mixture per point
| point | both ok | V3 ok only | mixture ok only | both fail | exact McNemar p | Holm p (7 primary) | Holm p (all 9) |
|---|---:|---:|---:|---:|---:|---:|---:|
| F 10 dB (primary) | 7 | 7 | 29 | 157 | 3.13e-04 | 0.0016 | 0.0022 |
| F 12 dB (primary) | 105 | 6 | 36 | 53 | 2.83e-06 | 1.98e-05 | 2.55e-05 |
| F 14 dB (primary) | 171 | 0 | 17 | 12 | 1.53e-05 | 9.16e-05 | 1.22e-04 |
| F 15 dB (anchor) | 186 | 0 | 6 | 8 | 0.0312 | - | 0.1875 |
| F 16 dB (primary) | 189 | 0 | 5 | 6 | 0.0625 | 0.2500 | 0.3125 |
| D 10 dB (primary) | 65 | 8 | 17 | 110 | 0.1078 | 0.2500 | 0.3233 |
| D 12 dB (primary) | 164 | 3 | 4 | 29 | 1.0000 | 1.0000 | 1.0000 |
| D 14 dB (primary) | 191 | 0 | 5 | 4 | 0.0625 | 0.2500 | 0.3125 |
| D 15 dB (anchor) | 193 | 1 | 3 | 3 | 0.6250 | - | 1.0000 |

### Pooled
| scope | packets | V3 errors (PER) | mixture errors (PER) | V3 ok only | mixture ok only | exact McNemar p | share of discordant pairs favouring mixture [exact 95%] |
|---|---:|---|---|---:|---:|---:|---|
| primary 7 points (F10,12,14,16 + D10,12,14) | 1400 | 484 (0.346) | 395 (0.282) | 24 | 113 | 5.25e-15 | 0.825 [0.751, 0.884] |
| all 9 points (primary + anchors F15, D15) | 1800 | 504 (0.280) | 407 (0.226) | 25 | 122 | 1.58e-16 | 0.830 [0.759, 0.887] |
| F primary 4 points | 800 | 315 (0.394) | 241 (0.301) | 13 | 87 | 1.31e-14 | 0.870 [0.788, 0.929] |
| D primary 3 points | 600 | 169 (0.282) | 154 (0.257) | 11 | 26 | 0.0201 | 0.703 [0.530, 0.841] |
| F all 5 points | 1000 | 329 (0.329) | 249 (0.249) | 13 | 93 | 4.54e-16 | 0.877 [0.799, 0.933] |
| D all 4 points | 800 | 175 (0.219) | 158 (0.198) | 12 | 29 | 0.0115 | 0.707 [0.545, 0.839] |

### Board vs pilot on the shared packets
| point | weights | shared packets | board = pilot | both ok | both fail | board ok / pilot fail | board fail / pilot ok |
|---|---|---:|---:|---:|---:|---:|---:|
| F 12 | v3 | 25 | 25 (1.000) | 13 | 12 | 0 | 0 |
| F 15 | v3 | 25 | 25 (1.000) | 22 | 3 | 0 | 0 |
| D 12 | v3 | 25 | 25 (1.000) | 18 | 7 | 0 | 0 |
| D 15 | v3 | 15 | 15 (1.000) | 14 | 1 | 0 | 0 |
| F 12 | mixed | 25 | 24 (0.960) | 15 | 9 | 1 | 0 |
| F 15 | mixed | 25 | 24 (0.960) | 23 | 1 | 0 | 1 |
| D 12 | mixed | 25 | 25 (1.000) | 18 | 7 | 0 | 0 |
| D 15 | mixed | 15 | 15 (1.000) | 14 | 1 | 0 | 0 |
| ALL SHARED | v3 | 90 | 90 (1.000) | 67 | 23 | 0 | 0 |
| ALL SHARED | mixed | 90 | 88 (0.978) | 70 | 18 | 1 | 1 |
| ALL SHARED | all | 360 | 356 (0.989) | 274 | 82 | 2 | 2 |

### Counters
| bitstream | batches | packets (PKTS) | FCS_OK | UNDERFLOW | DROPS | batches with status != PASS | batches with PKTS < 10 | records | flag rows = 10 x batches | counter vs flag mismatches |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| v3 | 180 | 1800 | 1296 | 0 | 0 | 0 | 0 | 1980 | 1800 | 0 |
| mixed | 180 | 1800 | 1393 | 0 | 0 | 0 | 0 | 1980 | 1800 | 0 |
