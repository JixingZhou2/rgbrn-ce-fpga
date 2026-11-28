# 6_experiments - the experiments of the paper beyond the TGn-B baseline

Each sub-folder is one experiment: its scripts, the recorded results (CSV / JSON and other small files) and a README that states the paper item it supports, the boundary of that claim, the commands and what was not verified.
Large artefacts are release assets (`release/ASSETS.md`), never tracked. Section, table and figure numbers refer to the final manuscript.

For the final PS-containing board measurements, see the [PS replay guide](../5_board/ps/README.md).
The PS-free records indexed below document earlier replay, timing, utilization and power experiments.

## Index

| Folder | Paper item | Result (details and boundary in the folder README) | State |
|---|---|---|---|
| [`baselines_tgnb/`](baselines_tgnb/README.md) | Table I, Fig. 6, Sec. VI-B | TGn-B macro NMSE of RG-BRN -22.57 dB: lower than the tuned smoother by 3.18 dB, the DFT denoiser by 2.84 dB, the rank-4 PCA denoiser by 0.96 dB and the learned linear map by 0.52 dB; within 0.19 dB of the estimated-covariance LMMSE | recorded |
| [`gate_diag/`](gate_diag/README.md) | Sec. III-A, Sec. VI-B | frozen deployed weights: true packet SNR in the gate changes the macro NMSE by 0.014 dB; phase-consistent proxy changes by at most 0.015 dB for common-phase rotations up to 60 degrees | recorded |
| [`fixedpoint/`](fixedpoint/README.md) | Sec. VI-B, Sec. V | integer datapath against floating point: +0.0136 dB macro (95 % interval [+0.0018, +0.0259] dB) on 13,824 pairs | recorded |
| [`ablation/`](ablation/README.md) | Table II, Fig. 6(c), Sec. VI-B | single-stage retrainings (8 runs): the gate gains 5.1 dB at 40 dB; the 1-bit-body network leads its FP32 twin by 2.2 dB at 60 degrees | complete (two runs resumed after an interruption, recorded in the folder) |
| [`ablation_af/`](ablation_af/README.md) | Table II zero-shot A-F column, Sec. VI-B | the retrained variants on the TGn A-F test split: the gate keeps a 1.9 dB lead over the ungated network | recorded |
| [`lsdnn_baseline/`](lsdnn_baseline/README.md) | Table II dense-baseline rows (one and two hidden layers), Sec. I, Sec. VI-B | two real-valued dense networks on the LS average, same data and recipe (protocol fixed before the runs): behind the 1-bit-body network by 0.84 / 0.32 dB (macro) and 5.54 / 5.59 dB zero-shot on A-F | complete |
| [`per_bootstrap/`](per_bootstrap/README.md) | Sec. VI-A, VI-C, abstract | packet-error reductions of RG-BRN: 20.2 % [14.8, 25.6] against the openwifi receiver estimator, 38.3 % [33.7, 43.0] against LS (channel bootstrap) | recorded |
| [`resource_scope/`](resource_scope/README.md) | Earlier PS-free record | which LUT / DSP figure belongs to which scope; estimator share of the routed system (182,280 of 217,928 LUTs) | recorded |
| [`power/`](power/README.md) | Earlier PS-free record | measured INA226 rail power: programmable logic 2.768 W under the 160-batch campaign, 3.043 W programmed idle, 2.706 W idle afterwards; [`power/sysmon/`](power/sysmon/README.md): temperature / voltage operating point | recorded |
| [`dse/`](dse/README.md) | Table IV, Sec. V-F, Sec. IV-B | eight engine and bank configurations with bit-exact RTL latency from 7.09 to 32.09 us and four out-of-context syntheses | recorded |
| [`tgn_af/`](tgn_af/README.md) | Sec. VI-G, Fig. 8 | TGn A-F: TGn-B weights -17.58 dB and mixture weights -19.97 dB A-F macro; 15,227 of 172,032 binary weights change sign | recorded |
| [`af_baselines/`](af_baselines/README.md) | Sec. VI-G, Fig. 8(a), (b) | RG-BRN against covariance LMMSE: zero-shot class 5.90 dB ahead, profile-blind class 1.35 dB ahead | recorded |
| [`seeds/`](seeds/README.md) | Sec. VI-G | three final-stage seeds per A-F arm: standard deviation of the A-F macro at most 0.05 dB | complete |
| [`mixed_weights/`](mixed_weights/README.md) | Earlier PS-free record | first mixture-weight bitstream (setup slack -0.172 ns): 3 x 1,280 channel words equal the mixed-weight RTL reference; PER on three TGn-B points | recorded |
| [`board_af2/`](board_af2/README.md) | Earlier PS-free record | pre-registered board campaign on TGn A-F: 1,909 against 2,207 packet errors in 4,800 packets (13.5 % fewer, [11.4, 15.6]); mixture side first run on the first mixture build, its 4,800 main-stage outcomes reproduced by `board_tc` | recorded |
| [`af_per/`](af_per/README.md) | none (no number printed) | reduced-scale full-receiver PER pilot on TGn D / F in RTL simulation; no significant difference | recorded pilot |
| [`timing_closure/`](timing_closure/README.md) | Earlier PS-free record | implementation of the mixture design that meets all constraints at 200 / 100 MHz: WNS 0.000 ns, WHS +0.006 ns, WPWS +0.500 ns | recorded, closed |
| [`board_tc/`](board_tc/README.md) | Earlier PS-free record | board run of the timing-closed mixture bitstream: all 4,800 main-stage outcomes equal to `board_af2` (1,909 errors); CSI read-back of three cases (3,840 words) equal to the RTL capture | recorded |
| [`gatelevel_saif/`](gatelevel_saif/README.md) | none | record of an optional gate-level / SAIF study that is not a basis of the paper | records only |

