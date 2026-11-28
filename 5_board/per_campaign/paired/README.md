# Paired packet-level PER evidence (P0-2)

Run: `5_board/harness/run_paired_per.py --timeout-s 600` (one hw_axi session,
bitstream programmed once). Result: **PASS**, 16/16 batches, 160/160 packet rows,
wall 47.0 s.

Purpose: packet-level evidence for the 16 batches that overlap the
2026-11-19 RTL campaign (b000/b001 of all 8 SNR points), so paired agreement can be
checked against `../rtl_reference/rtl_packet_outcomes.csv`
(at batch level the campaign already PASSes all 8 points).

## Inputs / configuration

The job file of the run (`paired_job.json`) and the console logs are run products and are not shipped;
`run_paired_per.py --prepare-only` rebuilds the job from the case list and the IQ cohort.

* bitstream: `zcu102_jtag_full.bit` (not distributed; recorded hash below)
  (sha256 `B355228FCE9F7C441D0B2ADFA0916A6A5A4A85B7004B35D5E5BBFCC042AEA8C1`)
* cases: `../cases_p0_2_per_200_resolved.json` (per-batch samples 21000 for
  MCS3 points, 16200 for MCS7; sha256 recorded in `paired_summary.json`)
* REC_MASK = `0x00000004` (FCS records only; END is always written),
  rec_bytes 4096, DRAIN 20000, settle 5 ms, MM2S length = 4*samples per batch.
* Per batch: IQ write + head/tail readback check -> register sequence with a
  clean DMA restart -> run -> poll bridge STATUS[4] -> poll DMA S2MM idle ->
  read counters -> read the 11-record S2MM stream from the record BRAM.

## Root cause of the first (failed) attempt

First attempt used `bridge_rec_mask = 0x00000002`, intending FCS. In
`ofdm_rx_dma_bridge.v` the mask is indexed by record type:
`ev_valid[0]=byte_out_strobe & r_mask[1]`, `ev_valid[1]=fcs_out_strobe & r_mask[2]`,
`ev_valid[2]=pkt_header_valid_strobe & r_mask[3]`, `ev_valid[3]=fcs & r_mask[4]`
(PHYLEN), `ev_valid[4]=csi_valid & r_mask[5]`, `ev_valid[5]=equalizer & r_mask[6]`,
`ev_valid[6]=(sp_rise|lp_rise) & r_mask[7]`. So **bit t enables record type t**:
0x02 enables BYTE (type 1), not FCS (type 2). Every packet then emits ~137 BYTE
records, the 4096-byte S2MM buffer saturates before END can drain, and the bridge
stays in PLAY with END clear -> 20 s END timeout per batch. Diagnostic evidence
(not shipped, logs): the mask 0x02 run measured samples=8121, records=548 BYTE, underflow=1,
STATUS=0x000002a1; the mask 0x00 run STATUS=0x00000381.

Fix: REC_MASK=`0x00000004` (FCS) => 10 FCS records + END = 88 bytes, far inside
4096; plus a clean DMA restart (DMACR bit1 pulse + write-1-to-clear on DMASR) before
every batch so a halted DMA from a failed batch can never wedge the next one.

## Outputs (this directory)

| file | content |
|---|---|
| `paired_fcs_flags.csv` | 160 rows, header `point,snr_db,batch,packet_ordinal,sample_index,fcs_ok` (one row per FCS record; packet_ordinal = FCS-record order, sample_index = record timestamp) |
| `<case_id>_fcs_records.txt` (16 files) | record stream, 16 hex digits/line: 10 FCS + 1 END = 11 records each (END last, timestamps increasing) |
| `paired_batches.csv` / `paired_runs.jsonl` | per-batch facts / assertions |
| `paired_summary.json` | status PASS, wall time, per-point aggregates, per-file sha256s, root-cause note |

Per-point packet-level result (20 packets each):

| point | packets | FCS_OK | PER |
|---|---|---|---|
| mcs3 9 dB | 20 | 8 | 0.600 |
| mcs3 10 dB | 20 | 11 | 0.450 |
| mcs3 11 dB | 20 | 19 | 0.050 |
| mcs3 13 dB | 20 | 20 | 0.000 |
| mcs7 18 dB | 20 | 0 | 1.000 |
| mcs7 20 dB | 20 | 11 | 0.450 |
| mcs7 22 dB | 20 | 17 | 0.150 |
| mcs7 25 dB | 20 | 18 | 0.100 |

The m3_snr9 b000/b001 result (8/20 FCS_OK, PER 0.60) matches the
RTL campaign values (packet_successes 4+4 = 8/20) exactly.


## Analysis inputs (which file is canonical)

The packet-level comparator (`../analysis/compare_board_per.py`) consumes a
long-format CSV with `case_id` / `packet_index` / `fcs_ok` columns.

* **Canonical analysis input: `paired_fcs_flags_normalized.csv`** (160 rows,
  columns `case_id,packet_index,fcs_ok`, sha256
  `73887dfff59a13c5848e32f5528b55da549623c41d8b3d43d0898c99909361d9`; produced by `normalize_paired_fcs.py` from the 16 `<case_id>_fcs_records.txt`
  files and consumed by the integrated packet-level comparison, which reports
  160/160 packet pairs agreeing, agreement 1.0, criterion 3 PASS_PACKET_LEVEL).
* `paired_fcs_flags.csv` remains the **board-exported source format**
  (`point,snr_db,batch,packet_ordinal,sample_index,fcs_ok`, 160 rows, sha256
  `ea6337fb76cf9488e546bbe14082e5ead4e37e9665cde9d61a264c0c405c304e`), written
  directly by `5_board/harness/run_paired_per.py` from the hardware record streams.  It is
  the primary evidence; the normalised file is a column-renamed view of the same
  16 x (10 FCS + END) record exports, not a new board run.
