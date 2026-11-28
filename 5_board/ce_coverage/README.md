# CE bit-exact: board bridge CSI/H stream vs the RTL receiver

**Status: PASS for six board cases (3 x MCS7, 3 x MCS3): 6 x 1,280 = 7,680 CSI words, 0 payload and
0 sample-index mismatches** (`ce_all_cases_summary.json`, `ce_all_cases.csv`).  The three MCS7 cases
(`m7_snr20_b000`, `m7_snr22_b000`, `m7_snr25_b000`) were exported on 2026-11-21 (`run_ce_export.py`,
`summary.json`); the three MCS3 cases (`m3_snr9_b000`, `m3_snr11_b001`, `m3_snr13_b000`) were added on
2026-11-24 (`run_ce_coverage.py`, `ce_coverage_summary.json`).  All six were measured on the same
bitstream, `zcu102_jtag_full.bit` (V3 TGn-B weights, SHA-256 in
[`../bitstreams/ASSETS.md`](../bitstreams/ASSETS.md)).

**Everything needed to re-verify the claim offline is in this directory** (no board, no Vivado):
the six board record streams (`board_records/`), the six RTL reference captures and RTL record probes
(`rtl_reference/`), the stimuli (`stimuli/`) and the comparator.  `python -B run_ce_checks.py` recomputes
the six CSI comparisons (expected: six lines `PASS words=1280 payload_mismatches=0 sample_mismatches=0`);
the byte identity of the six full record streams is the number `ce.streams_identical`
(`python -B 7_paper_results/tools/check_numbers.py --only ce.streams_identical --verbose`, from the
repository root).

This directory proves, word for word, that the CSI/H stream read back over JTAG from the PS-free
board is **bit-identical** to the H stream of the RTL receiver that was validated against the V3
golden model, and maps the 128 CSI words per packet onto the receiver's pre-CE and post-CE H
interfaces.

---

## 1. What is compared

Board side: `ofdm_rx_dma_bridge` record type 5 (`csi` payload `{I16,Q16}`, `[55:32]` = sample index).
The bridge records `ev_valid[4] = csi_valid & r_mask[5]` with `din = {c_samples, csi}` and
`REC_MASK = 0xBE` (bit 5 set), so the record stream is exactly the receiver's `csi` word at every
clock where `csi_valid` is high, with `sample_index = c_samples` (samples presented so far).

RTL side: the 2026-11-19 RTL campaign dump `cases/<case>/new_lts.txt`, shipped as
`rtl_reference/<case>/new_lts.txt` (1280 rows = 10 packets x 128 words). `dot11_tb.v` lines 791-795 write it under **the same condition** and with
**the same signals** that form `csi`:

```
dot11_tb.v:791-795
  if ((num_ofdm_sym==1 || (pkt_ht==1 && num_ofdm_sym==5)) && state==S_CPE_ESTIMATE &&
      sample_in_strobe_dly==1 && enable && ~reset)
      fwrite(new_lts, iq_count, lts_i_out, lts_q_out);

equalizer.v:184-186
  assign csi_valid = ((num_ofdm_sym==1 || (pkt_ht==1 && num_ofdm_sym==5)) &&
                      state==S_CPE_ESTIMATE && sample_in_strobe_dly==1 && enable && (~reset));
  assign csi = csi_valid ? {lts_i_out, lts_q_out} : 0;
```

Both writers sample the same 100 MHz receiver clock net at the rising edge, so the sequences are
the same words in the same order (see the ordering argument in section 2).

Result for the three MCS7 cases (recorded in `ce_h/*.json` and `summary.json`; the three MCS3 cases are
in section 8):

| case | board CSI words | RTL reference words | payload mismatches | sample-index mismatches | stream sha256 (board = RTL) | status |
|---|---|---|---|---|---|---|
| m7_snr22_b000 | 1280 | 1280 | 0 | 0 | `c812a8a98af1536020244cec14e810ffd60f04751bc8f9cce083180e62296cc3` | PASS |
| m7_snr20_b000 | 1280 | 1280 | 0 | 0 | `0482eb1eb80a52dfb494b6273b8ee3c63620e40ecc4bc354d68726c5ca436d4f` | PASS |
| m7_snr25_b000 | 1280 | 1280 | 0 | 0 | `9bb983cf71f898265d1242472d95fcc269b9ba3be9f92213174bd2c51cbaf2db` | PASS |

