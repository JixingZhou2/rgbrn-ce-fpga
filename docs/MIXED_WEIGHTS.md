# Mixed A-F weights on the board

## Final PS-containing experiment

Both weight sets were routed on the same ZCU102 PS/DMA receiver design before the board replay.
V3 closed at +0.029 ns setup and +0.006 ns hold slack. Mixed closed at +0.022 ns setup
and +0.010 ns hold slack. The 24 main-stage points used 4,800 paired packets per weight set.
The mixed weights reduced errors from 2,207 to 1,909, a 13.5% reduction (95% paired channel-bootstrap
interval [11.43%, 15.57%]). All 3,840 mixed-weight CSI words matched the RTL captures.
See the [PS campaign guide and recorded results](../5_board/ps/README.md) and
[board rebuild instructions](../4_fpga/README.md).

## Earlier PS-free experiments

Question: can the weights adapted to the TGn A-F mixture ([`TGN_AF.md`](TGN_AF.md)) be built into the same hardware and verified on the ZCU102?
Full records: [`6_experiments/mixed_weights`](../6_experiments/mixed_weights/README.md) (first build), [`timing_closure`](../6_experiments/timing_closure/README.md)
(timing-closed implementation), [`board_tc`](../6_experiments/board_tc/README.md) (board run of that implementation) and
[`board_af2`](../6_experiments/board_af2/README.md) (the A-F board campaign).

## What was done

Only the six parameter images change (`hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af/`, exported from the `mixed_af` checkpoint,
SHA-256 `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480`); RTL, block design and board harness stay as they are. The weights are compile-time
constants, so the design is synthesised and implemented again (`.\run.ps1 build-board-psfree -Weights mixed`, script `build_zcu102_jtag_mixed_20261124.tcl`) and
programmed over JTAG into the same PS-free platform. The bitstreams embed AMD IP and are not distributed ([`NOTICE.md`](../NOTICE.md), section 4); their names,
sizes and SHA-256 values are listed in [`5_board/bitstreams/ASSETS.md`](../5_board/bitstreams/ASSETS.md).

## Two builds of the mixture weights

| | First build (2026-11-24) | Timing-closed build (2026-11-26) |
|---|---|---|
| Implementation | the one-command flow above | the `opt_design` checkpoint of the first build, placed and routed again ([`timing_closure`](../6_experiments/timing_closure/README.md)) |
| Bitstream SHA-256 | `7bd2762d0aa2fc540fb31db0fd65acdbbfae4084a8d859043eaf5d41ab845e44` (catalogue entry `bitstream_mixed_af_200`) | `8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93` (no release archive) |
| Setup at the 200 MHz CE clock | **not met**: WNS -0.172 ns, TNS -165.418 ns, 2,541 failing endpoints | met: WNS 0.000 ns, 0 failing endpoints |
| Hold and pulse width | WHS +0.010 ns | WHS +0.006 ns, WPWS +0.500 ns |
| All user constraints met at 200 / 100 MHz | no | yes (TGn-B build, for comparison: yes, WNS +0.096 ns) |

## Board results

The A-F main-stage outcomes (4,800 packets) were first produced with the first build and then reproduced on the timing-closed build. The earlier analysis attributes the board result
and the CSI read-back of the mixture design to a timing-closed build (Sec. I, Sec. VI-G, Sec. VII).

| Item | First build | Timing-closed build |
|---|---|---|
| CSI read-back, 3 cases x 1,280 words | 0 payload and 0 sample-index mismatches; the board stream equals the mixed-weight RTL stream (2026-11-24) | the same three cases: 3,840 words, 0 mismatches against the mixed-weight RTL capture; each full stream of 2,701 64-bit records is byte-identical to the mixed-weight RTL record probe and to the read-back of the first build (2026-11-26) |
| TGn A-F campaign, main stage, 4,800 packets per weight set | 1,909 errors against 2,207 for the TGn-B weights (2026-11-25) | the same stimuli: all 4,800 packet outcomes equal (0 differences), 1,909 errors (2026-11-26) |
| PER at three TGn-B points x 200 packets | MCS3 11 dB 0.210 (V3 0.175, C++ 0.155); MCS7 20 dB 0.515 (V3 0.510, C++ 0.490); MCS7 22 dB 0.215 (V3 0.205, C++ 0.200); all inside the Wilson 95 % intervals of the V3 run and of the C++ reference (2026-11-24) | not repeated; 5 of the 60 batches replayed as a sanity check, FCS-OK counts equal |

## Further records of the first build (2026-11-24)

All numbers are from the JSON files named in the experiment README.

| Item | Result |
|---|---|
| MEM binding | the six MEM files of the build are byte-identical to the mixed export; all six differ from the V3 set |
| Build resources | 218,012 CLB LUT, 219,186 CLB registers, 1,748 DSP48E2, 1,087 RAMB18, 146 RAMB36 (V3 build: 217,928 / 218,881 / 1,731 / 1,087 / 146) |
| The comparison is not trivial | the mixed weights change 509 / 515 / 517 of 1,280 H words (39.8 / 40.2 / 40.4 %) relative to the V3 weights |

"Same hardware" means the same RTL, interfaces, block design and schedule; resources differ slightly (first build: +84 LUT, +305 FF, +17 DSP48E2 against the V3 build).

## Boundaries

* Each result belongs to the exact bitstream named in its column.
* The screening stage of the A-F campaign (which selected its 24 points), the pilot campaign and the PER at the three TGn-B points were measured with the first build only.
* The one-command wrappers run the flow of the first build, whose recorded run missed setup timing; the timing-closed build needed the additional implementation flow of
  [`timing_closure`](../6_experiments/timing_closure/README.md). Implementation results differ between machines and runs: read the timing report of your own build.

## Reproduce

```powershell
.\run.ps1 mixed                         # offline: weight difference, CE read-back analysis, PER analysis, RTL support (first build; seconds)
.\run.ps1 exp-timing-closure            # offline: consistency check of the recorded implementation attempts
.\run.ps1 build-board-psfree -Weights mixed -Print     # the rebuild command (Vivado 2025.2 + Viterbi licence; hours, the recorded TGn-B build took about 3 h)
.\run.ps1 mixed -Board -Print           # the board steps of the first build: case lists, CE read-back, PER (needs the ZCU102, your build and the IQ cohort)
```

The board run of a timing-closed build (A-F stage M, sanity batches, CSI read-back) is described in [`board_tc`](../6_experiments/board_tc/README.md).
The offline analyses reproduce the recorded numbers (509 / 515 / 517 differing words, 3 x 1,280 words without mismatch, the PER table); only workstation paths and
a few input digests of removed files differ from the tracked JSON.
