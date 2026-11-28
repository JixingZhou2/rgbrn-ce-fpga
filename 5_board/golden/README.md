# Golden RTL reference and record comparator -- PS-free JTAG-to-AXI ZCU102 board cases

**Status: COMPLETE -- full 64-bit golden record streams exist for both target cases**
(behavioural RTL reference of the 2026-11-19 campaign; generating the reference needed no board).
On 2026-11-21 the board reproduced both streams byte for byte (record-stream SHA-256 equal to the
golden files, see [`../../docs/BOARD_TEST.md`](../../docs/BOARD_TEST.md) section 7).

Everything needed to **use** the reference is in this directory: `compare_records.py` (stdlib only),
`reference.json`, the two golden record streams. `provenance_check.py` and `make_reference.py` are
**regeneration tools** that read the research workspace (RTL campaign dumps, V3 export, build tree;
not shipped, pass `--workspace` or set `$RGBRN_WS`); `provenance_check.py --check-params-dir` works
without it. Paths written `<WS>/...` inside `reference.json` / `provenance.json` are the original
locations in that workspace.

---

## 1. What the board runs must produce

The board design is a PS-free ZCU102 test architecture: the current channel-first receiver
(`openwifi-hw-cf2r2/ip/openofdm_rx/verilog`) plus the channel-first CE core
(`openwifi-hw-cf2r2/channel_first/rtl`, two-lane grouped profile, 64/64 PEs) with the **V3 TGn-B
fixed-point parameters**, fed from an on-chip IQ BRAM through AXI-DMA/`ofdm_rx_dma_bridge`
(`REC_MASK 0xBE`, `DRAIN 20000`, `TAIL_ZEROS 0`, `STROBE_DIV 5`), with the 64-bit event-record
stream DMA-written to an on-chip record BRAM and read back over JTAG.

Two cases, 16200 samples / 10 transmitted packets each:

| case | stimulus (board asset) | stimulus sha256 |
|---|---|---|
| `m7_snr22_b000` | `5_board/ce_coverage/stimuli/m7_snr22_b000.txt` (also member of the IQ cohort `mcs7/stimuli/stage01_tgn_b_mcs7_snr22_b000/`) | `62dae1f5f6b5490b2cbdfd7376c6b392920ac23ea8b97da669309dbe28f5279b` |
| `m7_snr20_b000` | `5_board/ce_coverage/stimuli/m7_snr20_b000.txt` (also member of the IQ cohort `mcs7/stimuli/stage01_tgn_b_mcs7_snr20_b000/`) | `d09555b32a3be28e388a00b39fa132a05708f92b8e3803df462c22480434cc21` |

Both stimuli are **byte-identical** to the campaign inputs
(`verification/rtl_per_tgnb_20261119_0157/inputs/<case>/stimulus.txt`), so the 2026-11-19 campaign
and the board consume exactly the same IQ samples.  Each file has 16201 lines: line 1 is a 9-field
metadata line (`0 0 0 0 0 0 0 5220 1`); 16200 lines have exactly two integers and are the samples.
The board harness must count/write **16200** samples (the `tb_system.sv` converter and
`dot11_tb` both skip every line that does not have exactly two integers).

### Expected board counters and record stream

| item | `m7_snr22_b000` | `m7_snr20_b000` | source |
|---|---|---|---|
| **PKTS** (expected) | **10** | **10** | `rtl_per_by_case.csv` `transmitted_packets` (all 10 slots detected) |
| **FCS_OK** (expected) | **8** | **7** | `rtl_per_by_case.csv` `packet_successes`; corroborated by `cases/<case>/fcs_out.txt` and by the record stream |
| FCS ok flags (packet order) | `1 1 1 0 1 1 1 1 1 0` | `1 1 1 0 1 1 1 1 0 0` | record stream type-2 payload bit 0 |
| failing packet indices | 3, 9 | 3, 8, 9 | `rtl_packet_outcomes.csv` (`fcs_pass=False`) |
| FCS record sample indices | 1381, 3001, 4621, 6241, 7861, 9481, 11101, 12721, 14341, 15961 | same | record stream |
| HDR records | 10 x `{ts, rate=135(0x87), len=128, flags=1}` at 905, 2525, ..., 15485 | same | record stream |
| PHYLEN records | 10 x `{ts, phy_len_valid=1, n_ofdm_sym=5, n_bit_in_last_sym=6}` at the FCS indices | same | record stream |
| SYNC short rises | 233, 1853, 3474, 5094, 6714, 8333, 9952, 11573, 13194, 14814 | 233, 1853, 3473, 5094, 6713, 8333, 9953, 11572, 13194, 14814 | record stream |
| SYNC long rises | 387, 2007, 3627, 5247, 6867, 8487, 10107, 11727, 13347, 14967 | same | record stream |
| CSI records | 1280 (10 x 128), first values at ts 574/575 documented in `reference.json` | 1280, different payloads | record stream |
| BYTE records | 1370 | 1370 | record stream |
| END record | last record: `f0003f4800003f48` -> timestamp 16200, payload **16200** | same | record stream |
| total records | 2701 | 2701 | record stream |

