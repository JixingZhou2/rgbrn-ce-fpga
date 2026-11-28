# Board packet error rate on TGn A-F: TGn-B weights against mixture weights on the ZCU102, MCS3 and MCS7 (pre-registered campaign)

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

On the PS-free test platform, a rule fixed before the first packet selects up to three transition points per profile and MCS
from a 40-packet screening (profile A at MCS7 has none); 200 further packets per point give 24 points and **4,800 packets per weight set**: the mixture-trained weights make **1,909 errors against 2,207** for the TGn-B weights (13.5 % fewer, 95 % channel-bootstrap interval [11.4, 15.6], `cluster_bootstrap/`; 418 packets decoded
only by the mixture weights, 120 only by the TGn-B weights; exact McNemar p = 1.3e-39). The gain follows the delay spread: 33.8 % fewer errors on F, 16.7 % on E and 7.6 % on D, with all eight Holm-significant points on E and F, while profiles A-C change by -4.6 to +5.1 %
with no significant point. The two weight sets run in the same RTL and block design. The campaign was run with the first mixture build (setup slack -0.172 ns); on 2026-11-26 the 4,800 mixture outcomes of the main stage were reproduced,
packet for packet, on a timing-closed mixture build (WNS 0.000 ns, WHS +0.006 ns; [`../board_tc/`](../board_tc/README.md)). The TGn-B build closes at +0.096 ns.

Every number below is read from a file of this folder (cited in brackets) or printed by `check_board_af2.py`.

## Boundary of the claim

* **What is compared.** The unchanged receiver and RG-BRN estimator RTL with two compile-time weight sets: V3 (TGn-B weights, bitstream SHA-256 `B355228FCE9F7C441D0B2ADFA0916A6A5A4A85B7004B35D5E5BBFCC042AEA8C1`, WNS +0.096 ns) and the mixture (A-F) weights. The mixture records of this folder are those of the first mixture build
  (SHA-256 `7BD2762D0AA2FC540FB31DB0FD65ACDBBFAE4084A8D859043EAF5D41AB845E44`, **setup timing not met: WNS -0.172 ns, TNS -165.418 ns, 2,541 failing endpoints**).
  A new weight set is a re-synthesis and re-implementation; architecture, block design and schedule are unchanged. The 480 batches (4,800 packets) of the main stage were run again on a timing-closed implementation of the mixture design (SHA-256 `8A27D850D17E4B309F205B759E4672AE90DAD3624CFD4B9C9AB62DABB067FA93`, WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns, [`../timing_closure/`](../timing_closure/README.md)):
  every packet outcome was identical (0 differences, 1,909 errors; [`../board_tc/`](../board_tc/README.md)), so the unmet setup timing of the first build changed none of them. (The board outcomes were also identical between repeated sessions in the pilot campaign, and the 920 packets that this campaign replays from it gave identical outcomes with both bitstreams of this folder.)
  The screening stage, which selected the points, and the pilot campaign were run with the first build only.
* **What is measured.** Packet error rate of the complete receiver on the board: baseband IQ (TEST-split TGn channels, AWGN, INT16) is written into an on-chip BRAM over JTAG and replayed into the receiver at 20 Msps; a packet is a success when the receiver emits an FCS record with `fcs_ok = 1` in its slot, a packet slot without
  FCS record counts as an error (none occurred in stage M). It is not an over-the-air measurement. LS and the openwifi estimator are not part of this campaign (the simulation counterpart is [`../af_per/`](../af_per/README.md)).
* **Scope of the points.** Only the 24 points that the screening rule selected were measured with 200 packets; the screening itself used 40 packets per point (72 points per weight set). Nothing is said about error floors or high-SNR behaviour beyond the screening; profile A at MCS7 had no transition on the grid
  (SNR 20-36 dB, 0-4 errors of 40 at every point).
* **Packets and statistics.** The 200 main packets of a point (packet indices 40-239) are disjoint from its screening packets (0-39) in channel, noise stream and slot. The MCS3 waveform library holds 200 payload templates, so main indices 200-239 of MCS3 reuse the payloads of templates 0-39 (with their own channel and noise).
  For D and F at MCS3 the main packets 40-199 at 10 and 12 dB are bit-identical to packets of the pilot campaign (a replay, not an independent draw); the pilot is not pooled with this campaign. Pooled p-values treat packets of different points as exchangeable pairs and ignore that packet i shares its channel across the SNR points
  of a profile; the per-point Holm results are the conservative statement. The SNR at PER 0.5 is a linear interpolation between two or three main points, not a fitted curve.
