# TGn D / F full-receiver packet error rate with the C++ estimator models in the RTL receiver: reduced-scale pilot

Paper claim supported: **none of the numbers of this folder is printed in the manuscript.** The folder records the simulation pilot that preceded the board campaigns of [`../board_af2/`](../board_af2/README.md) (Sec. VI-G, TGn A-F), which compared the TGn-B weights with the
mixture weights with 200 packets per point because the receiver simulation was too slow for that sample size. What this pilot supports is the statement of what it could and could not resolve:
**at MCS3, 12-21 dB, with 15 to 25 packets per point, the complete receiver runs unmodified on TGn-D and TGn-F test channels with the TGn-B weights and with the mixture weights, the mixture weights fail 11 of 50 paired packets
on the TGn-F waterfall against 15 for the TGn-B weights and 15 for LS (exact sign test p = 0.2188), and no PER difference of this pilot is significant.**

Every number below is read from a file of this folder (cited in brackets) or printed by `check_af_per.py`.

## Boundary of the claim

* **Reduced scale.** MCS3 only; profiles TGn-F (12, 15, 18, 21 dB) and TGn-D (12, 15 dB) only; 25 packets at F 12 dB, F 15 dB (three methods; 15 for the original estimator) and D 12 dB, 15 packets at F 18 dB, F 21 dB and D 15 dB; no 200-packet point.
  Profiles A, B, C, E and all MCS7 points were **not run**. The Wilson 95 % intervals are 0.19-0.38 wide (`summary.csv`), so differences of a few packets are not resolvable.
* **Simulation, not board.** The receiver is the Vivado XSim functional model of the openwifi / OpenOFDM receiver; the RG-BRN estimator is the double-precision C++ model (INT16 interfaces, DPI-C) with the TGn-B weights (V3) or the mixture weights
  (checkpoint `127248e1...` of the A-F campaign, exported with the unchanged exporter). The openwifi comparator (`original`) also refreshes from the HT-LTF; LS and RG-BRN use the two L-LTF symbols (and the HT-LTF edge tones).
* **Channels.** TEST split of the A-F channel banks (11,520 channels per profile), never used for training or validation (`assets/independence.json`, `all_passed = true`: seeds disjoint, no exact FIR shared with train or validation, six profiles).
* **Derived quantities** (`snr_gain_DERIVED.csv`, `alignment_nmse_per.csv`) are log-interpolations and a simple effective-SNR model on 2-4 points that carry the sample-size uncertainty; they are not measured SNR gains.
* The mixture-weight board and the closed-loop timing question are not part of this folder (`../mixed_weights/`).

## Design

* **Four methods on bit-identical stimuli** (same packets, channels, payloads and noise samples): `original` (openwifi estimator, no C++ model; mode -1), `ls` (C++ estimator in LS mode, dual L-LTF; mode 0), `v3` (RG-BRN, TGn-B weights, mode 1),
  `mixed` (RG-BRN, mixture weights, mode 1). `original` ran only at F 12 dB (25 packets) and F 15 dB (15 packets).
* **Packets.** HT-MF, MCS3 (16-QAM 1/2), 124-byte payload + CRC32 = 128-byte PSDU, one packet per 2,100-sample slot, 200-sample gap and 20-sample receiver reset; waveform template i of the 200 MCS3 templates of the TGn-B system campaign;
  packet i of a profile always uses TEST-bank channel `perm_p[i]` (a seeded permutation of the 11,520 test channels, `numpy.random.SeedSequence([20261125, 0xC4A11, profile_index])`) and, per SNR, the noise stream
  `_rng(20261125, "tgn-af-per-v1", "main", profile, 3, i, snr_db, "noise")`. SNR = received active-packet power before the ADC over the injected complex AWGN variance; INT16 rounding and saturation (0 clipped components in all 20 jobs).
* **PER decision** (`3_simulation/system_per_cpp/paper_experiments/system_error_metrics.py`, unchanged): header match, every PSDU byte equal to the transmitted PSDU and exactly one passing FCS; every transmitted slot is in the denominator.
* **Jobs.** One job = one stimulus holding the listed SNR points of one profile and packet range = one XSim run per method (start-up of one run is 2-4 minutes, so a job packs several SNR points): `main1` = packets 0-14 at F 12 / 15 / 18 / 21 dB and D 12 / 15 dB
  (10 jobs), `main2` = packets 15-24 at F 12 dB (four methods), F 15 dB and D 12 dB (three methods) (10 jobs). Every job has the initial-FFT-history window guard of the TGn-B campaigns (counters: rejects 0, unknowns 0 in all 20 jobs).
* The SNR points were chosen a priori from the TGn-B MCS3 transition (the planned pilot-based selection was aborted after about 45 minutes because the simulation was 3.4 times slower than in October; `logs/jobs_timeline.txt`).