`reference.json` (`board_cases.<case>`) carries the complete lists (all FCS/HDR/PHYLEN/SYNC
records, CSI first five, expected type counts) with the source path + sha256 of every value.
The END payload 16200 equals the number of samples written; the board bridge writes END with
`payload = samples presented` and `timestamp = samples presented`, so both must be 16200.

---

## 2. Golden record streams

| file | records | sha256 | derived from (path + sha256) |
|---|---|---|---|
| `golden_m7_snr22_b000_records.txt` | 2701 | `61fc5ef8eddab748cda4f5180cbf794fb9b08ad93340dfeaf868f3b2902028d1` | `verification/rtl_per_tgnb_20261119_0157/cases/m7_snr22_b000/model_records.txt` sha256 `61fc5ef8...` (verbatim copy) |
| `golden_m7_snr20_b000_records.txt` | 2701 | `eb44feca0bde2bd50719657caa3eff2171e2bf0eca1036057dc91f5c9adacd34` | `.../cases/m7_snr20_b000/model_records.txt` sha256 `eb44feca...` (verbatim copy) |

Format: one 16-hex-digit value per line, `{type[3:0], 4'h0, sample_index[23:0], payload[31:0]}`;
type counts both cases: BYTE 1370, FCS 10, HDR 10, PHYLEN 10, CSI 1280, SYNC 20, END 1.

### Why this is a valid board expectation (route (a) of the task)

The campaign's `cases/<case>/model_records.txt` is **not** a post-hoc reconstruction: the campaign
testbench `dot11_tb.v` contains a record probe (`MODEL_RECORD_PROBE_V1: private observation of DMA
record mask 0xBE`) that emits exactly the bridge encoding from exactly the bridge event sources
(`byte_out_strobe`, `fcs_out_strobe`, `pkt_header_valid_strobe`, `csi_valid`, short/long preamble
rises) with `sample_index = iq_count`, and it writes the END record as
`{4'hf, 4'h0, tb_input_samples[23:0], tb_input_samples}`.  This was verified independently here:

* every BYTE/FCS/PHYLEN/SYNC record matches the campaign per-case dot11_tb dump files
  (`byte_out.txt`, `fcs_out.txt`, `phy_len.txt`, `sync_long_frame_detected.txt`,
  `short_preamble_detected.txt`) exactly - hashes of all of them are in `reference.json`
  (`golden_records.record_stream_consistency`);
* the FCS flags are the per-packet `fcs_pass` sequence of `rtl_packet_outcomes.csv`
  (`golden_records.per_packet_outcome_consistency`);
* the campaign log for both cases reports `CF-RX-PARAM-PASS words=7576`, ten `CF-RX-PASS` CE
  checks and `TB-FULL-DONE ... input_samples=16200 ... received_fcs=10`.

Route (b) (running `tb_system.sv`) was deliberately **not** used: `tb_system.sv` binds the old
Zynq-PS block design (`system_wrapper`, PS VIP + DDR model) and does not elaborate against the new
PS-free block design; the record content it produced in the earlier V6-era validation was checked
identical to the `dot11_tb` dumps by the same per-type comparison this comparator implements
(see `openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/README.md`, results for `ref`/`v25`).

### What the comparator does NOT expect to be identical

The bridge merges seven per-type FIFOs round-robin, so **cross-type record order** in the board
stream is an implementation detail and is not compared (it is reported as
`full_stream_identical`, information only).  Per-type sequences (timestamp + full payload, in
order), per-type counts, the single last END record and the counters are mandatory.

---

## 3. Provenance verdicts (what is proven, and what is not)