The board record files of all six cases are in turn byte-identical to the record probes of the
2026-11-19 RTL campaign, shipped as `rtl_reference/<case>/model_records.txt` (written by the test
bench `dot11_tb.v` in the bridge's record encoding, from the bridge's event sources): SHA-256
`61fc5ef8...` (`m7_snr22_b000`), `eb44feca...` (`m7_snr20_b000`), `96d3e5ed...` (`m7_snr25_b000`),
`1edf553f...` (`m3_snr9_b000`), `c1c1336f...` (`m3_snr11_b001`) and `e9dd48b1...` (`m3_snr13_b000`).
So the whole record stream of 2,701 64-bit records (not only CSI) matches in every case.

---

## 2. Audit of the comparator and of the equivalence claim

`compare_ce_h.py` (audit notes):
1. **Condition equivalence**: the two expressions above are term-for-term identical (same four
   gating signals plus enable/reset, same `num_ofdm_sym`/`pkt_ht` predicates). No edge detection,
   no extra qualification differs.
2. **Clock domain**: in the block design the bridge `aclk` is the same 100 MHz receiver clock that
   clocks `openofdm_rx`; both writers use the rising edge of that clock. `c_samples` and `iq_count`
   both count samples presented since reset (0-based), which the 0-mismatch sample-index result
   confirms.
3. **Ordering cannot differ within type 5**: the bridge stores each type in its own FIFO (order
   preserving) and merges the type FIFOs round-robin; the merge only changes the order *between*
   types. Type-5 order is therefore the arrival order = `csi_valid` order = `new_lts.txt` row order.
4. **No silent loss**: a type-5 FIFO overflow increments the bridge DROPS counter. The board runs
   read `DROPS=0`, and the type-5 count on both sides is 1280, so no CSI word was dropped.
5. **Reproducibility**: rerunning `compare_ce_h.py` on the same inputs reproduces the recorded
   per-case JSON (`ce_h/`) with every comparison key equal; `run_ce_checks.py` performs this run for
   every record file it finds.
6. **Board register readback** (from the harness `board_result.json` of each run, recorded in
   `mapping_analysis.json`): REC_MASK `0xBE`, DRAIN `0x4e20` = 20000, SAMPLES `16200`,
   RECORDS `2701`, DROPS `0`, UNDERFLOW `0`, S2MM_LENGTH `21608` B, PKTS 10, FCS_OK 8 (snr22) /
   7 (snr20), bridge ID `0x0FD12409`. All harness checks PASS.

---

## 3. Interface mapping: what the 128 words per packet actually are

`analyze_ce_mapping.py` splits every packet into two 64-bin windows and maps both onto RTL dumps
(`mapping_analysis.json` for the three MCS7 cases, `ce_mapping_mcs3.json` for the three MCS3 cases; the
RTL dumps `ce_y_in.txt`, `ce_shadow_h.txt`, `cf_rx_xcheck.txt` behind them stay in the research workspace
and are not shipped, so this script is a regeneration tool for people who have that workspace). The same mapping holds for every case:

| interface | packet words | what it is | reference | result |
|---|---|---|---|---|
| 0 bridge CSI stream | all 128 | `{lts_i_out,lts_q_out}` at `csi_valid` | `new_lts.txt` | **bit-identical, 1280/1280 words + sample indices** |
| 1 pre-CE early LS H | words 0..63 (window A) | adapter early least-squares H: `half_even(+- (y1+y2))` with L-LTF polarity, 0 outside `CE_TONE_MASK` (written to hmem at adapter ages 65..128, consumed by the equalizer from +67) | derived from `ce_y_in.txt` (CE core input capture) | **bit-identical, 640/640 words** |
| 2 post-CE refined H | words 64..127 (window B) | CE-refined H read from hmem during num_ofdm_sym==5 (after the CE write-back) | `ce_shadow_h.txt` (hmem snapshot at CE done) | **600/600 words outside the HT-LTF edge tones**; the 40/640 remaining words are bins 27,28,36,37 in each packet |

