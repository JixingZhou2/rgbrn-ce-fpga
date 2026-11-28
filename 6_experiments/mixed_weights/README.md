# Mixed A-F weights on the board: rebuild, bit-exact H read-back and PER

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

Paper claim supported (Sec. VI-G): a new weight set is a re-synthesis and re-implementation of the same RTL with architecture, block design and schedule unchanged. The weights adapted to the mixed TGn A-F distribution
([`../tgn_af/`](../tgn_af/README.md); 15,227 of the 172,032 binary weights, 8.85 %, change sign against the TGn-B weights) are compile-time constants, so they are deployed by a
**rebuild of the bitstream with six new MEM images**. The rebuilt board reproduces the mixed-weight RTL reference word for word (3 x 1,280 CSI words) and its packet error rate on three TGn-B points
lies inside the Wilson intervals of the V3 board run and of the C++ reference. **The bitstream of this folder, the first mixture-weight build, produced the board results of the campaigns on TGn A-F**
(pre-registered, 24 points, 4,800 packets per weight set: [`../board_af2/`](../board_af2/README.md), summarised below); on 2026-11-26 a timing-closed implementation of the same design reproduced the
A-F main-stage outcomes (4,800 packets) of that campaign ([`../board_tc/`](../board_tc/README.md)). The TGn-B points of this folder are the bit-exactness and sanity record of the first build.
Recorded 2026-11-24 on the ZCU102 with the PS-free JTAG-to-AXI platform ([`../../5_board/`](../../5_board/README.md)).

**Timing of the two builds.** The bitstream of this folder does not meet setup timing at the 200 MHz CE clock:
setup slack (WNS) -0.172 ns, WHS +0.010 ns, "all user specified timing constraints are met" = False (`mixed_build_provenance.json`, `parsed`). The V3 build the paper
reports (`jtf3`) closes timing with WNS +0.096 ns. The H and PER results below are measurements of the board running this exact bitstream. The timing-closed implementation
(WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns, all constraints met at 200 / 100 MHz; [`../timing_closure/`](../timing_closure/README.md)) returned the same CSI read-back of the three cases,
the same FCS-OK counts in five replayed TGn-B batches and the same 4,800 outcomes of the A-F campaign ([`../board_tc/`](../board_tc/README.md)); the PER at the three TGn-B points was measured with the first build only.

## Results (all numbers from the JSON files named in brackets)

| item | result | file |
|---|---|---|
| MEM binding | the six MEM files of the build are byte-identical to the mixed export; 6 of 6 differ from the V3 set | `mixed_build_provenance.json` (`all_mems_byte_equal_mixed` = true, `mems_differing_from_v3`) |
| build resources (Vivado `report_power` estimate 4.880 W) | 218,012 CLB LUT, 219,186 CLB registers, 1,748 DSP48E2, 1,087 RAMB18, 146 RAMB36 (V3 build: 217,928 / 218,881 / 1,731 / 1,087 / 146) | `mixed_build_provenance.json`; V3 row: `../resource_scope/inputs/fpga_implementation.csv` |
| build timing at the 200 MHz CE clock | setup slack (WNS) -0.172 ns, hold slack (WHS) +0.010 ns, "all user specified timing constraints are met" = False (V3 build: +0.096 / +0.010 ns) | `mixed_build_provenance.json` (`parsed`); V3 row: `../resource_scope/inputs/fpga_implementation.csv` |
| the weights | 15,227 of 172,032 binary weights (8.85 %) differ in sign from the V3 weights; all six MEM images differ | `../tgn_af/eval/weight_adaptation_paper_vs_mixed/weight_adaptation.json` (`conv_branch`) |
| mixed-weight RTL reference | 3 cases x 10 packets: 2 packet errors, identical to the V3-weight RTL run of the same batches (m7_snr22 8/10, m3_snr11 10/10, m3_snr13 10/10 FCS-OK in both) | `rtl_mixed_run_20261124/`, `rtl_mixed_support.json` |
| board CE read-back (REC_MASK 0xBE) | 3 cases x 1,280 CSI words: 0 payload mismatches, 0 sample-index mismatches, board stream digest = RTL stream digest | `mixed_ce_analysis.json`, `ce_mixed_summary.json`, `board_ce_mixed/` |
| the comparison is not trivial | the mixed weights change 509 / 515 / 517 of 1,280 H words (39.8 / 40.2 / 40.4 %) relative to the V3 weights, all in window B; window A is unchanged | `mixed_vs_v3_h_diff.json` |
| board PER, 3 Model-B points x 200 packets, 60 batches, no harness failure | m3_snr11: 158/200 FCS-OK (PER 0.210; V3 0.175; C++ reference 0.155); m7_snr20: 97/200 (0.515; V3 0.510; C++ 0.490); m7_snr22: 157/200 (0.215; V3 0.205; C++ 0.200); all three inside the Wilson 95 % intervals of the V3 run and of the C++ reference | `mixed_per_analysis.json` / `.csv`, `per_mixed/` |