* One ZCU102; one bitstream pair, plus the timing-closed mixture build for the main stage (`../board_tc/`); behaviour over temperature, voltage or further rebuilds was not verified.

## Design (fixed before the first packet) [`DESIGN_FIXED_BEFORE_RESULTS.md`]

The design file was written at 21:08:39 local time on 2026-11-25, the first stimulus was generated at 21:08:58 and the first board session started at 21:09 (the file carries one wording edit at 21:09: the MCS7 grid sentence). Summary:

* **Stage S (screening).** Profiles A-F; MCS3 at 8, 10, 12, 14, 16, 18, 20 dB and MCS7 at 20, 24, 28, 32, 36 dB (72 points); packets 0-39 (4 batches of 10) per point; both bitstreams: 2,880 packets (288 batches) each.
* **Rule for the main points** (`scripts/select_points.py`, applied mechanically, no eye): per profile and MCS with the screening errors e3 (V3) and em (mixture) of 40, a grid point *qualifies* when both PERs are in [0.08, 0.92] (4 to 36 errors of 40). More than 3 qualify: take the 3 whose mean PER is nearest 0.5 (ties: lower SNR);
  2 or 3 qualify: take all; fewer than 2: take the two grid points around the first crossing of 0.5 of the mean PER; no crossing: "no transition on the grid", no main points. The selected points were written to `analysis/selected_points.json` before any main packet was generated.
* **Stage M (main).** 200 further packets (indices 40-239) per selected point and weight set, paired: 24 points, 4,800 packets (480 batches) per bitstream.
* **Sanity before each stage and bitstream.** Five earlier TGn-B batches (MCS3 11 dB b000-b002, MCS7 22 dB b000-b001; IQ cohort asset) are replayed in a separate session; the per-batch FCS_OK counts must equal the recorded outcomes of the earlier campaigns (V3: `5_board/per_campaign/`, per packet as well; mixture:
  `../mixed_weights/per_mixed/`). A failing sanity stops the stage.
* **Analysis** (`scripts/analyze_af2.py`): Wilson 95 % interval per point and weight set; paired 2x2 table per point with the exact two-sided McNemar test (exact binomial sign test of the discordant packets) and **Holm correction over all 24 main points**; pooled counts per profile and MCS and overall with the
  exact Clopper-Pearson interval of the share of discordant packets in favour of the mixture (descriptive, outside the Holm family); the SNR shift at PER 0.5 only where both weight sets bracket 0.5 between adjacent main points; screening data reported separately and never pooled with the main data.
  Every selected point is reported, null results included.

## Results

### Selection by the rule [`analysis/selected_points.csv`, `analysis/screening_by_point.csv`]

| Profile | MCS | Qualifying SNR (dB) | Outcome of the rule | Main points (dB) |
|---|---|---|---|---|
| A | 3 | 8, 10 | 2 qualify: all taken | 8, 10 |
| A | 7 | - | no transition on the grid | none |
| B | 3 | 10, 12 | 2 qualify: all taken | 10, 12 |
| B | 7 | 20, 24 | 2 qualify: all taken | 20, 24 |
| C | 3 | 10, 12 | 2 qualify: all taken | 10, 12 |
| C | 7 | 20, 24 | 2 qualify: all taken | 20, 24 |
| D | 3 | 10, 12 | 2 qualify: all taken | 10, 12 |
| D | 7 | 20, 24, 28 | 3 qualify: all taken | 20, 24, 28 |
| E | 3 | 10, 12 | 2 qualify: all taken | 10, 12 |
| E | 7 | 24 | 1 qualifies: two grid points around the first 0.5 crossing | 20, 24 |
| F | 3 | 12 | 1 qualifies: two grid points around the first 0.5 crossing | 10, 12 |
| F | 7 | 28, 32, 36 | 3 qualify: all taken | 28, 32, 36 |

Screening pooled over the 72 points (2,880 packets per weight set): 768 errors (V3) against 704 (mixture), -8.3 % [`analysis/S_pooled_overall.csv`]; the screening packets are not part of the main analysis.