## Results (MCS3; errors / packets, PER, Wilson 95 % interval) [`summary.csv`]

| Profile | SNR (dB) | Packets | Original openwifi CE | LS | RG-BRN TGn-B weights | RG-BRN mixture weights |
|---|---:|---:|---|---|---|---|
| F | 12 | 25 | 11/25 = 0.44 [0.27, 0.63] | 13/25 = 0.52 [0.33, 0.70] | 12/25 = 0.48 [0.30, 0.67] | 10/25 = 0.40 [0.23, 0.59] |
| F | 15 | 25 (original 15) | 3/15 = 0.20 [0.07, 0.45] | 2/25 = 0.08 [0.02, 0.25] | 3/25 = 0.12 [0.04, 0.30] | 1/25 = 0.04 [0.01, 0.20] |
| F | 18 | 15 | - | 1/15 = 0.07 [0.01, 0.30] | 1/15 = 0.07 [0.01, 0.30] | 1/15 = 0.07 [0.01, 0.30] |
| F | 21 | 15 | - | 0/15 = 0.00 [0.00, 0.20] | 1/15 = 0.07 [0.01, 0.30] | 1/15 = 0.07 [0.01, 0.30] |
| D | 12 | 25 | - | 10/25 = 0.40 [0.23, 0.59] | 7/25 = 0.28 [0.14, 0.48] | 7/25 = 0.28 [0.14, 0.48] |
| D | 15 | 15 | - | 2/15 = 0.13 [0.04, 0.38] | 1/15 = 0.07 [0.01, 0.30] | 1/15 = 0.07 [0.01, 0.30] |

Paired comparison on identical packets (exact two-sided sign test on the discordant packets) [`paired.csv`, `pooled_paired.csv`]:

| Pool | Paired packets | Errors (first / second method) | Only the first fails / only the second fails | p |
|---|---:|---|---|---:|
| F 12 + 15 dB, mixture against TGn-B weights | 50 | 11 / 15 | 1 / 5 | 0.2188 |
| F 12 + 15 dB, mixture against LS | 50 | 11 / 15 | 1 / 5 | 0.2188 |
| F 12 + 15 dB, TGn-B weights against LS | 50 | 15 / 15 | 5 / 5 | 1 |
| F 12 + 15 dB (40 common packets), mixture against the original estimator | 40 | 11 / 14 | 3 / 6 | 0.5078 |
| F 12 - 21 dB, mixture against TGn-B weights | 80 | 13 / 17 | 1 / 5 | 0.2188 |
| D 12 + 15 dB, mixture against TGn-B weights | 40 | 8 / 8 | 0 / 0 | 1 |
| D 12 + 15 dB, TGn-B weights against LS | 40 | 8 / 12 | 0 / 4 | 0.125 |

Reading. The direction of every resolvable difference on F favours the mixture weights (F 12 dB: 10 against 12 failures; F 15 dB: 1 against 3; pooled 11 against 15 of 50), the two RG-BRN weight sets decode D 12 and 15 dB identically on all 40 packets, and
the TGn-B weights make as many errors as LS on the pooled F waterfall (15 and 15 of 50) and fewer on D (8 against 12 of 40). None of these differences is significant (smallest p = 0.125 for TGn-B weights against LS on D, 0.2188 for the pooled F waterfall); nothing in this folder supports or contradicts a PER gain.
Every failure is a decoded-PSDU / FCS failure except one packet (D 12 dB, LS) that also lost the header (`failure_reasons.csv`: 87 packets with a PSDU mismatch and no passing FCS, one with a missing header, summed over methods and points).
The effective-SNR model of `alignment_nmse_per.csv` maps the NMSE gains of the mixture weights over the TGn-B weights (+4.85 and +5.49 dB at F 12 and 15 dB, +3.16 and +3.13 dB at D 12 and 15 dB, interpolated from the 5-dB NMSE grid) to 1.13 and 1.52 dB (F) and 0.41 and 0.46 dB (D) of effective SNR;
the measured PER differences (-0.08 at F 12 and 15 dB, 0 on D) have the sign of that model but are not distinguishable from zero.
`snr_gain_DERIVED.csv` interpolates the SNR at PER 0.1 on F (LS 14.64 dB, TGn-B weights 15.93 dB, mixture 13.81 dB) between two points each; these crossings rest on 15-25 packets and are not measurements of an SNR gain.

## Commands (repository root, Python 3.11+)

Without Vivado (about 1 s, standard library only):

