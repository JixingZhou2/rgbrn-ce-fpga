# Design of the second board campaign: weights-only adaptation on all six profiles A-F, MCS3 and MCS7 (fixed BEFORE any packet of this campaign was run)

Written 2026-11-25 21:08 local time (UTC-5; file creation time 21:08:39, the first stimulus was generated at 21:08:58 and the first board session started at 21:09; one wording edit at 21:09 fixed the MCS7 grid sentence). At this time no stimulus of this campaign has been generated and no packet has been
run on the board. Inputs read so far: the first campaign (`verification/tcas1_new_board_af_20261125`: README, design, scripts) and the pilot
generator `verification/tcas1_new_af_per_20261125/scripts/af_stimuli.py`.

## Question

Does the weights-only change of the estimator (V3 = TGn-B-trained weights versus mixture = A-F-trained weights; same RTL, same block design)
lower the board packet error rate (PER) on every TGn profile A-F and on both MCS3 and MCS7?
Campaign 1 covered only D and F at MCS3 (pooled 484 -> 395 errors of 1400). This campaign adds A, B, C, E and MCS7 and re-measures D, F.

## Bitstreams (unchanged from campaign 1, same sha256)

* V3 = `openwifi-hw-cf2r2/results/jtag_full_200/zcu102_jtag_full.bit` (sha256 B355228F..., timing closed)
* mixture = `openwifi-hw-cf2r2/results/jtag_mixed_200/zcu102_jtag_full.bit` (sha256 7BD2762D..., functional build, WNS -0.172 ns)

Each stage programs each bitstream once, runs a sanity session first, then all batches. One JTAG client at a time, no power cycle, no PS access.

## Packets

Generator = the pilot's `af_stimuli.build_case`, imported unchanged (TEST split of the A-F channel banks, packet index i of a profile always has the
same channel `order[i]`, waveform template and per-SNR noise stream; SNR = received active-packet power / injected AWGN variance before the 16-bit ADC;
INT16 round + saturate; MCS3 stride 2100 samples, MCS7 stride 1620 samples; 10 packets per board batch).

* Screening (stage S): packet indices 0..39 (4 batches of 10).
* Main (stage M): packet indices 40..239 (20 batches of 10). Indices are disjoint from screening; the channel (`order[i]`), the noise stream and the
  packet slot are therefore different from every screening packet.
* Template limit found while writing this design: the MCS3 waveform manifest has 200 templates (MCS7: 300), and `build_case` refuses a main index
  >= len(records). Main indices 200..239 of MCS3 therefore reuse the templates 0..39 (payload and PSDU identical to packets 0..39 of that
  profile) with their own channel and noise: the records list handed to the unchanged `build_case` is extended by `records[:40]`. This is disclosed
  in the README; packet indices, channels and noise realisations of the main set stay disjoint from screening.
* For D and F at MCS3 and 10/12/14/15/16 dB the main packets 40..199 are bit-identical to packets of campaign 1; the board is deterministic
  (campaign 1 repeat sessions identical), so this is a replay of 160 of the 200 main packets of those points, not an independent draw. Campaign 1 data are NOT
  pooled into this campaign; they are only compared in the README.

## Stage S (screening), fixed grid

* MCS3: SNR 8, 10, 12, 14, 16, 18, 20 dB (7 points); MCS7: SNR 20, 24, 28, 32, 36 dB (5 points).
* Profiles A, B, C, D, E, F; 40 packets per point; both bitstreams. 6 x (7 + 5) = 72 points, 2,880 packets per bitstream (288 batches).

## Rule for the main points (applied mechanically by `scripts/select_points.py`, no eye)

Per profile and MCS, with screening errors e3 (V3) and em (mixture) out of 40, PER = e/40, mean PER m = (PER_v3 + PER_mix) / 2:

1. Qualifying points: both PER_v3 and PER_mix in [0.08, 0.92] (i.e. 4..36 errors of 40; 3/40 = 0.075 and 37/40 = 0.925 do not qualify).
2. More than 3 qualify: take the 3 qualifying points with |m - 0.5| smallest (ties: lower SNR). (Interpretation of "highest mean screening PER nearest 0.5".)
3. Exactly 2 or 3 qualify: take all qualifying points.
4. Fewer than 2 qualify: look for the first crossing of 0.5 of m on the grid scanning SNR upward: the first adjacent grid pair (s_k, s_k+1) with
   m(s_k) >= 0.5 > m(s_k+1); take these two grid points (even if one of them qualified or both are outside [0.08, 0.92]).
5. Fewer than 2 qualify and no such crossing (PER above 0.92 everywhere, below 0.08 everywhere, or m already below 0.5 at the lowest grid SNR
   with at most one qualifying point): record "no transition on the grid" and take no main points for that profile/MCS.
The selected points are written to `analysis/selected_points.json` before any main packet is generated.

## Stage M (main)

200 fresh packets (indices 40..239) per selected point and weight set, both bitstreams, paired. Up to 6 profiles x 2 MCS x 3 points = 36 points
(7,200 packets per bitstream, 720 batches) at 0.85 s per batch: about 10 min per bitstream.
Time budget 2.5 h from 21:05; if exceeded, reduce MCS7 first (fewer MCS7 points); never fewer than 200 packets per reported main point.

## Sanity (before each stage, each bitstream)

The five earlier TGn-B batches of campaign 1 (m3_snr11 b000-b002, m7_snr22 b000-b001) are replayed in a separate session before the stage data;
the per-batch FCS_OK counts must equal the recorded outcomes (V3: `p0_2_board_per_20261121/board_per_batches.csv`, per-packet flags
`paired/paired_fcs_flags.csv`; mixture: `tcas1_supp_20261124/per_mixed/board_per_batches.csv`). A failing sanity stops the stage (no data
would be used).

## Analysis (fixed; `scripts/analyze_af2.py`)

* Per main point and weight set: PER with Wilson 95% interval (z = 1.959964).
* Paired 2x2 table per main point; exact two-sided McNemar (exact binomial sign test of the discordant packets); Holm correction over ALL main points of
  the campaign (one family, adjusted p reported next to the raw p).
* Per profile and MCS: pooled error counts V3 vs mixture, percentage change (mixture - V3)/V3, exact (Clopper-Pearson) 95% interval of the discordant
  split (share of discordant packets in favour of the mixture) and the exact pooled McNemar p (descriptive, not in the Holm family).
* Overall pooled sums over all main points (and per MCS).
* SNR shift at PER 0.5 per profile and MCS: only if, for BOTH weight sets, two adjacent main points of that profile/MCS bracket 0.5
  (PER(s_k) >= 0.5 > PER(s_k+1)); SNR at PER 0.5 by linear interpolation of PER vs SNR; shift = SNR50(mixture) - SNR50(V3) (negative = mixture needs less SNR);
  otherwise empty.
* Screening data are reported separately (per point and weight set) and are not pooled with the main data.
* Counters per bitstream and stage: batches, PKTS, FCS_OK, UNDERFLOW, DROPS, status != PASS, batches with PKTS < 10 (a missed packet counts as an error).

## Reporting

All selected points are reported whatever the outcome; null results are reported as null. Profiles/MCS without transition are listed as such.