### Main stage, per point and weight set, paired [`analysis/M_per_by_point.csv`, `analysis/M_paired_by_point.csv`]

Cells: errors of 200 (PER) [Wilson 95 %]. Paired 2x2: both ok / V3 ok only / mixture ok only / both fail. p = exact McNemar; Holm over the 24 points.

| Point | V3 | Mixture | Both ok | V3 only | Mixture only | Both fail | p exact | p Holm |
|---|---|---|---:|---:|---:|---:|---:|---:|
| A MCS3 @ 8 dB | 173 (0.865) [0.811, 0.906] | 170 (0.850) [0.794, 0.893] | 20 | 7 | 10 | 163 | 0.629 | 1 |
| A MCS3 @ 10 dB | 46 (0.230) [0.177, 0.293] | 39 (0.195) [0.146, 0.255] | 153 | 1 | 8 | 38 | 0.0391 | 0.547 |
| B MCS3 @ 10 dB | 73 (0.365) [0.301, 0.434] | 83 (0.415) [0.349, 0.484] | 113 | 14 | 4 | 69 | 0.0309 | 0.463 |
| B MCS3 @ 12 dB | 23 (0.115) [0.078, 0.167] | 22 (0.110) [0.074, 0.161] | 176 | 1 | 2 | 21 | 1 | 1 |
| B MCS7 @ 20 dB | 117 (0.585) [0.516, 0.651] | 123 (0.615) [0.546, 0.680] | 69 | 14 | 8 | 109 | 0.286 | 1 |
| B MCS7 @ 24 dB | 22 (0.110) [0.074, 0.161] | 19 (0.095) [0.062, 0.144] | 176 | 2 | 5 | 17 | 0.453 | 1 |
| C MCS3 @ 10 dB | 104 (0.520) [0.451, 0.588] | 103 (0.515) [0.446, 0.583] | 86 | 10 | 11 | 93 | 1 | 1 |
| C MCS3 @ 12 dB | 26 (0.130) [0.090, 0.184] | 21 (0.105) [0.070, 0.155] | 172 | 2 | 7 | 19 | 0.18 | 1 |
| C MCS7 @ 20 dB | 161 (0.805) [0.745, 0.854] | 163 (0.815) [0.755, 0.863] | 31 | 8 | 6 | 155 | 0.791 | 1 |
| C MCS7 @ 24 dB | 39 (0.195) [0.146, 0.255] | 35 (0.175) [0.129, 0.234] | 158 | 3 | 7 | 32 | 0.344 | 1 |
| D MCS3 @ 10 dB | 123 (0.615) [0.546, 0.680] | 114 (0.570) [0.501, 0.637] | 69 | 8 | 17 | 106 | 0.108 | 1 |
| D MCS3 @ 12 dB | 32 (0.160) [0.116, 0.217] | 32 (0.160) [0.116, 0.217] | 164 | 4 | 4 | 28 | 1 | 1 |
| D MCS7 @ 20 dB | 178 (0.890) [0.839, 0.926] | 165 (0.825) [0.766, 0.871] | 17 | 5 | 18 | 160 | 0.0106 | 0.17 |
| D MCS7 @ 24 dB | 56 (0.280) [0.222, 0.346] | 52 (0.260) [0.204, 0.325] | 135 | 9 | 13 | 43 | 0.523 | 1 |
| D MCS7 @ 28 dB | 18 (0.090) [0.058, 0.138] | 13 (0.065) [0.038, 0.108] | 181 | 1 | 6 | 12 | 0.125 | 1 |
| E MCS3 @ 10 dB | 147 (0.735) [0.670, 0.791] | 123 (0.615) [0.546, 0.680] | 44 | 9 | 33 | 114 | 0.000272 | 0.00462 |
| E MCS3 @ 12 dB | 42 (0.210) [0.159, 0.272] | 24 (0.120) [0.082, 0.172] | 158 | 0 | 18 | 24 | 7.63e-06 | 0.000145 |
| E MCS7 @ 20 dB | 198 (0.990) [0.964, 0.997] | 191 (0.955) [0.917, 0.976] | 1 | 1 | 8 | 190 | 0.0391 | 0.547 |
| E MCS7 @ 24 dB | 93 (0.465) [0.397, 0.534] | 62 (0.310) [0.250, 0.377] | 103 | 4 | 35 | 58 | 3.35e-07 | 7.04e-06 |
| F MCS3 @ 10 dB | 185 (0.925) [0.880, 0.954] | 162 (0.810) [0.750, 0.858] | 9 | 6 | 29 | 156 | 0.000117 | 0.0021 |
| F MCS3 @ 12 dB | 87 (0.435) [0.368, 0.504] | 57 (0.285) [0.227, 0.351] | 108 | 5 | 35 | 52 | 1.38e-06 | 2.77e-05 |
| F MCS7 @ 28 dB | 111 (0.555) [0.486, 0.622] | 52 (0.260) [0.204, 0.325] | 89 | 0 | 59 | 52 | 3.47e-18 | 8.33e-17 |
| F MCS7 @ 32 dB | 74 (0.370) [0.306, 0.439] | 37 (0.185) [0.137, 0.245] | 124 | 2 | 39 | 35 | 7.84e-10 | 1.8e-08 |
| F MCS7 @ 36 dB | 79 (0.395) [0.330, 0.464] | 47 (0.235) [0.182, 0.298] | 117 | 4 | 36 | 43 | 1.86e-07 | 4.09e-06 |

