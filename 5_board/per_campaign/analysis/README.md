# Board PER analysis -- PS-free ZCU102, 8 SNR points x 200 packets

**Status: PASS** (board campaign complete: 160/160 batches, 1600/1600 packets)
- criterion 1 (harness counters): **PASS**
- criterion 2 (board PER inside C++ Wilson 95% CI, <=1 point outside): **PASS** - all 8 points inside
- criterion 3 (paired agreement vs the 2026-11-19 RTL campaign): **PASS_PACKET_LEVEL** -
  160/160 overlapping packet pairs agree (agreement 1.0) and the 16/16 per-batch success counts
  are also equal.  The board-exported packet flags (`../paired/paired_fcs_flags.csv`,
  sha256 `ea6337fb...`) normalised to `../paired/paired_fcs_flags_normalized.csv`
  (sha256 `73887dff...`) are the packet-level evidence.

Work dir: `5_board/per_campaign/analysis/`.

---

## 1. Board PER vs the C++ behavioural reference

Board: `../board_per_batches.csv` (written by `../../harness/run_per_campaign.py`),
8 points x 20 batches x 10 packets = 200 trials/point, all batches `status=PASS`,
UNDERFLOW=0, DROPS=0.  Board PER = (200 - sum(fcs_ok)) / 200; the Wilson 95% interval uses the
score formula with z = 1.959964.

C++ reference: method `binary_cpp` ("TGn-B V3") from the three cumulative200 report trees
(200 packets/point), C++ interval from `per_wilson95_lower/upper`, recomputed by
`extract_cpp_per.py` and asserted equal to 1e-9.

| point | board errors/200 | board PER | board Wilson 95% | C++ PER | C++ Wilson 95% | board-C++ | inside C++ CI |
|---|---|---|---|---|---|---|---|
| m3_snr9  | 138 | 0.690 | [0.6228, 0.7500] | 0.700 | [0.6332, 0.7593] | -0.010 | yes |
| m3_snr10 |  78 | 0.390 | [0.3251, 0.4591] | 0.390 | [0.3251, 0.4591] |  0.000 | yes |
| m3_snr11 |  35 | 0.175 | [0.1286, 0.2336] | 0.155 | [0.1114, 0.2116] | +0.020 | yes |
| m3_snr13 |  10 | 0.050 | [0.0274, 0.0896] | 0.050 | [0.0274, 0.0896] |  0.000 | yes |
| m7_snr18 | 196 | 0.980 | [0.9497, 0.9922] | 0.975 | [0.9428, 0.9893] | +0.005 | yes |
| m7_snr20 | 102 | 0.510 | [0.4412, 0.5784] | 0.490 | [0.4216, 0.5588] | +0.020 | yes |
| m7_snr22 |  41 | 0.205 | [0.1549, 0.2663] | 0.200 | [0.1505, 0.2609] | +0.005 | yes |
| m7_snr25 |  19 | 0.095 | [0.0617, 0.1436] | 0.085 | [0.0537, 0.1319] | +0.010 | yes |

Machine-readable: `per_analysis.json` (full detail) and `per_analysis.csv` (one row per point).
The harness per-point aggregates are in `../summary.json` (status PASS) and agree with the CSV.

## 2. Criteria (from the P0-2 plan)

1. **Harness counters** (PASS): 20 batches per point, 10 packets per batch (PKTS=200/point),
   UNDERFLOW=0, DROPS=0, every batch `status=PASS`, and the `samples` column equals the sample
   count of the retained stimulus file for every batch.
2. **Board PER inside the C++ Wilson 95% CI** (PASS): 8/8 points inside; plan allows at most 1
   point outside.  Differences are <= 2 percentage points.
