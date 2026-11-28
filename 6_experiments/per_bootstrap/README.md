# Cluster bootstrap of the pooled packet-error reductions (C++ estimator model in the RTL receiver, TGn-B)

Paper claim supported: **Sec. VI-A (protocol), Sec. VI-C (packet error rate), the abstract, the introduction and the conclusion.** Where the openwifi receiver estimator's packet error rate (PER) lies in (0.1, 0.9)
(a-priori rule: MCS3 at 9, 10, 11 dB and MCS7 at 20, 22 dB), RG-BRN makes 387 errors in 1,000 packets against 485 for the openwifi receiver estimator and 627 for LS, i.e. it removes
**20.2 % [14.8, 25.6]** of the openwifi estimator's packet errors and **38.3 % [33.7, 43.0]** of LS's (95 % intervals from a bootstrap over the 200 channels that both MCS share, 10^6 resamples). The manuscript also quotes the same totals over the eight points that the
board ran as well (609, 707, 869 errors; 13.9 % and 29.9 % fewer); those are point estimates and carry no interval.

Every number below is read from a file of this folder (cited in brackets) or printed by `check_per_bootstrap.py`.

## Two cluster definitions

| Script | Cluster | Clusters | Reduction vs the openwifi estimator | Reduction vs LS | Used by |
|---|---|---:|---|---|---|
| `per_cluster_bootstrap_channel.py` | one channel realisation: all its packets at every pooled SNR point **of both MCS** | 200 | 20.2 % [14.8, 25.6] | 38.3 % [33.7, 43.0] | **the manuscript** (10^6 resamples, computed by the script; the 20,000-resample run is recorded in `recorded/channel_cluster_result.json`) |
| `per_cluster_bootstrap.py` (first version) | one waveform id of one MCS (channel and payload), MCS3 and MCS7 drawn separately | 400 | 20.2 % [15.2, 25.2] | 38.3 % [34.3, 42.3] | not printed; it treats the two MCS as independent although they replay the same channels [`recorded/result.txt`] |

The point estimates are the same; the channel clusters give the wider, conservative interval. The manuscript prints the 10^6-resample ends (against the openwifi estimator: unrounded 14.8438 and 25.6000; against LS: 33.6874 and 43.0177). The recorded 20,000-resample run (`recorded/channel_cluster_result.json`, two decimals) has 25.55 (unrounded 25.5459) as the upper end against the openwifi estimator, which rounds to 25.5; the difference is Monte-Carlo variation.
By channel, RG-BRN has fewer errors than the openwifi estimator in 91 channels and more in 22 (two-sided sign test p = 3.7e-11), and fewer than LS in 144 and more in 2 (p = 2.4e-40).

The same record holds a second set labelled `eight_board_points` (415 / 507 / 673 errors) whose point list is MCS3 9/10/11/13/15 dB and MCS7 20/22/25 dB. **That is not the eight-point board set** (MCS3 9/10/11/13 dB, MCS7 18/20/22/25 dB; 609 / 707 / 869 errors); the manuscript quotes nothing from it, and it should not be cited.

## Boundary of the claim

* **Simulation, not board.** The packets come from the three C++-model campaigns of `3_simulation/system_per_cpp/`: the complete OpenOFDM receiver RTL in Vivado XSim with the estimator replaced by the
  double-precision C++ model of RG-BRN (V3 weights, INT16 interfaces, DPI-C). The board PER is a separate measurement (`5_board/per_campaign/`).
* **Comparators.** The openwifi receiver estimator (`original_openwifi`) also refreshes its estimate from the HT-LTF; LS (`ls`) and RG-BRN (`binary_cpp`) use the two L-LTF symbols and the HT-LTF edge tones. The percentages compare
  RG-BRN with those two methods on identical packets (same channel, payload and noise realisation).
* **Scope.** Static TGn-B channels, 128-byte frames, 200 packets per point and method, MCS3 and MCS7, one bootstrap seed. The waterfall points are fixed by the a-priori rule above; the interval says how
  the pooled ratio of error counts varies over the channel clusters. It is not a significance test (the exact McNemar tests of the manuscript are separate) and it does not include
  the Monte-Carlo variation of the receiver noise inside a cluster (each cluster contributes its recorded outcomes at every pooled SNR point).
* The second line of `recorded/result.txt` pools all eleven points that the three campaigns share (428 / 519 / 686 errors; 17.5 % [12.4, 22.6] and 37.6 % [33.8, 41.5], 400 clusters); it is **not** quoted in the manuscript and
  it is not the eight-point board set.
* The paired channel-bootstrap intervals of the SNR gains at 50 % PER (Sec. VI-C) are not computed here; see `7_paper_results/`.

## Design of the bootstrap