With the Holm correction over the 24 points **eight points are significant, all in favour of the mixture weights**: E MCS3 at 10 and 12 dB, E MCS7 at 24 dB, F MCS3 at 10 and 12 dB, F MCS7 at 28, 32 and 36 dB. At F MCS7 the mixture weights make 136 errors against 264 in 600 packets,
and no point of A, B, C or D is significant after the correction (the smallest adjusted p is 0.17, D MCS7 at 20 dB). The mixture is higher than V3 on B at MCS3 (10 dB: 83 against 73 errors; p = 0.0309 unadjusted, 0.463 adjusted).

### Per profile and MCS, pooled over the main points of that profile and MCS [`analysis/M_pooled_by_profile_mcs.csv`]

Discordant split = share of the discordant packets decoded only by the mixture weights, with the exact Clopper-Pearson 95 % interval; p = exact McNemar on the pooled discordant packets (descriptive; not in the Holm family); SNR shift = SNR at PER 0.5 of the mixture minus that of V3
(negative: the mixture needs less SNR).

| Profile | MCS | Points | Packets | V3 errors | Mixture errors | Change | V3 only / mixture only | Share for mixture [CP 95 %] | p pooled | SNR shift (dB) |
|---|---|---:|---:|---:|---:|---:|---|---|---:|---|
| A | MCS3 | 2 | 400 | 219 | 209 | -4.6 % | 8 / 18 | 0.692 [0.482, 0.857] | 0.0755 | -0.08 |
| A | MCS7 | 0 | 0 | - | - | - | - | - | - | no transition on the grid |
| B | MCS3 | 2 | 400 | 96 | 105 | 9.4 % | 15 / 6 | 0.286 [0.113, 0.522] | 0.0784 | empty |
| B | MCS7 | 2 | 400 | 139 | 142 | 2.2 % | 16 / 13 | 0.448 [0.264, 0.643] | 0.711 | 0.17 |
| C | MCS3 | 2 | 400 | 130 | 124 | -4.6 % | 12 / 18 | 0.600 [0.406, 0.773] | 0.362 | -0.03 |
| C | MCS7 | 2 | 400 | 200 | 198 | -1.0 % | 11 / 13 | 0.542 [0.328, 0.744] | 0.839 | -0.03 |
| D | MCS3 | 2 | 400 | 155 | 146 | -5.8 % | 12 / 21 | 0.636 [0.451, 0.796] | 0.163 | -0.16 |
| D | MCS7 | 3 | 600 | 252 | 230 | -8.7 % | 15 / 37 | 0.712 [0.569, 0.829] | 0.00319 | -0.26 |
| E | MCS3 | 2 | 400 | 189 | 147 | -22.2 % | 9 / 51 | 0.850 [0.734, 0.929] | 3.09e-08 | -0.43 |
| E | MCS7 | 2 | 400 | 291 | 253 | -13.1 % | 5 / 43 | 0.896 [0.773, 0.965] | 1.37e-08 | -0.91 |
| F | MCS3 | 2 | 400 | 272 | 219 | -19.5 % | 11 / 64 | 0.853 [0.753, 0.924] | 3.11e-10 | -0.55 |
| F | MCS7 | 3 | 600 | 264 | 136 | -48.5 % | 6 / 134 | 0.957 [0.909, 0.984] | 1.41e-32 | empty (no bracket for both weight sets) |