Evidence: `provenance.json` (regenerated by `provenance_check.py`); summary in
`reference.json` -> `provenance`.

`PROVENANCE-OVERALL-PROVEN` for the reference DUT identity (hashes and byte comparisons refer to the files at
the time of the record; on 2026-11-26 a one-line modification notice was appended, as a comment, to line 1 of
`openofdm_rx.v`, `dot11.v`, `dot11_tb.v` and `equalizer.v`):

| verdict | result | evidence |
|---|---|---|
| campaign channel-first CE core RTL == current `channel_first/rtl` | **YES** | 13/14 files byte-identical; the only difference is `arithmetic/ce_core_rtl_defs.vh`, whose only delta is the absolute **CE_PARAM_DIR path define**. Current tree additionally contains `cf_block.sv`, which is **not instantiated anywhere** (the two-lane grouped profile uses `cf_block_shared`). |
| campaign CE core RTL == V3 validation snapshot | **YES** | same 13/14 rule; the V3 `simulation/source_manifest.json` sha256 values match the campaign `compiled_source_selection.json` sha256 values for every core file |
| campaign receiver RTL == current `ip/openofdm_rx/verilog` | **YES** | 52/56 files byte-identical; the four exceptions are non-functional: `ce_core_rtl_defs.vh` (CE_PARAM_DIR path only), `cosim_defs.v` (comment line only), `openofdm_rx_pre_def.v` (SAMPLE_FILE testbench input path only), `dot11_tb.v` (testbench only, adds the record probe) |
| campaign board harness == current (`tb_system.sv`, `ofdm_rx_dma_bridge.v`) | **YES** | byte-identical |
| campaign parameter **words** == V3 export words | **YES** | all six `.mem` files parsed (hex words, address directives honoured): 0 mismatches out of 2688+896+896+960+2008+128 = 7576 words |
| campaign parameter **files** differ from V3 export **only** by the timestamp in the header comment | **YES** | campaign files were regenerated 2026-11-19 01:56 from the same checkpoint (`b329c62f...`) and differ from the 2026-11-18 22:48 V3 files in exactly one comment character run per file; that is why the file sha256 differs (`bnn_weights.mem` b6cd1fcc... vs 7d33cfdf...) while the numeric content is identical. The campaign README's "data-line SHA256" values describe the word content, and they match the V3 words. |
| stimuli byte-identical to the board assets | **YES** | sha256 above, both cases |
| in-tree IP parameter dir `ip/openofdm_rx/verilog/bnn_params` contains V3 words | **NO -- it contains V6 weights** | `provenance_check.py --candidate-params-dir` reports `NOT_V3_NUMERIC` for that directory; the V6 file hashes match the `canonical_file_sha256` values recorded in the V3 export manifest |

### Not proven (deliberately explicit)

* That the **programmed bitstream** contains the V3 parameters and the current sources.  The board
  build must inject the six V3 `.mem` images (e.g. via its own `cf_config/params` +
  `CE_PARAM_DIR`, as the previous board flow did in
  `openwifi-hw-cf2r2/channel_first/scripts/implement_board.tcl`).  The in-tree IP params dir is
  **V6**; a build that compiles it without an override will not match this reference.
  Check the build's injected directory with:
  `python provenance_check.py --check-params-dir <build>/cf_config/params`
  (verdict must be `V3_NUMERIC`; the reference images are the shipped
  `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3`). The board runs of 2026-11-21 closed this
  item empirically: the board record streams are byte-identical to the golden streams.
* That the new PS-free block design keeps the 100 MHz receiver / 200 MHz CE, phase-0 clock profile.
  The previous board design did (`board_clock_profile.json` in
  `openwifi-hw-cf2r2/channel_first/validation/s1/board_snapshot/cf_config/`, MMCM
  `CLKOUT0_PHASE 0.0`, `CLKOUT1_PHASE 0.0`); the campaign/V3 RTL simulation used 100 MHz / 200 MHz
  phase 0 ps.  The routed clock summary of the recorded PS-free build closed this item: both clocks
  rise at 0 ns (section 7, item 2).
* Any real-silicon timing/CDC effect or behaviour outside the two record streams.

### Differences between the campaign harness and the board harness (inert here, documented)