```powershell
python -B 6_experiments/af_per/check_af_per.py      # RECORDED.sha256, per-job consistency, the analysis scripts re-run on the recorded packets and compared with the recorded tables, headline counts, the seeded channel permutation of the stimulus generator (numpy)
python -B 6_experiments/af_per/scripts/summarize.py --plans main1 main2 --out work/af_per_summary   # summary.csv, paired.csv, snr_gain_DERIVED.csv from the per-packet records
python -B 6_experiments/af_per/scripts/pooled.py --out work/af_per_summary
python -B 6_experiments/af_per/scripts/make_analysis.py --out work/af_per_summary --summary-dir work/af_per_summary
python -B 6_experiments/af_per/scripts/failure_report.py main1 main2 --out work/af_per_summary
```

Repeat the simulation (Vivado 2025.2 XSim + AMD Viterbi decoder IP licence, MATLAB for the waveform libraries; hours): the receiver back end, window guard and PER decision are those of the campaign root `3_simulation/system_per_cpp/`; read
[`../../3_simulation/system_per_cpp/README.md`](../../3_simulation/system_per_cpp/README.md) first (Vivado-generated files once: `python -B 3_simulation/system_per_cpp/cesim_min/tools/prepare_cesim_min.py`).

```powershell
python -B tools/fetch_assets.py --extract --only tgn_af_banks                           # work/tgn_af/banks (TEST splits of the six A-F banks)
python -B 1_dataset_generation/system_iq/prepare_tgnb_system_assets.py --out work/system_tgnb300_assets            # MATLAB: MCS7 library (the MCS3 library is paired with it)
python -B 1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py --out work/system_tgnb_mcs3_200_assets  # MATLAB: the 200 MCS3 waveform templates used here
python -B 6_experiments/af_per/scripts/check_independence.py                            # independence evidence (work/af_per/assets/independence.json)
Set-Location 3_simulation; python -B -m paper_experiments.export_cpp --checkpoint ../2_training/checkpoints/tgn_af/mixed_af/best.pt --out ../work/af_per/assets/mixed_af_weights.h; Set-Location ..
python -B 6_experiments/af_per/scripts/af_per.py make-cases --plan 6_experiments/af_per/plans/main1.json    # stimuli below work/af_per/stimuli; compare their SHA-256 with plans/main1_cases.json
python -B 6_experiments/af_per/scripts/af_per.py run --plan 6_experiments/af_per/plans/main1.json --workers 10 # one result JSON per (job, method) in work/af_per/results/main1
python -B 6_experiments/af_per/scripts/af_per.py make-cases --plan 6_experiments/af_per/plans/main2.json ; python -B 6_experiments/af_per/scripts/af_per.py run --plan 6_experiments/af_per/plans/main2.json --workers 10
python -B 6_experiments/af_per/scripts/cpp_check_mixed.py                                # C++ double / float against PyTorch for the mixture header on 216 A-F test pairs (needs a C++ compiler)
python -B 6_experiments/af_per/scripts/memguard.py <master pid>                          # optional, memory-starved machines only (suspends the simulators, never kills them)
```

`$env:RGBRN_AF_PER_OUT` (or `--out`) moves the run directory (default `work/af_per`, git-ignored); `$env:RGBRN_TGN_AF_BANKS` and `$env:RGBRN_SYSTEM_IQ_ROOT` move the banks and the waveform libraries. Nothing writes into the recorded files of this folder.

`af_per.py run` exits 0 only when every queued job completed (it prints the failed and not-run counts) and refuses a `--workers` / `--slots` set without a slot for a queued back end (slot 2 runs `original`, slots 1, 7 and 8 `mixed`, slots 0, 3-6 and 9 `ls` and `v3`; plans with `original` jobs need at least 3 workers).
`summarize.py` exits 1 when a plan has no result or a failed job has no result.

What a repeat needs and costs, as recorded: 4,404-4,541 s per 30-packet job and 1,311-1,427 s per 10-packet job with ten XSim processes in parallel on the shared workstation (`jobs.csv`), 1 h 47 min of wall clock for the 400 packet simulations (`logs/jobs_timeline.txt`: `main1` 18:45-20:04, `main2`
20:05-20:32 local on 2026-11-25); the simulator ran about 3.4 times slower than in the October TGn-B campaigns because the machine was shared (campaign record: 100-110 receiver clock cycles per second against about 365). The Python analysis is seconds. Whether a fresh campaign reproduces every packet outcome on another machine and Vivado version was not checked;
the stimulus SHA-256 values in `plans/main*_cases.json` are the yardstick for the stimuli.

## Files