SNR shifts [`analysis/M_snr_shift.csv`] exist only where both weight sets bracket 0.5 between adjacent main points; for F MCS7 only V3 does (29.19 dB), B MCS3 has no bracket for either weight set.

### Overall and per profile over both MCS [`analysis/M_pooled_overall.csv`]

| Scope | Points | Packets | V3 errors (PER) | Mixture errors (PER) | Change | V3 only / mixture only | Share for mixture [CP 95 %] | p pooled |
|---|---:|---:|---|---|---|---|---|---:|
| all main points | 24 | 4,800 | 2,207 (0.460) | 1,909 (0.398) | -13.5 % | 120 / 418 | 0.777 [0.739, 0.811] | 1.31e-39 |
| MCS3 main points | 12 | 2,400 | 1,061 (0.442) | 950 (0.396) | -10.5 % | 67 / 178 | 0.727 [0.666, 0.781] | 8.51e-13 |
| MCS7 main points | 12 | 2,400 | 1,146 (0.477) | 959 (0.400) | -16.3 % | 53 / 240 | 0.819 [0.770, 0.861] | 1.39e-29 |
| profile A (both MCS) | 2 | 400 | 219 (0.547) | 209 (0.522) | -4.6 % | 8 / 18 | 0.692 [0.482, 0.857] | 0.0755 |
| profile B | 4 | 800 | 235 (0.294) | 247 (0.309) | +5.1 % | 31 / 19 | 0.380 [0.247, 0.528] | 0.119 |
| profile C | 4 | 800 | 330 (0.412) | 322 (0.403) | -2.4 % | 23 / 31 | 0.574 [0.432, 0.708] | 0.341 |
| profile D | 5 | 1,000 | 407 (0.407) | 376 (0.376) | -7.6 % | 27 / 58 | 0.682 [0.572, 0.779] | 0.00102 |
| profile E | 4 | 800 | 480 (0.600) | 400 (0.500) | -16.7 % | 14 / 94 | 0.870 [0.792, 0.927] | 1.01e-15 |
| profile F | 5 | 1,000 | 536 (0.536) | 355 (0.355) | -33.8 % | 17 / 198 | 0.921 [0.876, 0.953] | 2.73e-40 |

### Channel-cluster bootstrap [`cluster_bootstrap/cluster_bootstrap.json`; `scripts/cluster_bootstrap.py`]

Packet index i of a profile uses the same channel at every SNR point and both MCS, so the 4,800 packet pairs form 1,200 channel clusters (one profile and packet index). Resampling the clusters (20,000 resamples, seed 20261125) gives the interval of the pooled error reduction
that Sec. VI-G prints: **13.5 %, 95 % interval [11.4, 15.6]** (stratified by profile: [11.6, 15.4]). By cluster, the mixture weights have fewer errors than V3 in 306 clusters, more in 98 and the same number in 796 (two-sided sign test p = 5.3e-26). Per profile: A 4.57 % [0.00, 8.96], B -5.11 % [-11.61, 0.74],
C 2.42 % [-2.15, 6.63], D 7.62 % [3.45, 11.71], E 16.67 % [12.88, 20.44], F 33.77 % [29.09, 38.48] (positive = fewer errors with the mixture weights). This analysis was added after the campaign (it is not part of the design file).

### Sanity, counters and replay

* Sanity replays (four sessions, `raw/*_sanity_*`): FCS_OK per batch equal to the earlier campaigns in 5 of 5 batches for both bitstreams (V3: 10, 9, 8, 8, 9; mixture: 10, 7, 8, 8, 8, so the two bitstreams carry different weights), and 40 of 40 per-packet flags of V3 equal to the recorded ones.
* Counters of stage M [`analysis/M_counters.csv`]: 480 batches and 4,800 packets per bitstream, FCS_OK 2,593 (V3) and 2,891 (mixture), UNDERFLOW 0, DROPS 0, no batch with PKTS < 10, no status other than PASS, no mismatch between the per-batch counters and the per-packet flags.
  In stage S [`analysis/S_counters.csv`] five batches per bitstream reported PKTS = 9: the same five batches of profile B with both bitstreams (packet slot 18 of B at MCS3 18 and 20 dB and MCS7 28, 32, 36 dB, a packet that was not detected); each counts as an error and the sessions are marked FAIL by the driver for that reason only.