Bitstream: SHA-256 `7bd2762d0aa2fc540fb31db0fd65acdbbfae4084a8d859043eaf5d41ab845e44`, catalogue entry `bitstream_mixed_af_200`, not distributed
(`5_board/bitstreams/zcu102_jtag_mixed.bit` + `.ltx` for your own build; `release/ASSETS.md`). Weights: `hardware/openwifi-hw-cf2r2/channel_first/model/params_mixed_af/`
(checkpoint `mixed_af`, SHA-256 `127248e1db405153bf32ee5fbc33af6286f8822d70d6a8423181cdf758463480`). The scope sentence inside
`rtl_mixed_run_20261124/summary.json` ("... V3 TGn-B checkpoint") is boilerplate of the campaign driver; the checkpoint field of the same file is the mixed one.

## Board campaigns on TGn A-F (the paper's board evidence for the mixture weights)

The V3 bitstream (SHA-256 `b355228f...`) and this first mixture build (`7bd2762d...`) were run on TGn A-F packets in the second board campaign, documented in [`../board_af2/`](../board_af2/README.md):
a rule written before the first packet selects up to three transition points per profile and MCS from a 40-packet screening (profile A at MCS7 has none), and 200 further packets per point (disjoint from the screening packets; part of them replays the pilot campaign, see `../board_af2/`) give 24 points and 4,800 packets per weight set.
The mixture weights make 1,909 errors against 2,207 for the TGn-B weights (13.5 % fewer, 95 % channel-bootstrap interval [11.4, 15.6]; 418 packets decoded only by the mixture weights, 120 only by the TGn-B weights; exact McNemar p = 1.3e-39). The gain follows the delay spread:
33.8 % fewer errors on F, 16.7 % on E and 7.6 % on D, with all eight Holm-significant points on E and F, while profiles A-C change by -4.6 to +5.1 % with no significant point (Sec. VI-G of the manuscript; Fig. 8c).
Those numbers are those of `../board_af2/`, not of this folder. Both weight-set builds run the same RTL and block design. The 4,800 mixture packets of the main stage gave identical outcomes on the timing-closed build (`../board_tc/`).

## Timing-closed implementation

The first mixture-weight bitstream (SHA-256 above, WNS -0.172 ns) produced the board results of this folder and, first, those of `../board_af2/`. A timing-closed implementation of the same design followed on 2026-11-26: the
`opt_design` checkpoint of that build, placed and routed again, meets every constraint at 200 / 100 MHz (bitstream SHA-256 `8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93`; scripts and records in
[`../timing_closure/`](../timing_closure/README.md)), and the board run on it is in [`../board_tc/`](../board_tc/README.md). The manuscript attributes the A-F board result to a timing-closed build (Sec. I, Sec. VI-G, Sec. VII).
Neither bitstream is distributed (AMD IP; `5_board/bitstreams/ASSETS.md`).

## Files