## Entry points

Every folder has the target `exp-<folder name with hyphens>`. Without options it runs the board-free checks of the folder (where one exists) and prints the remaining commands; `-Run` also executes them; `-Print` executes nothing;
`-Dry` selects a plan or prepare-only mode where a tool has one; a dry run starts no training and no MATLAB: the `-Run` steps of `exp-ablation` and `exp-af-per`, which have no plan mode, are only printed. `.\run.ps1 exp-check` runs all board-free checks in one go (about 10 s, Python and numpy).

| Target (`.\run.ps1 <target>`) | Runs by default | Further steps with `-Run` | Needed for `-Run` |
|---|---|---|---|
| `exp-baselines-tgnb` | recorded numbers | repeat and compare (about 51 s) | asset `data_tgnb_v3` |
| `exp-gate-diag` | - | CPU check (about 92 s); `-Full` adds the full split | asset `data_tgnb_v3` |
| `exp-fixedpoint` (`-Dry`: input check) | - | subset check, full integer / float / C++ run | asset `data_tgnb_v3`, g++ |
| `exp-ablation` | check | 8 trainings, phase stress, summaries, A-F scoring | CUDA GPU, assets `data_tgnb_v3`, `tgn_af_data_mixed` |
| `exp-ablation-af` | check | CPU re-score of LS and the deployed weights | asset `tgn_af_data_mixed` |
| `exp-lsdnn-baseline` (`-Dry`: preflight) | check | re-scoring, 6 trainings, evaluation | CUDA GPU, the same two assets |
| `exp-per-bootstrap` | check | rebuild the per-packet table | asset `cpp_per_results` |
| `exp-resource-scope` | recompute tables | - | - |
| `exp-power` (= `power`) | recompute from the raw log | with `-Board`: boot image and boot script; prints the PS boot (`xsdb`) and campaign commands to run next | Vitis toolchain; then the ZCU102 (halts a processor core) |
| `exp-dse` (`-Dry`: XSim plan) | check | XSim sweep, synthesis queue, collection | Vivado 2025.2 |
| `exp-tgn-af` | audit | analysis: `eval -Profile tgn-af`; full chain: `data` / `train` | - (full chain: MATLAB, GPU, Vivado) |
| `exp-af-baselines` | - | repeat and compare (about 25 s) | three data assets |
| `exp-seeds` (`-Dry`: print commands) | check | 4 trainings | CUDA GPU, two data assets |
| `exp-mixed-weights` (= `mixed`) | offline analyses | with `-Board`: board tests | ZCU102, a mixed-weight bitstream, IQ cohort |
| `exp-board-af2` (`-Dry`: prepare-only) | check | screening and main campaign, analysis | ZCU102, both bitstreams, A-F banks, MATLAB libraries |
| `exp-af-per` | check | stimuli and XSim jobs | Vivado, Viterbi IP licence, MATLAB, asset `tgn_af_banks` |
| `exp-timing-closure` | check of the records | - (an attempt is started by hand, see the README) | Vivado, your own build checkpoint |
| `exp-board-tc` (`-Dry`: prepare-only) | check | board run: append `-- --bit <.bit> --ltx <.ltx>` (from an interactive `.\run.ps1` or `tools/repro.py`, not `powershell -File`) | ZCU102, a timing-closed bitstream |
| `exp-gatelevel-saif` | note only | - | - |

## Conventions shared by all experiments

* Run from the repository root; every path in the scripts is relative to it (found through `tools/repo_root.py` or `$RGBRN_ROOT`). Tools come from environment variables
  (`$env:VIVADO`, `$env:RGBRN_PYTHON`, `$env:RGBRN_JTAG_SERIAL`, ...; `python -B tools/repo_root.py` shows what resolves).
* Recorded results are tracked; **re-runs write to `work/` (git-ignored) or to the directory given with `--out`** and never overwrite them. Hardware flows refuse existing output directories.
* `<WS>`, `<PYTHON>`, `<VIVADO_ROOT>`, `<ABS>`, `<JTAG_SERIAL>` inside tracked JSON / Markdown records are the placeholders written by `tools/scrub_paths.py` where workstation paths, user and host
  names or the JTAG cable serial were removed. They document provenance only; no script reads them.
* Board experiments need a ZCU102, a JTAG cable, Vivado 2025.2 and a bitstream; bitstreams are not distributed (`NOTICE.md`, section 4), so use `build-board-psfree` for these historical flows (AMD Viterbi IP licence). A rebuilt bitstream is functionally equivalent, not byte-identical.
  Board scripts write to PL BRAM and registers only, except the power measurement (see its safety note).
  Nothing here power-cycles the board; the harness programs the PL with the bitstream it is given.
* Several CPU-sized experiments (`baselines_tgnb`, `af_baselines`, `gate_diag`, `fixedpoint`, `ablation_af`, `lsdnn_baseline`) compare a fresh run or a re-scoring with the tracked result; their data come from
  `python -B tools/fetch_assets.py --extract --only <asset>`.
* Numbers in the READMEs are copied from the JSON / CSV files named next to them. Where a number is not backed by a tracked file the README says so.