3. **Paired agreement >= 95% vs the 2026-11-19 RTL campaign** (**PASS_PACKET_LEVEL**):
   the dedicated packet-level campaign rerun (REC_MASK=0x04, FCS records) provides per-packet
   board FCS flags for all 16 overlapping batches (b000/b001 x 8 points, 20 packets/point).
   **160/160 packet pairs agree** with the campaign `rtl_packet_outcomes.csv` (agreement 1.0),
   and the per-batch success counts are also 16/16 equal (m3_snr9 4/4,4/4; m3_snr10 5/5,6/6;
   m3_snr11 10/10,9/9; m3_snr13 10/10,10/10; m7_snr18 0/0,0/0; m7_snr20 7/7,4/4;
   m7_snr22 8/8,9/9; m7_snr25 8/8,10/10).  Board case ids and stimuli are byte-identical to the
   RTL campaign cases.  Packet-level evidence: `../paired/paired_fcs_flags.csv`
   (sha256 `ea6337fb76cf9488e546bbe14082e5ead4e37e9665cde9d61a264c0c405c304e`) and its
   canonical long-format view `../paired/paired_fcs_flags_normalized.csv`
   (sha256 `73887dfff59a13c5848e32f5528b55da549623c41d8b3d43d0898c99909361d9`, produced by
   `../paired/normalize_paired_fcs.py` sha256 `5efa2330...`); per-point 20/20 pairs are in
   `per_analysis.csv` (columns `paired_packet_pairs`, `paired_packet_agreement`).

Interpretation note (kept for context): the C++ behavioural model agrees with the RTL campaign on
151/160 packet outcomes on these points (94.4%,
`criteria.3_paired_agreement.cpp_vs_rtl_baseline`); the board's 160/160 agreement with the RTL
receiver is consistent with the board carrying the identical RTL sources and V3 weights, whereas
the C++ model is a separate numerical reference.


## 3. Method

* Board PER: failures = 200 - sum(fcs_ok); missed detections count as errors (the harness asserts
  PKTS=10 per batch, so all 200 slots were detected here).
* Wilson score interval (two-sided, z = 1.959964):
  `(p + z^2/(2n) +- z*sqrt(p(1-p)/n + z^2/(4n^2))) / (1 + z^2/n)`.
* C++ reference: `binary_cpp` / "TGn-B V3" row of each cumulative200 `summary.csv`, cross-checked
  against `per_packet.csv` (20 batches x 10 packets, per-batch success counts consistent with
  the summary; batches b000/b001 = packet ids 0..19).
* RTL campaign: `rtl_packet_outcomes.csv` (per-packet fcs_pass) and
  `rtl_per_by_case.csv` (per-case packet_successes) from
  `../rtl_reference/` (shipped copies of the two campaign CSVs).
* Sample counts: MCS3 stimuli have 21000 samples, MCS7 16200; `cases_p0_2_per_200.json` records
  16200 for all (advisory; the harness logs the mismatch list and uses the real asset length).
  This analysis validates the board `samples` column against the IQ cohort stimulus files, not
  against that advisory field.

## 4. Packet-level paired export (landed; auto-detected)

The packet-level evidence lives in `../paired/` (harness run, `status=PASS` in
`../paired/paired_summary.json`; see also `../paired/README.md`):

* `paired_fcs_flags.csv` - board-exported source format, 160 rows, header
  `point,snr_db,batch,packet_ordinal,sample_index,fcs_ok`
  (sha256 `ea6337fb76cf9488e546bbe14082e5ead4e37e9665cde9d61a264c0c405c304e`);
  `packet_ordinal` = FCS-record order, `sample_index` = record timestamp.
* `<case_id>_fcs_records.txt` (16 files) - the hardware record streams (10 FCS + 1 END each,
  16 hex digits per line).
* `normalize_paired_fcs.py` (sha256 `5efa233082fb0962eab04c402d988695e5e5d4d2946df6474b28c797da079dfa`)
  - re-derives `case_id` from those record files and renames `packet_ordinal` to
  `packet_index`, writing the canonical `paired_fcs_flags_normalized.csv` (160 rows, columns
  `case_id,point,mcs,snr_db,batch,packet_index,sample_index,fcs_ok`,
  sha256 `73887dfff59a13c5848e32f5528b55da549623c41d8b3d43d0898c99909361d9`).
* `paired_summary.json` (sha256 `b16bd9d67869887f07a1cf9032441a23ddfcf2a1ef8fe7cfff0939f8994a5df5`)
  - harness status PASS, 16/16 batches, 160/160 packet rows.