Why 2 windows / 128 words: `csi_valid` is asserted for the 64 bins of the symbol with
`num_ofdm_sym==1` (first CPE estimate after the L-LTFs, early LS H available) and again for the
symbol with `num_ofdm_sym==5` (first HT data symbol, final CE H available): 2 x 64 = 128.
The recorded `mapping_analysis.json` and `ce_mapping_mcs3.json` (and the copy of the latter in
`7_paper_results/data/supplementary/`) label window B "second HT data symbol"; it is the first one:
the equalizer reads it 20 us, five symbol periods, after the L-SIG window
(`7_paper_results/data/rtl_equalizer_reads.csv`).

The 4 mismatching bins per packet are not an error: bins 27/28/36/37 are the HT +/-27/+28 tones
that carry no L-LTF energy. `chan_est.v` measures them from the HT-LTF (`S_HT_LTS`, `ht_we`,
3-tap average) **after** the CE-done snapshot, so `ce_shadow_h.txt` reads 0 there while the
equalizer reads the HT-LTF value in window B. They are the H-memory values of the current packet
(source-verified in `chan_est.v` lines 172-222), but they are not independently re-derivable from
the campaign dumps because no HT-LTF input dump exists.

**Correction to the earlier summary wording**: the bridge does export the post-CE refined H - it is
window B of every CSI packet (60 of 64 bins per packet bit-identical to the CE-done hmem
snapshot). What is *not* directly board-readable is the CE core's internal 64-word output bus as
such; window B shows the H memory after the CE write-back, which for the 52 L-LTF lit tones is
exactly that output, and bins 27/28/36/37 are chan_est's HT-LTF edge measurements.

---

## 4. Bitstream / parameter binding (why the board H is the V3 H)

`mapping_analysis.json` -> `bitstream_parameter_binding` records, with hashes:

* board bitstream `zcu102_jtag_full.bit` (not distributed; build it with `build-board` (`NOTICE.md` section 4))
  sha256 `b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1`
  (.ltx `94e90471...`), built with `variant=full ce=200 weights=v3` (build log line 1);
* the build project (`jtf3`, produced by `4_fpga/rebuild_board_psfree.ps1`) injects
  `cf_config/params/{bnn_weights,bnn_rsign,bnn_rprelu,bnn_affine,bnn_fp_layers,bnn_snr}.mem`
  and all six files are **byte-identical** to the V3 export
  V3 export of the checkpoint (bnn_weights `7d33cfdf...`; the shipped copy
  `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3` is numerically identical, checked with
  `python -B ../golden/provenance_check.py --check-params-dir <dir>`);
  `cf_board_config.vh` sets `CE_PARAM_DIR` to that directory and the synthesis log shows the six
  `$readmemh` reads from it;
* `weight_images.txt` (sha256 `761e72cb...`) records `weights v3` and the V3 source directory.

CE core sanity (RTL vs C++ fixed-point reference): every case's `cf_rx_xcheck.txt` reports
`CF-RX-PARAM-PASS words=7576` and 10/10 `CF-RX-PASS packet=... h_words=64 scalars=3
ready_cycle=849 done_cycle=1775`. At 100 MHz the 1775-cycle CE completion is 17.75 us. The
isolated core latency, 1,417 cycles of the 200 MHz clock (7.09 us) from frontend launch to
output-valid, is not measured by this read-back campaign; it is recorded in
`7_paper_results/data/fig04_iso_latency.csv` and
`6_experiments/dse/results/rtl_latency/pe64x64_b64/latency.csv`.  (The closing note of the recorded
`mapping_analysis.json`, `ce_mapping_mcs3.json` and `summary.json`, that the 1,417-cycle figure is
not present in any hashed campaign artifact, refers to the artifacts of this read-back campaign.)