| Path | Content |
|---|---|
| `mw_paths.py` | repository-relative locations (your bitstream, harness, V3 references); run products go to `work/mixed_weights/` |
| `make_mixed_cases.py`, `rtl_mixed_cases.json` | case list of the mixed-weight RTL reference run (input of `3_simulation/full_receiver_per/run_rtl_per.py`) |
| `rtl_mixed_run_20261124/` | summary and per-case/per-SNR PER tables of the RTL campaign with the mixed checkpoint, plus the three `new_lts.txt` captures (1,280 words each) that are the CE reference |
| `reference_v3/` | the V3-weight RTL captures of the same cases and the V3 RTL PER table (inputs of the comparison) |
| `verify_mixed_build.py` | proves that a build carries the mixed MEMs (hashes of the project copies) and parses utilisation / timing / power of the build reports |
| `cases_mixed/`, `run_ce_mixed.py`, `board_ce_mixed/`, `ce_mixed_summary.json` | board CE read-back: case files, driver (uses `5_board/harness/board_case.py` and `5_board/ce_coverage/compare_ce_h.py`), recorded records and comparator output |
| `make_mixed_per_cases.py`, `per_mixed/` | board PER: case list (60 batches), thin driver `run_per_campaign_mixed.py` over `5_board/harness/run_per_campaign.py`, recorded per-batch CSV / JSONL / summary |
| `analyze_mixed_ce.py`, `analyze_mixed_per.py`, `mixed_rtl_support.py`, `mixed_vs_v3_h_diff.py` | analyses producing the four JSON/CSV results above |
| `run_e2_board_tests.py` | runs verify -> board PER -> board CE -> analyses in order (`--dry` prints the plan) |

## Reproduce

Offline checks, no hardware (they write to `work/mixed_weights/`; `RGBRN_OUT` changes that) - the recomputed numbers equal the tracked ones, only
workstation paths and a few input digests of removed files differ:

```powershell
python -B 6_experiments/mixed_weights/mixed_vs_v3_h_diff.py      # 509 / 515 / 517 differing words
python -B 6_experiments/mixed_weights/analyze_mixed_ce.py        # 3 x 1,280 words, 0 mismatches
python -B 6_experiments/mixed_weights/analyze_mixed_per.py       # PER table, Wilson intervals (needs 5_board/per_campaign/analysis/cpp_per_reference.json)
python -B 6_experiments/mixed_weights/mixed_rtl_support.py       # RTL counts + MEM binding
```

Board flow (needs the ZCU102, JTAG, Vivado 2025.2, your own build of the mixture bitstream (not distributed) and the release asset `iq_cohort_8x200`; the serial of the cable is
`$env:RGBRN_JTAG_SERIAL`):

1. build the bitstream: `4_fpga/rebuild_board_psfree_mixed.ps1`. The recorded run of this flow has WNS -0.172 ns; a rebuild is functionally equivalent but not byte-identical ([optional PS-free hardware](../../4_fpga/README.md#4-optional-ps-free-hardware)) and its slack may differ, in either direction. The timing-closed implementation of this design was a further step, [`../timing_closure/`](../timing_closure/README.md).
2. `python -B 6_experiments/mixed_weights/make_mixed_per_cases.py` (writes `work/mixed_weights/per_mixed/per_mixed_cases.json` with the SHA-256 of your file) then `python -B 6_experiments/mixed_weights/run_e2_board_tests.py --build-params <project>/cf_config/params` (or the individual scripts; `--dry` / `--prepare-only` touch no hardware).
   `--build-params` is passed on to `verify_mixed_build.py`, which compares the six MEM files that your build used with the shipped mixed set and the V3 set; without it the script's default (the shipped mixed set) is checked.
   The two analysis steps of that script read the tracked records of the recorded run; the products of your run are in `work/mixed_weights/`.

The tracked `per_mixed/per_mixed_cases.json` is the case list of the recorded run; its `bitstream` field is nominal. The PER runner takes the bitstream from `mw_paths.bitstream_mixed()` and requires the SHA-256 stored in its case list, or the one given with `--expect-bit-sha256`.
`run_e2_board_tests.py` passes the list written by `make_mixed_per_cases.py` when that file exists and uses the tracked list otherwise; a direct call of `per_mixed/run_per_campaign_mixed.py` uses the tracked list unless `--cases` names another, so for your own build give it `--cases` or `--expect-bit-sha256`.