* Input: the per-packet outcomes (`packet_error` of every transmitted packet; a missed packet counts as an error) of RG-BRN (`binary_cpp`), the openwifi receiver estimator and LS at the points of the set, and the channel identifier of every waveform (`recorded/channel_ids.csv`; MCS3 waveform i and MCS7 waveform i use the same channel).
* One resample draws 200 clusters with replacement, sums the error counts of the three methods and forms `1 - errors(RG-BRN) / errors(comparator)`. The manuscript's intervals use 10^6 resamples (`numpy.random.default_rng(1)`, drawn as 50 chunks of 20,000); the recorded run used 20,000 resamples with the same seed.
  The interval is the 2.5 and 97.5 percentile of the resampled reductions. The point estimate uses the original error counts.

## Commands (repository root; Python 3.11+ with numpy)

```powershell
python -B 6_experiments/per_bootstrap/check_per_bootstrap.py                      # a few seconds: RECORDED.sha256, both bootstraps, comparison with the records and the manuscript numbers
python -B 6_experiments/per_bootstrap/per_cluster_bootstrap_channel.py --out work/per_bootstrap/channel_cluster_result.json   # the printed intervals; writes only below work/
python -B 6_experiments/per_bootstrap/per_cluster_bootstrap.py --out work/per_bootstrap/result.txt                           # the 400-cluster version
# rebuild the compact tables from the C++ campaign results (release asset cpp_per_results, 16 MB) and compare:
python -B tools/fetch_assets.py --extract --only cpp_per_results
python -B 6_experiments/per_bootstrap/check_per_bootstrap.py --campaign-root work/cpp_per_results
python -B 6_experiments/per_bootstrap/extract_per_packet.py --out work/per_bootstrap/per_packet_cpp.csv
```

Nothing writes into `recorded/` (`--out` must not exist).

**Tolerances of the check.** Error counts must be equal; the point reductions must agree with the records within 0.05 percentage points (the printed rounding); the interval ends within 0.3
percentage points. The recorded intervals are percentiles of 20,000 resamples: with the numpy version of the recorded run (2.5.2) they are identical to the recorded ones, another random-number
stream can move an interval end by a few tenths of a point, which is the reason for the wider tolerance.

## Files

| File | Content |
|---|---|
| `per_cluster_bootstrap_channel.py` | the channel-cluster bootstrap and sign tests (the manuscript's intervals) |
| `per_cluster_bootstrap.py` | the 400-cluster version (first recorded run); also prints the eight board points without an interval |
| `extract_per_packet.py` | builds the compact table from the three campaign `per_packet.csv` files (asset `cpp_per_results`); refuses an existing output file |
| `check_per_bootstrap.py` | the CPU check described above |
| `recorded/per_packet_cpp.csv` | compact per-packet table: 7,200 rows = 12 points x 3 methods x 200 packets (`mcs, snr_db, method, waveform_id, packet_error`); identical to the table rebuilt from the staged asset `cpp_per_results` |
| `recorded/channel_ids.csv` | 400 rows `mcs, waveform_id, channel_id` (200 distinct channels), taken from the same three campaign files |
| `recorded/channel_cluster_result.json`, `recorded/result.txt` | the two recorded results (2026-11-25); a leading byte-order mark of `result.txt` was removed |
| `RECORDED.sha256` | SHA-256 of the recorded files (verified first by the check) |

Source of the compact table: `iscas2027_system_tgnb_mcs3_200_20261009/reports/cumulative200/per_packet.csv` (SHA-256 `0af5c5df...6e8cc`), `iscas2027_system_tgnb_mcs3_dense200_20261010/reports/combined200/per_packet.csv`
(`f79343fa...c8143`) and `iscas2027_system_tgnb300_20261008/reports/cumulative200/per_packet.csv` (`ea765ad7...83b05`), the files of the C++ PER campaigns of `3_simulation/system_per_cpp/`
(asset `cpp_per_results`, `release/ASSETS.md`). The twelve points are the waterfall set, the eleven shared points and the eight board points (their union).

## Differences to the scripts of the recorded runs

The recorded scripts read the three campaign files from a fixed research-workspace directory. These versions read the compact tables or `--campaign-root` and accept `--out`; `per_cluster_bootstrap.py` also accepts `--resamples` and `--seed`
and prints a third line for the eight board points without an interval. Clustering, resampling and percentile code are unchanged.

## Not verified

* The per-packet files themselves are results of the C++ campaigns; their regeneration needs Vivado, the AMD Viterbi IP licence and hours to days (`3_simulation/system_per_cpp/README.md`) and was not repeated here.
* Intervals on the 8-point board set were not computed (the manuscript quotes none).
* `check_per_bootstrap.py --campaign-root` was not re-run on the asset after the channel-id table was added (the table was built from the research copies of the three campaign files).