---

## 5. Honest scope

Proven:
* board bridge CSI stream == RTL receiver csi stream, word for word, sample index included (not a
  reconstruction: the RTL side is the actual capture of the signals that form `csi`);
* window A == pre-CE early least-squares H derived from the CE core input capture (`ce_y_in.txt`);
* window B == post-CE refined H memory for all bins except the 4 HT-LTF edge tones (`ce_shadow_h`
  snapshot);
* the board carries byte-identical V3 parameters and the same RTL sources, and the CE core passes
  the per-packet C++ fixed-point check in the campaign;
* in all six cases the full board record stream equals the RTL-simulation record probe byte for
  byte (section 1).

Not proven / limits:
* the 40 HT-LTF edge-tone words per case are H-memory read values verified only against RTL source
  (no HT-LTF input dump exists in the campaign artifacts);
* the CE core's internal output bus is not directly readable over JTAG; the board-visible evidence
  is the hmem read path (window B) plus the identical-RTL/identical-weights argument and the
  per-packet C++ check;
* behaviour outside the record streams (e.g. real-silicon timing of the CE pipeline) is not
  covered by these comparisons; the CE start->done latency is the simulation figure 1775 receiver
  cycles.

---

## 6. Files and commands

| path | purpose |
|---|---|
| `compare_ce_h.py` | comparator: board CSI records vs `rtl_reference/<case>/new_lts.txt` (word by word, hashes, mismatches) |
| `ce_h/<case>_ce_h.json` | recorded comparator results of the six cases |
| `make_summary.py`, `summary.json` | aggregate every `m7_*_ce_h.json` into the MCS7 summary (+ CE chain + interface-mapping reference) |
| `make_ce_all_cases.py`, `ce_all_cases_summary.json`, `ce_all_cases.csv` | the six-case table (3 x MCS7 + 3 x MCS3) with window A/B mapping per case |
| `run_ce_checks.py` | discovery + comparison of every record file under `board_records/` (and `<repo>/work/ce_runs/`) |
| `run_ce_export.py`, `ce_export_summary.json` | hardware driver of the MCS7 export (board needed); `--dry` / `--skip-run` work offline |
| `run_ce_coverage.py`, `ce_coverage_summary.json` | hardware driver of the three MCS3 cases (board needed); `--dry` / `--skip-run` work offline |
| `analyze_ce_mapping.py`, `mapping_analysis.json`, `ce_mapping_mcs3.json` | interface mapping (windows A/B), bitstream parameter binding; needs the research workspace to regenerate |
| `board_records/` | the six recorded board record streams (2,701 x 64-bit records each) |
| `rtl_reference/` | per case, the RTL receiver capture `new_lts.txt` (1,280 rows) and the RTL-simulation record probe `model_records.txt` (2,701 records) |
| `stimuli/` | the six IQ stimulus files (16,200 / 21,000 samples), byte-identical to the IQ cohort members of the same name |
| `cases/` | the six board case JSONs (inputs of `board_case.py`) |

Offline (no hardware):

```powershell
python -B 5_board\ce_coverage\run_ce_checks.py --out-dir work\ce_checks          # six comparisons
python -B 5_board\ce_coverage\make_ce_all_cases.py --out-dir work\ce_checks      # six-case table
python -B 5_board\ce_coverage\run_ce_coverage.py --skip-run --records-dir 5_board\ce_coverage\board_records --out-dir work\ce_checks\cov
python -B 5_board\ce_coverage\run_ce_export.py --skip-run --records-dir 5_board\ce_coverage\board_records --out-dir work\ce_checks\exp
python -B 5_board\ce_coverage\run_ce_coverage.py --dry   # prepares the three MCS3 cases, no Vivado, no hardware
python -B 5_board\ce_coverage\run_ce_export.py --dry     # prepares the two MCS7 cases, no Vivado, no hardware
```

