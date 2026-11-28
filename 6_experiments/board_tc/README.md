# Board re-verification of the timing-closed mixture-weight bitstream

> This folder records the earlier PS-free test platform. See the [PS board evidence](../../5_board/ps/README.md) for the final manuscript.

**Status: DONE (run of 2026-11-26, 06:45 to 06:52 local time).** The run used the mixture-weight (TGn A-F) bitstream that meets all timing constraints ([`../timing_closure/`](../timing_closure/README.md)). Its five sanity batches equal the earlier outcomes, all 4,800 stage-M packet outcomes equal those of the first, functional mixture build, and the CSI read-back of three cases (3,840 words) equals the mixed-weight RTL capture.

In this PS-free replay the first functional mixture build (SHA-256 7bd2762d…5e44, setup slack −0.172 ns) provides the earlier paired outcomes.
See [the paired campaign](../board_af2/README.md) and [the first build](../mixed_weights/README.md).

## Set-up

| Item | Value |
|---|---|
| Bitstream | SHA-256 `8a27d850d17e4b309f205b759e4672ae90dad3624cfd4b9c9ab62dabb067fa93`, 26,510,915 bytes, written by attempt `att2_from_placed` ([`../timing_closure/bitstream_record.json`](../timing_closure/bitstream_record.json)); routed WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns. Not shipped (it contains AMD IP) |
| Board | ZCU102, JTAG only (Vivado 2025.2, JTAG-to-AXI): the PL is programmed at the start of each session and the scripts write PL BRAM and AXI registers; no power cycle, no flash write |
| Stimuli | steps 1 and 3: TGn-B stimuli of the earlier campaigns; step 2: case list and stimuli of stage M of `../board_af2/` ([`../board_af2/plans/stageM_cases.json`](../board_af2/plans/stageM_cases.json)) |

## Results [`recorded/`]

| Step | Content | Result | Compared with |
|---|---|---|---|
| 1 sanity | 5 batches (`m3_snr11` b000-b002, `m7_snr22` b000-b001), 50 packets | all 5 equal: 10, 7, 8, 8 and 8 of 10 packets decoded; no underflow, no dropped record | `../mixed_weights/per_mixed/` (per batch), `../board_af2/raw/M_sanity_mixed/` (per packet) |
| 2 stage M | 480 batches, 4,800 packets, 24 points | **0 packets differ**: `fcs_flags.csv` is byte-identical to that of the first mixture build; per-batch counters equal except the elapsed time; 1,909 errors (first mixture build 1,909, TGn-B weights 2,207) | `../board_af2/raw/M_campaign_mixed/`, `../board_af2/raw/M_campaign_v3/` |
| 3 CSI read-back | `m7_snr22_b000`, `m3_snr11_b000`, `m3_snr13_b000` | 3 x 1,280 = 3,840 channel words, 0 payload and 0 sample-index mismatches; each full stream of 2,701 64-bit records is byte-identical to the mixed-weight RTL record probe and to the read-back of the first mixture build | `../mixed_weights/rtl_mixed_run_20261124/`, `../mixed_weights/rtl_mixed_support.json`, `../mixed_weights/board_ce_mixed/` |

Stage M of this build against the TGn-B weights on the same packets (the board figures of Sec. VI-G):

* 1,909 against 2,207 packet errors, 13.5 % fewer; 418 packets decoded only with the mixture weights, 120 only with the TGn-B weights (exact McNemar p = 1.31e-39).
* Change of packet errors per profile: A -4.6 %, B +5.1 %, C -2.4 %, D -7.6 %, E -16.7 %, F -33.8 %.
* 8 of the 24 points are significant after Holm adjustment (each of the eight with adjusted p < 0.005), all of them on E and F and in favour of the mixture weights.
* The 95 % channel-bootstrap interval of the reduction, [11.4, 15.6] %, is computed from the same outcomes in [`../board_af2/cluster_bootstrap/`](../board_af2/cluster_bootstrap/).

CSI stream digests (SHA-256). The channel stream is one line per CSI word, sample index and {I, Q} in hexadecimal. The record file is the full stream of 2,701 records; the same value is recorded for the record probe of the mixed-weight RTL receiver (`model_records_sha256` of [`../mixed_weights/rtl_mixed_support.json`](../mixed_weights/rtl_mixed_support.json); the probe files themselves are not shipped):

| Case | Channel stream, board and RTL capture | Record file: this build, first mixture build and RTL record probe |
|---|---|---|
| `m7_snr22_b000` | `70324c4f...8b2d` | `7d5e90a9...00c2` |
| `m3_snr11_b000` | `655c054f...8c5c` | `24ba4c3c...5107` |
| `m3_snr13_b000` | `bff4ae36...4668` | `63300938...57f5` |