REC_MASK note: the first attempt used `0x02`, which enables record type 1 (BYTE), not type 2
(FCS), and saturated the 4096-byte S2MM buffer (END timeout per batch).  The successful run uses
`0x04` (FCS); the root cause is documented in `../paired/README.md`.

`compare_board_per.py` auto-discovers `../paired/paired_fcs_flags_normalized.csv` (any CSV in that
directory is scanned) and accepts these per-packet layouts:
* one row per case with a 10-flag column `fcs_flags` and a `case_id`/`case` column (or
  `point`+`batch`, or `mcs`+`snr_db`+`batch`);
* long format with `packet_index` **or the harness spelling `packet_ordinal`** plus
  `fcs_pass`/`fcs_ok` (the harness CSV can therefore be fed directly via `--paired-fcs`);
* wide format `packet_0`..`packet_9` (or `pktN`/`fcsN`);
* a `records_file` column pointing at a bridge record stream for the batch.
The self-test covers a good and a corrupted paired export
(`selftest/paired_fcs_flags_ok.csv` / `..._bad.csv`).

## 5. Provenance (sha256 of every input/output)

Paths in this section name the **original files of the research workspace** (not shipped) and the
SHA-256 of their original bytes. The shipped copies are in this directory tree; `../../SOURCES.md` maps
each shipped file to its original and lists both hashes (they differ only where a file had to be scrubbed
of workstation paths).

Board / harness:
| artifact | sha256 |
|---|---|
| `verification/p0_2_board_per_20261121/board_per_batches.csv` | `5d76cf264f79ef8dfe1631bc5400410ed2398ef82137fea84d7948a5adef9434` |
| `verification/p0_2_board_per_20261121/summary.json` (harness, status PASS) | `23db852b48b187c8b2bb0b2cce5c53768dc5da542281615afce215111bb45f54` |
| `verification/p0_2_board_per_20261121/cases_p0_2_per_200.json` | `59f34ab3117e92c1cd1d323874f02064a0bea79df35a4d771e0af784fa20a260` |
| bitstream `openwifi-hw-cf2r2/results/jtag_full_200/zcu102_jtag_full.bit` | `b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1` |

C++ behavioural reference (`extract_cpp_per.py` sources, method `binary_cpp`):
| artifact | sha256 |
|---|---|
| `results/iscas2027_system_tgnb300_20261008/reports/cumulative200/summary.csv` | `9006181201ad862b9f8a6311a6a59920bfd3b02c34b474dd6d129b436c1e7e60` |
| `results/iscas2027_system_tgnb300_20261008/reports/cumulative200/per_packet.csv` | `ea765ad715f15e6cd0d075f3fea569ead2877caccf7c23359f22d77520783b05` |
| `results/iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/summary.csv` | `867ae5fbd1a564a1e982ebb236348de7f67056c42ee8acfc7a02c768c5ddc5bb` |
| `results/iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/per_packet.csv` | `0af5c5dfa1c9982e149a6fd524e22c8c1fe48c7e4369d4275dbe23638306e8cc` |
| `results/iscas2027_system_tgnb_mcs3_dense200_20261010/reports/cumulative200/summary.csv` | `8becba5e69fbcc163f6da471ddc44005750c4630d8d35c5414d41e197ddab7f2` |
| `results/iscas2027_system_tgnb_mcs3_dense200_20261010/reports/cumulative200/per_packet.csv` | `7e344adead34be1e7783cd1b43c4667c3beebd25d4ce5933b3f0686b4734adfc` |

RTL campaign (`verification/rtl_per_tgnb_20261119_0157/`):
| artifact | sha256 |
|---|---|
| `rtl_packet_outcomes.csv` | `c4fd302aac14618ba90f2e2f33438dc3a4f34b9ade0c02ad104dff6671e2100f` |
| `rtl_per_by_case.csv` | `867599355f34b0268d0340a115a18eb9c0479e32a2544431ea8ad25f094be170` |