* Replay of the pilot campaign [`analysis/replay_vs_campaign1.csv`]: 920 packets of D and F (MCS3, 10 / 12 / 14 / 16 dB) are bit-identical to packets of the pilot campaign; their outcomes agree with both bitstreams (0 and 0 differences). The board is deterministic at the packet level.
* Wall clock of the sessions [`raw/*/summary.json`]: each session programs the bitstream once (24-28 s) and runs its batches; stage S 585 s and stage M 820 s in total for the eight sessions (one programming each; campaign sessions 257-260 s for 288 batches, 367-376 s for 480 batches).

## Pilot campaign (campaign 1) [`pilot_campaign1/`]

Before this campaign the same procedure was run once with a smaller design (design file `pilot_campaign1/DESIGN_FIXED_BEFORE_RESULTS.md`, written at 20:43 on 2026-11-25 before the first packet): MCS3 only, profiles F (10, 12, 14, 15, 16 dB) and D (10, 12, 14, 15 dB), 200 packets per point (seven primary points, two anchors),
points chosen by extrapolating the C++ pilot of `../af_per/`. Results [`pilot_campaign1/analysis/`]: over the seven primary points (1,400 packets) the mixture weights fail 395 packets (PER 0.282) against 484 (0.346) for V3; of 137 discordant packets 113 are decoded only by the mixture weights (exact McNemar p = 5.25e-15);
F 315 -> 241 errors of 800, D 169 -> 154 of 600. The board agrees with the XSim / C++ pilot on the 90 shared packets per weight set in 90 of 90 (V3) and 88 of 90 (mixture) cases. Repeat sessions in reverse order gave identical packet outcomes (0 and 0 differences). In that campaign `hw_server` was found stopped and was started by the driver.
Its analysis files are recorded here; its driver scripts and raw sessions are not shipped (same procedure as above; the pilot was analysed by its own scripts). The check recomputes its pooled headline numbers from `pilot_campaign1/analysis/packet_outcomes_v3_mixed.csv`.

## Commands (repository root, Python 3.11+)

Without a board (a few seconds; standard library, plus numpy for the channel-permutation and cluster-bootstrap checks, which are skipped without it; nothing touches Vivado or hardware):

```powershell
python -B 6_experiments/board_af2/check_board_af2.py     # RECORDED.sha256; session hashes and counters; sanity replays; the selection rule re-run on the screening sessions; the seeded channel permutation of the stimulus generator against the 7,680 planned packets (numpy); the analysis re-run on all eight sessions and compared with the recorded analysis; headline numbers; pilot numbers
# the same steps by hand, writing only below work/:
python -B 6_experiments/board_af2/scripts/select_points.py 6_experiments/board_af2/raw/S_campaign_v3 6_experiments/board_af2/raw/S_campaign_mixed --out work/board_af2_check
python -B 6_experiments/board_af2/scripts/analyze_af2.py M 6_experiments/board_af2/raw/M_campaign_v3 6_experiments/board_af2/raw/M_campaign_mixed --root 6_experiments/board_af2 --out work/board_af2_check
```

A new board campaign (ZCU102 on JTAG, Vivado 2025.2; **one JTAG client at a time**). Nothing in these scripts power-cycles, resets or re-flashes the board: each session programs the PL with the bitstream it is given once, writes PL BRAM and AXI registers only (never the ARM DAP), and ends.
The driver follows the conventions of [`../../5_board/README.md`](../../5_board/README.md): tools from `$env:VIVADO` and `$env:RGBRN_JTAG_SERIAL`, outputs below `work/board_af2/`, an existing output directory is refused, every Vivado call is under a hard timeout, `hw_server` is started only if it is not running and then stopped again.