Outputs of all scripts go to `--out-dir` (default below `<repo>/work/`, git-ignored); the recorded
files in this directory are never overwritten.  JSON files recorded here carry the research-workspace
paths of the original runs as `<WS>/...` placeholders or as repository-relative strings; digests stored
inside a recorded file refer to the original (pre-scrubbing) bytes of the file they name, see
[`../SOURCES.md`](../SOURCES.md).

The summary of a `run_ce_coverage.py` run names the bitstream file that was used and its SHA-256 (empty
when the file is absent); `expected_bit_sha256` is that of the paper bitstream.  With `--skip-run` it names
the paper bitstream only for the shipped records.

With a board (needs your build of the bitstream, a JTAG cable, Vivado 2025.2; the PL is reprogrammed
once per case, about 23 s each; serial in `$RGBRN_JTAG_SERIAL`, empty = first cable):

```powershell
python -B 5_board\ce_coverage\run_ce_export.py     # m7_snr22_b000, m7_snr25_b000 (REC_MASK 0xBE, full IQ readback)
python -B 5_board\ce_coverage\run_ce_coverage.py   # m3_snr9_b000, m3_snr11_b001, m3_snr13_b000
python -B 5_board\harness\board_case.py --case 5_board\harness\cases\m7_snr20_b000.json   # third MCS7 case
python -B 5_board\ce_coverage\run_ce_checks.py --records m7_snr20_b000=<records.txt>
```

Exit codes: comparator 0 = PASS / 1 = FAIL; `run_ce_checks.py` 0 only if every compared case passed
and at least one ran.

---

## 7. Selected provenance hashes (full set in mapping_analysis.json)

| artifact | sha256 |
|---|---|
| board bitstream `zcu102_jtag_full.bit` | `b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1` |
| board probes `zcu102_jtag_full.ltx` | `94e904718aaf44b4b1b26af2e4844bb0f5d2d3acc40e6a9d3a8a89b8619837df` |
| `weight_images.txt` | `761e72cbac7062369a7a94a6548bc6a06d78386c1b1abee110881b701761b89c` |
| V3 `bnn_weights.mem` | `7d33cfdf768f80b541020d4eccb3bb4d5460a887b10d22e0e438ecde033c94ff` |
| `m7_snr22_b000` board records | `61fc5ef8eddab748cda4f5180cbf794fb9b08ad93340dfeaf868f3b2902028d1` |
| `m7_snr20_b000` board records | `eb44feca0bde2bd50719657caa3eff2171e2bf0eca1036057dc91f5c9adacd34` |
| `m7_snr22_b000` `new_lts.txt` | `e0ff7397e0baf88aea1178e533bac7efab4f5f45d3ce2f2cd42782ed0898c2a9` |
| `m7_snr20_b000` `new_lts.txt` | `2a25ca7b7d708da6cfd5966e7f71f4eb9a805489be3a3093c4487885fefafb82` |
| `m7_snr25_b000` board records | `96d3e5ed438bc1c6ac5a15deff75482acc556761270065ebc37593a28087377c` |
| `m7_snr25_b000` `new_lts.txt` | `4f5237e86ed604db18bdd8f35b2c92bd43a4cc6fe841fa21a91cf1d2acf46d5b` |

## 8. The three MCS3 cases (`ce_coverage_summary.json`)

| case | FCS_OK (board) | CSI words | payload / sample-index mismatches | board stream sha256 (= RTL) |
|---|---|---|---|---|
| `m3_snr9_b000` | 4 / 10 | 1,280 | 0 / 0 | `943fbe797677e87c...` |
| `m3_snr11_b001` | 9 / 10 | 1,280 | 0 / 0 | `ce05d28d05cb3e2f...` |
| `m3_snr13_b000` | 10 / 10 | 1,280 | 0 / 0 | `f812e1c0d175e082...` |

(first 16 hex digits of the normalised stream hash; full values in `ce_h/*.json`; FCS_OK counts from
`cases/*.json` `expect.fcs_ok`.)  Together with the three MCS7 cases this is the 6-case coverage:
both modulations, both packet orders (b000 / b001), 7,680 CSI words, all bit-identical to the RTL
receiver on the same IQ stimulus.