* Campaign: `dot11_tb` directly (no bridge/DMA), continuous playback, plus **300 flush zero
  samples** after the 16200 input samples.  The last record of both cases is at sample index
  15961, so the flush phase cannot change the record stream.  Board: `DRAIN 20000` clock cycles
  after the last sample, no extra sample strobes; that only delays END.
* Campaign record probe respects `enable` and never drops; the bridge records whenever the type
  mask allows and can drop when a per-type FIFO is full (RECORDS/DROPS registers).  Expected
  DROPS = 0, UNDERFLOW = 0; the comparator accepts `--drops`/`--underflow` and fails if non-zero.

---

## 4. Files in this directory

| file | purpose |
|---|---|
| `reference.json` | authoritative expected values + provenance pointers + hashes (see below); read by `compare_records.py` |
| `provenance.json` | raw provenance evidence of the reference DUT: file hashes, per-file diff classification, numeric mem comparison, candidate param-dir verdicts (recorded 2026-11-21; regenerate with `provenance_check.py --workspace`) |
| `golden_m7_snr22_b000_records.txt` | golden record stream, case 1 (board format) |
| `golden_m7_snr20_b000_records.txt` | golden record stream, case 2 (board format) |
| `compare_records.py` | offline board-records-vs-golden comparator (stdlib only) + `--self-test` |
| `provenance_check.py` | regenerates `provenance.json` (needs the research workspace); `--check-params-dir DIR` checks a build's parameter directory numerically against the shipped V3 images without it |
| `make_reference.py` | regenerates the golden copies + `reference.json` + runs the comparator self-test (needs the research workspace; writes to `work/golden_regen/`, never over the shipped files) |
| `README.md` | this file |

`reference.json` layout (all expected values cite a source path + sha256 somewhere below the value):

* `status`, `golden_stream_status` -- `FULL_STREAM_AVAILABLE` for both cases;
* `board_cases.<case>.stimulus` -- stimulus paths/hashes/sample count;
* `board_cases.<case>.expected_counters` -- `PKTS`, `FCS_OK`, derivations, `sources[]` (csv row +
  `fcs_out.txt` + record stream, each with path/sha256), caveats;
* `board_cases.<case>.expected_fcs` / `expected_hdr` / `expected_phylen` / `expected_sync` /
  `expected_csi_first5` / `expected_end` / `expected_record_counts_by_type`;
* `board_cases.<case>.golden_records` -- file, sha256, n_records, counts, source path+sha256,
  record-vs-dump consistency, per-packet outcome consistency;
* `board_design_reference` -- DUT description, V3 parameter sha256 list, prior clock profile;
* `provenance` -- verdicts + per-tree evidence + 200+ source hashes;
* `comparator` -- usage, pass rule, self-test verdict;
* `caveats`, `not_proven`.

---

## 5. Comparator usage

Requires only Python 3 (stdlib).  It never touches the board.

```
# PASS/FAIL a board_case.py record dump against the golden stream
python -B 5_board/golden/compare_records.py --case m7_snr22_b000 --board <board_records.txt> --drops <bridge DROPS> --underflow <bridge UNDERFLOW> --json compare_m7_snr22_b000.json

python -B 5_board/golden/compare_records.py --case m7_snr20_b000 --board <board_records.txt> --json compare_m7_snr20_b000.json

# golden vs golden (both cases PASS) -- board-free sanity check
python -B 5_board/golden/compare_records.py --case m7_snr22_b000 --board 5_board/golden/golden_m7_snr22_b000_records.txt

# the recorded board exports of 2026-11-21 against the golden streams
python -B 5_board/golden/compare_records.py --case m7_snr22_b000 --board 5_board/ce_coverage/board_records/m7_snr22_b000_records.txt
python -B 5_board/golden/compare_records.py --case m7_snr20_b000 --board 5_board/ce_coverage/board_records/m7_snr20_b000_records.txt

# summarize the golden reference only
python -B 5_board/golden/compare_records.py --case m7_snr22_b000 --golden-only

# comparator self-test on synthetic board-record files (PASS and FAIL cases)
python -B 5_board/golden/compare_records.py --self-test
```

Exit code 0 = PASS, 1 = FAIL, 2 = input error.  The printed summary and the JSON contain:
records counts by type (board vs golden), CSI payload sequence equality with mismatch count and
first mismatch positions, FCS flag sequence (board, golden, expected), END record vs samples
written, PKTS/FCS_OK vs expected, all per-type sequence checks, `full_stream_identical`
(information only), `verdict` and `failures`.