## Records [`recorded/`, `RECORDED.sha256`]

| File | Content |
|---|---|
| `tc_result.json` | result summary written by the run: bitstream and probe-file hashes, sanity, stage M, CSI cases |
| `tc_vs_functional.csv` | per packet: FCS flag of the first mixture build, of the timing-closed build and of the TGn-B weights |
| `run_log.txt` | `run.log` of the run: one line per step with exit code and result |
| `sanity_mixed_tc/`, `M_campaign_mixed_tc/` | `board_per_batches.csv` (per-batch counters), `fcs_flags.csv` (per-packet FCS flags), `summary.json` (session record); sanity also `sanity_check.json` |
| `ce/` | per case: `*_records.txt` (record stream of the board, one 64-bit word per line), `*_board_result.json`, `*_ce_h.json` (comparator result) |

The records are copies of the run's output passed through [`tools/scrub_paths.py`](../../tools/scrub_paths.py), which replaces workstation paths and the cable serial number by placeholders such as `<WS>` and `<JTAG_SERIAL>`. The CSV files and the record streams contain no such strings and are unchanged. Paths below `<WS>/verification/` name working folders of the campaign.

## Commands (repository root)

```powershell
python -B 6_experiments/board_tc/check_board_tc.py      # recomputes the results above (except the bootstrap interval) from recorded files; standard library, no board
```

A repeat on hardware needs a ZCU102, a JTAG cable, Vivado 2025.2 and a timing-closed mixture bitstream of your own build ([`../timing_closure/`](../timing_closure/README.md)):

```powershell
python -B 6_experiments/board_af2/scripts/gen_cohorts_af2.py M                 # stage-M stimuli (needs the A-F banks and libraries, see ../board_af2)
python -B tools/fetch_assets.py --extract --only iq_cohort_8x200               # stimuli of the sanity batches and CSI cases
python -B 6_experiments/board_tc/run_tc_board.py --prepare-only                # validates case lists and stimuli of steps 1 and 2; no Vivado, no hardware
python -B 6_experiments/board_tc/run_tc_board.py --bit <closed .bit> --ltx <.ltx>     # $env:VIVADO, $env:RGBRN_JTAG_SERIAL
```

A new run writes `analysis/`, `cases/`, `raw/` and `run.log` below `work/board_tc/run_<time>/`; an existing output directory is refused, and the run stops after step 1 if a sanity batch differs, or if the sanity session fails or does not record all five batches.

Exit code of a board run: 0 = every step that ran passed (sanity: five batches and driver exit 0; stage M: driver exit 0 and 4,800 packets; CSI: board and comparator exit 0, status PASS), 2 = sanity mismatch (run stopped), otherwise 1; `--prepare-only`: 3 = prepared, 1 = a preparation step failed.
Differences of stage-M FCS results (a packet decoded in one run and not in another) are reported in `analysis/` and do not change the exit code; a missed packet (a batch whose packet count differs from the stimulus) makes the board session end with status FAIL and the exit code 1.

## Files

| File | Content |
|---|---|
| `check_board_tc.py` | check of `recorded/` against the build record and the earlier records |
| `run_tc_board.py` | the three steps of the run |
| `recorded/`, `RECORDED.sha256` | the records and their hashes |
| (reused) `../board_af2/scripts/run_board_campaign.py`, `sanity_check.py` | board driver and sanity comparison; the run used copies byte-identical to the campaign-2 originals from which these were ported |

## Verification and limits

* `check_board_tc.py` checks the recorded hashes, the bitstream hash against the build record of `../timing_closure/`, and the sanity, stage-M and CSI results above against the earlier records; each CSI record file must have the SHA-256 of the mixed-weight RTL record probe (`../mixed_weights/rtl_mixed_support.json`).
* The recorded run used the campaign's scripts with fixed workstation paths. The ported `run_tc_board.py` of this folder has not been run on hardware.
* Stage M records FCS results only (record mask 0x04): it shows equal packet outcomes, not equal internal signals. The word-level CSI comparison covers the three TGn-B cases (30 packets).
* Not repeated with this build: the screening stage of `../board_af2/`, which selected the 24 points with the first mixture build and the TGn-B build; the pilot campaign (`../board_af2/pilot_campaign1/`); and the PER at three TGn-B points of `../mixed_weights/` (the sanity step replays 5 of its 60 batches).
* The stage-M stimuli are identified through the case list: this session and that of the first mixture build record the same case-list SHA-256, and the board driver refuses a stimulus whose SHA-256 differs from the list.
* Not copied here: stimuli, per-run records (`board_per_runs.jsonl`), per-batch FCS record files, job files and tool logs.
* One board, one run. Power was not measured with this bitstream.
* The bitstream is not shipped: the check compares recorded hashes and cannot hash the file again.