Paired packet-level export (`../paired/`):
| artifact | sha256 |
|---|---|
| `paired_fcs_flags.csv` (board export, `packet_ordinal` format) | `ea6337fb76cf9488e546bbe14082e5ead4e37e9665cde9d61a264c0c405c304e` |
| `paired_fcs_flags_normalized.csv` (canonical long format) | `73887dfff59a13c5848e32f5528b55da549623c41d8b3d43d0898c99909361d9` |
| `normalize_paired_fcs.py` | `5efa233082fb0962eab04c402d988695e5e5d4d2946df6474b28c797da079dfa` |
| `paired_summary.json` (harness, status PASS) | `b16bd9d67869887f07a1cf9032441a23ddfcf2a1ef8fe7cfff0939f8994a5df5` |


Analysis outputs:
| artifact | sha256 |
|---|---|
| `cpp_per_reference.json` | `712c07ef7cbcd18a6f68cf8db87cb53a2f679197b9caf113b44c9ce84ed0756c` |
| `extract_cpp_per.py` | `06ccce375719a7d41df0df0084a43cf321de397ef5e118aee8ecf6b15309086b` |
| `compare_board_per.py` | `30e7c231eb62d8f27bff2315908f98ceb38dc25f53c6f34d6436770aadb34ce6` |
| `per_analysis.json` | `6a7eab44b40025f9388f8362a263d2003b2298ad314488cb9124e60134d0d85f` (contains its own full `provenance` block) |
| `per_analysis.csv` | `358f82daff9ee2f240e0c73ebce9845f9458f78abc43d2c409c081d95e506f18` |
| `selftest/selftest_results.json` | `dc25f26d8a717e5a781ce8a479ed075c3709058a309d92e316809f299a8528a6` (SELFTEST-PASS, 6 scenarios) |

## 6. Files and reproduction

| file | purpose |
|---|---|
| `extract_cpp_per.py` | extracts the C++ PER reference + Wilson cross-check -> `cpp_per_reference.json` |
| `cpp_per_reference.json` | C++ PER / CI / per-batch success counts / per-packet b000+b001 flags + source hashes |
| `compare_board_per.py` | board PER + CI, C++ comparison, paired packet/batch comparison, PASS/FAIL -> `per_analysis.json` + `per_analysis.csv` |
| `per_analysis.json`, `per_analysis.csv` | current results: PASS, criterion 3 `PASS_PACKET_LEVEL` (160/160 packet pairs) |
| `selftest/` | synthetic PASS / FAIL / incomplete campaign CSVs + analyses + `selftest_results.json` (6 scenarios, SELFTEST-PASS) |

```powershell
# board-free, recomputes the analysis from the recorded data (outputs to work\per_analysis\)
python -B 5_board\per_campaign\analysis\compare_board_per.py
# explicit pairing input (same result):
python -B 5_board\per_campaign\analysis\compare_board_per.py --paired-fcs 5_board\per_campaign\paired\paired_fcs_flags_normalized.csv
python -B 5_board\per_campaign\analysis\compare_board_per.py --selftest

# regeneration of the C++ reference from the three C++ campaign result trees (release asset
# cpp_per_results, or a research workspace given as --workspace <WS>); writes to work\per_analysis\
python -B tools\fetch_assets.py --extract --only cpp_per_results
python -B 5_board\per_campaign\analysis\extract_cpp_per.py --workspace work\cpp_per_results
```

Outputs default to `<repo>/work/per_analysis/` so the recorded `per_analysis.json/.csv` and
`selftest/` of this directory stay untouched; `--json` / `--csv` choose other targets. The tool
resolves the `iq_cohort/` stimulus paths of the case list against `$RGBRN_COHORT` or
`../iq_cohort/`; the cohort is only used to cross-check sample counts (optional).

`compare_board_per.py` exit codes: 0 = PASS or PARTIAL (or WAITING when the board CSV is absent),
1 = FAIL, 2 = missing input.  `per_analysis.json` keeps `status: PASS` only while criteria 1
and 2 pass and criterion 3 passes at the strongest available level; the level is recorded in
`criteria.3_paired_agreement.status` (`PASS_PACKET_LEVEL` or `PASS_BATCH_LEVEL_ONLY`) and
`criterion3_level_explicit` (currently `PASS_PACKET_LEVEL: 160 packet pairs (agreement 1.0), 16 batch pairs (agreement 1.0)`).