Pass rule: identical per-type sequences (timestamp + full payload, in order), identical counts by
type, exactly one END record and it is last, END payload == samples written, and
`PKTS`/`FCS_OK` equal to the expected counters; if supplied, `DROPS == 0` and `UNDERFLOW == 0`.

`--samples-written N` overrides the expected 16200 (use the number of samples the harness wrote if
it ever differs).  `--allow-trailing-zero` ignores zero padding in the record BRAM readback
(the harness should read exactly `S2MM_LENGTH` bytes, so it is normally not needed).

Self-test transcript (deterministic, both cases):
```
self-test case m7_snr22_b000 (golden golden_m7_snr22_b000_records.txt, 2701 records)
  m7_snr22_b000_identical            expect PASS got PASS OK
  m7_snr22_b000_bridge_order         expect PASS got PASS OK   (cross-type order deliberately changed)
  m7_snr22_b000_csi_corrupt          expect FAIL got FAIL OK
  m7_snr22_b000_fcs_flag_corrupt     expect FAIL got FAIL OK
  m7_snr22_b000_end_payload_wrong    expect FAIL got FAIL OK
  m7_snr22_b000_missing_end          expect FAIL got FAIL OK
  m7_snr22_b000_duplicate_record     expect FAIL got FAIL OK
  m7_snr22_b000_drops1               expect FAIL got FAIL OK
  m7_snr22_b000_zero_padding         expect PASS got PASS OK
  ... (same set for m7_snr20_b000)
SELFTEST-PASS
```

---

## 6. Reproducing / refreshing the evidence

```
python -B provenance_check.py --workspace <WS>
#   -> work/golden_regen/provenance.json; exit 0 only when the full DUT/parameter/stimulus provenance is proven
python -B make_reference.py --workspace <WS>
#   -> work/golden_regen/golden_<case>_records.txt + reference.json (+ provenance.json); runs the self-test
#   refuses to write a golden reference if provenance is not PROVEN
python -B compare_records.py --self-test
python -B provenance_check.py --check-params-dir <build>/cf_config/params     # no workspace needed
#   -> V3_NUMERIC / NOT_V3_NUMERIC against hardware/openwifi-hw-cf2r2/channel_first/model/params_v3
```

All scripts are stdlib-only. `<WS>` is a checkout of the research workspace that holds the
2026-11-19 RTL campaign and the V3 export (not part of this repository); only `compare_records.py`
and `--check-params-dir` are needed to use the reference.

---

## 7. Items of the board round (closed 2026-11-21) and checklist for a rebuild

The recorded build and board runs of 2026-11-21 closed the four items below. They remain the
checklist for a rebuilt bitstream.

1. **Parameter injection.** The recorded build read the V3 `.mem` images
   (`../ce_coverage/mapping_analysis.json`, `bitstream_parameter_binding`; not the in-tree V6
   `ip/openofdm_rx/verilog/bnn_params` content), and the board record streams equal the golden
   streams byte for byte.  For a rebuild: `provenance_check.py --check-params-dir <injected dir>`
   must print `V3_NUMERIC`.
2. **Clock profile.** The routed clock summary of the recorded build has the receiver clock at
   100.01 MHz and the CE clock at 200.02 MHz, both rising at 0 ns (excerpt:
   `4_fpga/tests/fixtures/timing_summary_excerpt.rpt.txt`).  A rebuild keeps CE phase 0 (MMCM
   `CLKOUT0_PHASE`/`CLKOUT1_PHASE` = 0.0), as in the validated board/v3 simulation.
3. **Board status registers.** Recorded values (`../ce_coverage/README.md` section 2):
   `PKTS` (0x34) = 10, `FCS_OK` (0x38) = 8 / 7 (`m7_snr22_b000` / `m7_snr20_b000`),
   `RECORDS` (0x2C) = 2701, `DROPS` (0x30) = 0,
   `UNDERFLOW` (0x28) = 0, `SAMPLES` (0x24) = 16200, `S2MM_LENGTH` = 2701*8 = 21608 bytes.
   Pass `--drops`/`--underflow` to the comparator.
4. Read exactly `S2MM_LENGTH` bytes of record BRAM (21608); do not dump a fixed larger buffer,
   or use `--allow-trailing-zero`.

If any of these differ on a rebuild, the comparator output tells which record type and which
index diverged first.
