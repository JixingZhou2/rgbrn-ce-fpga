# Design of the board A-F replay (fixed BEFORE any board result was looked at)

Written 2026-11-25 20:43 local time (UTC-5). At this time no packet of this campaign has been run on the board and no
board result of profile D/F exists; the only inputs read are the C++/xsim pilot (`verification/tcas1_new_af_per_20261125`,
`summary.csv`, `README.md`) and the earlier board campaigns on TGn-B.

## What is compared

Board packet error rate (PER) of the unchanged receiver + RG-BRN estimator RTL with two weight sets:
* `V3`    = TGn-B-trained weights, bitstream `openwifi-hw-cf2r2/results/jtag_full_200/zcu102_jtag_full.bit` (timing closed, WNS +0.096 ns)
* `mixed` = mixture-trained (A-F) weights, bitstream `openwifi-hw-cf2r2/results/jtag_mixed_200/zcu102_jtag_full.bit`
  (functional rebuild, **WNS -0.172 ns, timing not closed**; its CSI read-back was bit-exact against the mixed-weight RTL on 3 cases)

on the IDENTICAL packet cohorts (paired packets).

## Cohorts

Generated with the pilot's own generator (`scripts/af_stimuli.py`, imported unchanged from the pilot directory):
TEST split of the A-F channel banks, packet i uses channel `perm_p[i]`, MCS3 template i (HT-MF, 124-byte payload + CRC32,
PSDU 128 bytes), noise `_rng(20261125, "tgn-af-per-v1", "main", profile, 3, i, snr, "noise")`, SNR = received active-packet
power / injected AWGN variance before the ADC, INT16 round + saturate, stride 2100 samples. Packets 0..199 of each point; the
pilot packets (0..24 at F12, F15, D12; 0..14 at D15) are therefore the first packets of the same cohorts.
Each board batch = 10 consecutive packets (21,000 samples), 20 batches per point.

## SNR points (a priori, from the pilot)

Pilot PER (15-25 packets, `summary.csv`): F 12 dB 0.40-0.52, F 15 dB 0.04-0.20, F 18 dB 0.07 (floor), F 21 dB 0-0.07;
D 12 dB 0.28-0.40, D 15 dB 0.07-0.13. The pilot did not simulate 10, 14, 16 dB: those points are extrapolations by the
log-PER slope of the pilot (about a factor 1.9 per dB on F).

| profile | primary design points (pooled, Holm family) | expected PER from the pilot |
|---|---|---|
| F | 10, 12, 14, 16 dB | about 0.7-0.8, 0.45, 0.15, 0.05 |
| D | 10, 12, 14 dB | about 0.5, 0.28, 0.12 |

Additional a-priori ANCHOR points, chosen only because they carry the pilot's largest overlap (25 and 15 pilot packets with
both weight sets) so that the board-versus-pilot outcome comparison has more shared packets: **F 15 dB and D 15 dB**.
They are reported per point; the primary pooled analysis and the Holm family are the 7 primary points; a secondary pooled
number over all 9 points is also given. No point is dropped or replaced: no pilot point is clearly outside the useful
range (F 16 dB, the tail point, is expected at PER of about 0.05 and is kept as the brief requires; it is listed as tail).

200 packets per point and weight set: 9 points x 200 = 1,800 packets per bitstream (7 primary points = 1,400).
Board throughput measured earlier is 0.85 s per 10-packet batch, so the campaign takes minutes; no point is reduced.

## Board procedure

One Vivado hardware session per bitstream (program once, then all 180 batches). The existing P0-2 harness
(`board_per_batch.tcl`, `hwaxi_lib.tcl`, unchanged) with the register sequence of the earlier campaigns and
`REC_MASK = 0x04` (FCS records + END), so that every packet's FCS flag is read out per packet (needed for the paired
analysis); counters (PKTS, FCS_OK, UNDERFLOW, DROPS) are read per batch as before. A missed detection shows as a batch with
PKTS < 10 and is counted as a packet error (its slot is identified from the sample index of the FCS records).
Before each campaign a sanity batch of the earlier TGn-B cohort is replayed and compared with the recorded outcomes.

## Analysis (fixed)

Per point and weight set: PER, Wilson 95% interval (z = 1.959964). Paired V3 vs mixed per point: 2x2 table, exact two-sided
McNemar (= exact binomial sign test on the discordant packets), Holm correction over the 7 primary points (the 2 anchors
are shown with raw p and a Holm over all 9 as a secondary column). Pooled over points: sums of the 2x2 cells, exact McNemar
on the pooled discordant pairs. Board versus pilot: outcome agreement on the shared packets per weight set.

## Stopping rule / reporting

All points, whatever the outcome, are reported; a null result is reported as null. Time budget 3.5 h wall clock from 20:40.