```powershell
python -B tools/fetch_assets.py --extract --only tgn_af_banks                # TEST splits of the A-F banks
python -B tools/fetch_assets.py --extract --only iq_cohort_8x200             # IQ batches of the sanity replays
python -B 1_dataset_generation/system_iq/prepare_tgnb_system_assets.py --out work/system_tgnb300_assets               # MATLAB: waveform libraries (MCS7, then the paired MCS3 library)
python -B 1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py --out work/system_tgnb_mcs3_200_assets
python -B 6_experiments/board_af2/scripts/gen_cohorts_af2.py S               # 288 stimuli, work/board_af2/plans/stageS_cases.json (20-35 s as recorded); compare the stimulus SHA-256 values with plans/stageS_cases.json
python -B 6_experiments/board_af2/scripts/run_board_campaign.py --cases 6_experiments/board_af2/plans/stageS_cases.json --name check --outdir work/board_af2_prep --prepare-only   # validates every stimulus, no Vivado
powershell -File 6_experiments/board_af2/scripts/run_stage.ps1 -Stage S      # per bitstream: sanity session, gate, campaign (about 10 minutes for both bitstreams)
python -B 6_experiments/board_af2/scripts/select_points.py work/board_af2/raw/S_campaign_v3 work/board_af2/raw/S_campaign_mixed
python -B 6_experiments/board_af2/scripts/gen_cohorts_af2.py M work/board_af2/analysis/selected_points.json    # 480 stimuli
powershell -File 6_experiments/board_af2/scripts/run_stage.ps1 -Stage M      # about 14 minutes for both bitstreams
python -B 6_experiments/board_af2/scripts/analyze_af2.py S work/board_af2/raw/S_campaign_v3 work/board_af2/raw/S_campaign_mixed
python -B 6_experiments/board_af2/scripts/analyze_af2.py M work/board_af2/raw/M_campaign_v3 work/board_af2/raw/M_campaign_mixed
python -B 6_experiments/board_af2/scripts/compare_campaign1.py
```

`run_stage.ps1` exits 2 when the sanity gate of a bitstream fails (the sanity session must end with status PASS, record all five batches and match the recorded outcomes) and 1 when a campaign session times out, ends with an error, records fewer batches than planned, or has status FAIL for any other failure than a packet count (the driver records a row also for a batch that ended in a DMA, JTAG or read-back error); a campaign session of status FAIL whose failed batches all report only a packet count (`PKTS=9 (want 10)`, a packet that was not detected, as in the recorded stage S) only warns. Every raw output folder must be new (remove it, or pass another `-Root` that holds the case lists in `plans/`); `-SkipSanityV3` reuses the V3 sanity session of an earlier run and gates on its result again.

**Bitstreams (AMD IP).** No bitstream, checkpoint or XSA is part of this repository. The receiver contains the AMD Viterbi decoder IP; bitstreams that contain it are not distributed, so the two bitstream entries of `release/ASSETS.md`
(`bitstream_v3_full_200`, `bitstream_mixed_af_200`) are marked withheld (`NOTICE.md`, section 4). Rebuild them from the RTL with **your own** AMD licence: `build_zcu102_jtag.tcl -weights v3` and `build_zcu102_jtag_mixed_20261124.tcl -weights mixed`
(commands in `release/ASSETS.md`, flow in `4_fpga/README.md`; hours each, the recorded TGn-B build took about 3 h). A rebuild is functionally equivalent but not byte-identical and must be measured again; the recorded results belong to the exact files with the SHA-256 values above (`run_board_campaign.py --expect-bit-sha256` binds a session to one of them;
the SHA-256 of the file used is written to every `summary.json`). The first mixture build misses setup timing (WNS -0.172 ns); the timing-closed implementation of the same design (`../timing_closure/`) was run with the main-stage stimuli of this folder (`../board_tc/`).

What a repeat needs: a ZCU102, a JTAG cable, Vivado 2025.2 with the hardware manager, the two bitstreams, MATLAB (WLAN Toolbox) for the waveform libraries or an equivalent stimulus set, the asset `tgn_af_banks` (300 MiB) and `iq_cohort_8x200` (14 MiB). The generated stimuli of both stages are 158 MB (1,536 files) and are regenerated, not shipped.

## Files