| File | Content |
|---|---|
| `scripts/af_per.py` | driver: `make-cases` builds the shared stimuli of a plan, `run` runs one XSim receiver per (job, method) with up to ten workers (resumable; one result JSON per job) |
| `scripts/af_stimuli.py` | stimulus generator (TEST-split channels, seeded permutation, noise streams, INT16 stimulus and packet manifest); also used by `../board_af2/` |
| `scripts/make_main_plan.py` | plan from a compact spec (`plans/main1_spec_v2.json`, `plans/main2_spec.json`); reproduces `plans/main1.json` and `plans/main2.json` exactly |
| `scripts/summarize.py`, `pooled.py`, `make_analysis.py`, `failure_report.py`, `plot_per.py`, `nmse_table.py` | counts, Wilson intervals, paired sign tests, pooled tests, DERIVED SNR gains, NMSE alignment, failure census and job bookkeeping, the figure, the NMSE table of the A-F study |
| `scripts/check_independence.py`, `scripts/cpp_check_mixed.py` | independence evidence of the channels; numerical check of the mixture C++ export |
| `scripts/memguard.py` | memory guard for the simulation master (Windows, `psutil`) |
| `check_af_per.py` | the CPU check |
| `plans/` | `main1_spec_v2.json`, `main2_spec.json`, `main1.json`, `main2.json` (job lists) and `main1_cases.json`, `main2_cases.json` (stimulus and manifest SHA-256 of every job; paths below `work/af_per`) |
| `results/main1/`, `results/main2/` | 20 per-job result JSON files: per-packet outcomes (`success`, header / PSDU / FCS flags, failure reasons), guard counters, wall time, weights hash |
| `summary.csv`, `paired.csv`, `pooled_paired.csv`, `snr_gain_DERIVED.csv`, `alignment_nmse_per.csv`, `analysis_tables.md`, `failure_reasons.csv`, `jobs.csv`, `per_vs_snr.png` | derived tables and the figure of the pilot |
| `assets/independence.json`, `assets/cpp_check_mixed_report.json`, `assets/mixed_af_weights.manifest.json`, `assets/nmse_af_test_per_snr.csv` | independence evidence; C++ check of the mixture export (passed, 216 samples); export manifest (header SHA-256 `e229b9b1...`); NMSE per profile and SNR used by the alignment |
| `provenance.json` | hashes and identities of every input as recorded by the campaign (checkpoints, headers, banks, waveform manifests, script files of the campaign, back ends) |
| `logs/jobs_timeline.txt` | the chronological record of starts, restarts, aborts and the reduction of the plan, kept as written (hash-bound); the other jobs that one line mentions are jobs of other experiments (ablation and seed trainings, a Vivado run) that ran at the same time on the shared workstation |
| `RECORDED.sha256` | SHA-256 of every recorded file above |

Not shipped: the stimuli (2.8 MB for `main1` and `main2`, regenerated by `make-cases`), the 17 compiled back-end snapshots with their case directories (770 MB), the mixture C++ header (282 KB, regenerated by the export command above), the run logs of the jobs, the aborted pilot (LS only, six SNR x eight packets,
stopped after about 45 minutes), the two-packet smoke run that preceded the campaign (0 errors of 2 for every method; it used an earlier plan format), the speed calibration scripts (`partial_pilot.py`, `speedtest.py`, `make_pilot_plan.py`) and the campaign's provenance collector
(`collect_provenance.py`; it hashed files of the research workspace, its output is recorded as `provenance.json`). Workstation paths inside the recorded JSON appear as `<WS>/...` placeholders; the stimulus paths of the case lists are rewritten to `work/af_per/...`.

## Differences to the scripts of the campaign

The scripts are the campaign's files after `tools/scrub_paths.py` with path lookups instead of workstation paths (repository root, `3_simulation/system_per_cpp` as campaign root, run directory `work/af_per`, banks `work/tgn_af/banks`, waveform libraries below `work/`) and these additions that change no computation:
`af_per.py --out`; the analysis scripts take `--out` (a new directory, never the recorded folder) and `--root` / `--summary-dir` for their inputs (default: this folder); `make_main_plan.py` refuses to overwrite an existing plan; `nmse_table.py` and `check_independence.py` take `--out`.
The V3 C++ header is `3_simulation/cpp/receiver_checkpoint_weights.h`: it differs from the header of the campaign (SHA-256 `434e7cdc...`) in two comment / tag lines only (the checkpoint hash of the portable checkpoint instead of `b329c62f...`), so the weights are the same.
`provenance.json` lists the SHA-256 of the campaign's script files; the repository copies differ by the edits above.

## Not verified

* Profiles A, B, C, E and MCS7; 200-packet points; a pilot-based selection of the SNR points; equivalence of this campaign with the October TGn-B results on the same stimuli (the stimulus replay used for calibration was stopped before it finished).
* The simulation was not repeated for this repository (Vivado / XSim, hours); the check re-runs the Python analysis on the recorded per-packet records only.
* Whether a fresh campaign on another machine reproduces every packet outcome.