| File | Content |
|---|---|
| `DESIGN_FIXED_BEFORE_RESULTS.md` | the design, written before any packet (see above) |
| `scripts/gen_cohorts_af2.py` | stimulus cohorts of stage S / M (imports `../af_per/scripts/af_stimuli.py` unchanged) |
| `scripts/select_points.py` | the mechanical selection rule |
| `scripts/run_board_campaign.py`, `scripts/run_stage.ps1` | board driver (one Vivado hw_axi session per bitstream; REC_MASK 0x04) and the stage runner (sanity, gate, campaign for both bitstreams) |
| `scripts/cluster_bootstrap.py`, `cluster_bootstrap/cluster_bootstrap.json` | channel-cluster bootstrap and sign test of the stage-M outcomes |
| `scripts/sanity_check.py`, `scripts/analyze_af2.py`, `scripts/compare_campaign1.py` | sanity comparison; per-point, paired, pooled, Holm, Clopper-Pearson, SNR-shift analysis; replay comparison with the pilot |
| `check_board_af2.py` | the board-free check |
| `plans/stageS_cases.json`, `plans/stageM_cases.json` | the case lists: per batch the stimulus path (below `work/board_af2`), its SHA-256, the packet manifest SHA-256, packet, waveform and channel identifiers |
| `raw/<session>/` | per session (`S_campaign_{v3,mixed}`, `M_campaign_{v3,mixed}`, `{S,M}_sanity_{v3,mixed}`): `board_per_batches.csv` (counters per batch), `fcs_flags.csv` (one row per packet), `board_per_runs.jsonl` (the driver's per-batch log), `summary.json` (command, bitstream and probe-file hashes, Vivado result), `sanity_check.json` |
| `analysis/` | the outputs of the analysis: `S_*`, `M_*` (per point, paired, pooled, SNR shift, counters, 4,800 / 2,880 packet outcomes), `analysis_{S,M}.json`, `screening_by_point.csv`, `selected_points.{csv,json}`, `replay_vs_campaign1.{csv,json}` |
| `pilot_campaign1/` | design and analysis outputs of the pilot campaign |
| `RECORDED.sha256` | SHA-256 of every recorded file above |

Not shipped: the stimuli and IQ word files (158 MB and 130 MB), the per-batch FCS record exports (`records/*.txt`, the source of `fcs_flags.csv`), the Vivado and hardware-manager logs, the job files (`job.json`, 0.2-0.4 MB each), the pilot's scripts and raw sessions. Workstation paths inside the recorded JSON appear as `<WS>/...` placeholders and the JTAG cable serial as `<JTAG_SERIAL>`;
the stimulus paths of the case lists are rewritten to `work/board_af2/...`.

## Differences to the scripts of the campaign

The scripts are the campaign's files after `tools/scrub_paths.py`, with lookups instead of workstation paths (repository root, `5_board/harness` for `hwaxi_run`, `board_case` and the Tcl runner, which the campaign took unchanged from the 2026-11-21 harness directories; run directory `work/board_af2`) and these changes that touch no computation:
`run_board_campaign.py` stops an `hw_server` that it started itself (the campaign driver left it running; in the recorded main campaign `hw_server` was already running in every session and the driver started none), takes the cable from `$env:RGBRN_JTAG_SERIAL`, resolves stimulus paths as the harness does, refuses any existing output directory (the campaign driver refused a non-empty one), and has `--prepare-only` and `--expect-bit-sha256`;
the analysis scripts take `--root` and `--out` (never the recorded folder); `sanity_check.py` reads the reference outcomes from the tracked records of `5_board/per_campaign/` and `../mixed_weights/` (it refuses an output inside the tracked tree, such as a recorded session folder, without `--overwrite-recorded`); `run_stage.ps1` takes the bitstream locations from `5_board/bitstreams/` or parameters. The board-free parts were run on the recorded files; the board driver and the stage runner were
checked for syntax and command line only (no Vivado, no board in this packaging pass).

## Not verified

* Any board session of this folder was **not repeated** for this repository; the recorded raw files are those of the 2026-11-25 sessions (the check re-derives everything from them). The later run of the main stage on the timing-closed mixture build is a separate record (`../board_tc/`).
* The screening stage on a timing-closed mixture build (only the main stage, five sanity batches and three CSI read-back cases were run on it, `../board_tc/`); other boards, temperatures, voltages or rebuilds; profiles and MCS points outside the screening-selected region; the stimuli regeneration (it needs MATLAB-generated libraries and the A-F banks; the SHA-256 values in the case lists are the yardstick).
