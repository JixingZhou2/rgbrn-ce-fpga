# C++ full-PHY packet-error-rate campaigns (C++ channel estimator inside the openwifi receiver RTL)

This directory holds the code that produced the paper's **C++ behavioural system PER**: the complete
802.11a/g/n receiver RTL (openwifi/OpenOFDM) is simulated in Vivado XSim, its channel estimator is replaced by the
C++ double-precision model of the RG-BRN network (INT16 interfaces, DPI-C), and PER is counted over every
transmitted packet.  Three receivers are compared on identical transmissions:

| method id | mode | receiver channel estimator |
|---|---|---|
| `ls` | 0 | dual-L-LTF least squares (C++ path with weights unused) |
| `original_openwifi` | -1 | the native openwifi estimator (L-LTF + HT-LTF re-estimation, smoothing); no DPI linked |
| `binary_cpp` | 1 | RG-BRN V3 (TGn-B-adapted), C++ double model |

Campaigns (all TGn-B channel, 10-packet batches, isolated packet trials with a 20-sample receiver reset,
AWGN independent across SNR points and shared by the three methods):

| campaign | SNR points (dB) | planned packets / point | budget (cases / jobs / trials) | packets / point in the paper |
|---|---|---|---|---|
| MCS7 (`run_tgnb_system_campaign`) | 0, 5, 10, 15, 18, 20, 22, 25, 30, 35, 40 | 300 (3 stages of 100) | 330 / 990 / 9,900 | **200** (the run was stopped after stage 2 by `scripts/finish_tgnb_mcs7_200.py`) |
| MCS3 (`run_tgnb_mcs3_system_campaign`) | same 11 points | 200 (2 stages) | 220 / 660 / 6,600 | 200 |
| MCS3 dense (`run_tgnb_mcs3_dense_system_campaign`) | 7, 9, 11, 13 | 200 (2 stages) | 80 / 240 / 2,400 | 200 |

(budgets read from `scripts/prepare_tgnb_*system_campaign.py`).  The eight points of the paper table are MCS3 at
9/10/11/13 dB and MCS7 at 18/20/22/25 dB.

## Layout (a "campaign root")

`system_per_cpp/` is the root directory (`ROOT`) of the as-run scripts.  They hash-freeze their own sources by
repository-relative names (`scripts/...`, `paper_experiments/...`, the C++ model) and read earlier
evidence below `ROOT/results/`, so the layout of the research workspace is kept:

```
system_per_cpp/
  scripts/             campaign drivers, backend, window guard, verifiers, report builders, control scripts (as run)
  paper_experiments/   frozen software snapshot imported by the campaigns (data, models, export_cpp, cpp_reference,
                       system_stimuli, tgnb_*_stimuli, system_error_metrics, MATLAB packet generators, cpp/runner.cpp)
  cesim_min/           the trimmed simulator tree (see cesim_min/README.md): receiver RTL, C++ model, IP definitions
  examples/            method_specs_tgnb_v3.json (inputs of `prepare_tgnb_system_campaign.py --method-specs`)
  tests/               dry-run tests (no Vivado)
  results/             (git-ignored) frozen inputs and campaign outputs, see "Inputs"
  run_tgnb_*_campaign.py   three launchers that run scripts/<same name> (documented short commands)
  expected_cpp_per.csv     the recorded packet errors of the 24 (SNR point x method) cells of the paper table
  check_cpp_per.py         compares a campaign's reports/cumulative200/summary.csv with expected_cpp_per.csv
```

`paper_experiments/` here is a snapshot, not a second source of truth: the NMSE tools use
`3_simulation/paper_experiments`.  The two copies of `data.py`, `models.py`, `export_cpp.py`, `system_stimuli.py`
are byte-identical; `cpp_reference.py` differs (this snapshot compiles the C++ model of `cesim_min/ce_dpi`; see
"Adaptations").

## What you can run without Vivado (seconds)

```powershell
python -B -m unittest discover -s 3_simulation/system_per_cpp/tests -v     # 22 tests
python -B 3_simulation/system_per_cpp/cesim_min/tools/check_tree.py       # every file the backend opens exists or is declared generated
python -B 3_simulation/system_per_cpp/cesim_min/tools/trim_tools.py verify
python -B 3_simulation/system_per_cpp/check_cpp_per.py --require-all <campaign>/reports/cumulative200/summary.csv ...   # PER cells vs the paper
```

The tests execute the complete `prepare` step of the backend (copying and rewriting of the receiver sources,
testbench instrumentation, compile lists) and the reviewed window guard on a copy of `cesim_min` with a fake
Vivado directory, check that the frozen-source lists of the three campaigns resolve, and that no workstation
path remains.  They do **not** start XSim.

## Inputs

The campaign recipes are bound by SHA-256 to frozen inputs, which the scripts address as `ROOT/results/<name>`.
Of the campaigns, the release assets (`release/assets.json`) hold only the stimulus batches of the eight paper points
(`iq_cohort_8x200`) and the finished result trees without their backends (`cpp_per_results`); **none of the three
input rows below is a release asset**:

| path below `system_per_cpp/results/` | content | needed by |
|---|---|---|
| `receiver_tgnb_v3_20261008/model/best.pt`, `.../evaluation/cpp_export/receiver_checkpoint_weights.h` (+ `.manifest.json`), `.../evaluation/cpp_check/reference_check__zlg165z/report.json` | V3 checkpoint, C++ weights header, validated C++ check report | `prepare_*_campaign` (method specs) |
| `system_tgnb300_assets_20261008/`, `system_tgnb_mcs3_200_assets_20261009/`, `system_tgnb_mcs3_dense_assets_20261010/` (`waveforms/manifest.json`, `channel_bank/manifest.json`, `cases.json`, `stimuli/<case>/{stimulus.txt,packet_manifest.json}`) | transmitted packets, TGn-B channel bank, noisy IQ stimuli | `prepare_*_campaign`, `run_*_campaign` |
| `iscas2027_system_newmodel200_20261007/` (`launch_acceptance.json`, `backends/<method>/...`), `system_window_guard_validation_20261007/guard_validation_audit.json` | evidence of the earlier accepted receiver version | `validate_*_launch.py` (launch gate) |

The stimulus batches (`iq_cohort_8x200`, extracted to `5_board/per_campaign/iq_cohort/{mcs7,mcs3_200,mcs3_dense}/`)
are the same 160 batches that the board PER campaign uses.  **Limitations:**

* First row: the repository has the V3 checkpoint only as a portable copy
  (`2_training/checkpoints/paper_model/model.pt`, another file hash); the recorded C++ check report is not released.
* Second row: `1_dataset_generation/system_iq/` regenerates such libraries, but their manifests record the generator
  sources relative to the repository root, while the campaign scripts of this folder resolve them relative to this
  folder, so `prepare_*_campaign` refuses such a library (`declared_input_files`: file not found).  This folder's own
  `prepare_*_assets.py` require exclusion evidence of earlier campaigns that is not released.
* Third row: the launch-gate evidence (an earlier campaign generation and its 1 GB of backends) is not released.

So the full campaigns, in particular the *gated* pipeline (`validate_*_launch.py validate`,
`control_*.ps1 -Action Start`), cannot be re-executed from this repository and its assets alone; use the direct recipe
below, which needs none of these inputs, or request them from the authors.

## Procedure

All commands are run from `3_simulation/system_per_cpp` (Windows, PowerShell 5.1 or 7, Python 3.11+ with
numpy, scipy, torch, matplotlib).  Vivado/XSim 2025.2; the Viterbi IP needs an AMD licence.  None of the commands
below was executed by the packaging run (no Vivado job was allowed there); the Vivado-free parts are covered by
the tests above.

**1. Vivado-generated files** (once; see `cesim_min/README.md`):

```powershell
$env:VIVADO = '<directory that contains bin\vivado.bat>'
python -B cesim_min/tools/prepare_cesim_min.py            # IP wrappers + Viterbi netlist (or --viterbi-funcsim FILE)
python -B cesim_min/tools/check_tree.py --require-generated
```

**2. Direct recipe for one stimulus batch** (no historical evidence needed; this is what every campaign job does).  The weight header of the
recorded campaigns lies below `results/` (not shipped); export one from the tracked paper model first and pass it to `prepare`:

```powershell
python -B -m paper_experiments.export_cpp --checkpoint ../../2_training/checkpoints/paper_model/model.pt --out work/direct/receiver_checkpoint_weights.h
python -B scripts/system_error_rate_backend.py prepare --run-dir work/direct/binary_cpp --estimator cpp `
    --weights-header work/direct/receiver_checkpoint_weights.h
python -B scripts/system_error_window_guard.py --backend-dir work/direct/binary_cpp          # the receiver window guard used by every campaign backend
python -B scripts/system_error_rate_backend.py compile --run-dir work/direct/binary_cpp
python -B scripts/system_error_rate_backend.py run --run-dir work/direct/binary_cpp `
    --stimulus <batch>/stimulus.txt --case-name m7_snr20_b000 --mode 1 --packet-stride-samples <stride_samples of packet_manifest.json>
python -B -c "import json,sys; sys.path.insert(0,'.'); from paper_experiments.system_error_metrics import analyze_case; print(analyze_case('work/direct/binary_cpp/cases/m7_snr20_b000', json.load(open('<batch>/packet_manifest.json')), bootstrap_replicates=0))"
```

Use `--estimator original_openwifi --mode -1` (no `--weights-header`) for the native estimator and `--mode 0` on the `cpp`
backend for LS.  The guard and the receiver dumps are what the campaign scripts bind and audit; PER is the
count of packet slots without a uniquely matched header, exact PSDU and passing FCS (`system_error_metrics.py`).

**3. Full campaign** (as run):

```powershell
python -B scripts/prepare_tgnb_system_campaign.py --out results/iscas2027_system_tgnb300_new `
    --waveform-manifest results/system_tgnb300_assets_20261008/waveforms/manifest.json `
    --channel-bank results/system_tgnb300_assets_20261008/channel_bank/manifest.json `
    --cases-manifest results/system_tgnb300_assets_20261008/cases.json --method-specs examples/method_specs_tgnb_v3.json
python -B scripts/validate_tgnb_system_launch.py preflight --run-dir results/iscas2027_system_tgnb300_new
python -B scripts/validate_tgnb_system_launch.py validate  --run-dir results/iscas2027_system_tgnb300_new   # needs the launch-gate evidence
.\scripts\control_tgnb_system_campaign.ps1 -Action Start -RunDir results\iscas2027_system_tgnb300_new     # runs run_tgnb_system_campaign.py in the background
.\scripts\control_tgnb_system_campaign.ps1 -Action Status -RunDir results\iscas2027_system_tgnb300_new     # Pause / Resume / Cancel likewise
python -B scripts/verify_tgnb_system_campaign.py --run-dir results/iscas2027_system_tgnb300_new --out results/verify_new
python -B scripts/build_tgnb_system_report.py --run-dir results/iscas2027_system_tgnb300_new --out results/report_new --through-stage 2
python -B check_cpp_per.py results/iscas2027_system_tgnb300_new/reports/cumulative200/summary.csv
```

The MCS3 and dense campaigns use the same sequence with `prepare_tgnb_mcs3_system_campaign.py` /
`prepare_tgnb_mcs3_dense_system_campaign.py` (the dense one additionally takes `--dependency-dir` pointing at the MCS3
run) and the matching `validate_`, `control_`, `verify_`, `build_` scripts; `build_tgnb_mcs3_dense_combined_report.py
--base-run ... --dense-run ... --out ...` merges the 7/9/11/13 dB points with the base MCS3 run.  The prepared run is
bound to the Python executable, the sources and every input by SHA-256, so `prepare` and `run` must use the same
interpreter and the same checkout.

## Expected numbers

Packet errors out of 200 transmitted packets per cell (`expected_cpp_per.csv`; every cell was checked against the
`reports/cumulative200/summary.csv` of the three finished research campaigns when this table was packaged, 24 of 24
equal, by `check_cpp_per.py --require-all`):

| point | LS | original openwifi CE | RG-BRN V3 (`binary_cpp`) |
|---|---|---|---|
| MCS3, 9 dB | 194 (97.0 %) | 177 (88.5 %) | 140 (70.0 %) |
| MCS3, 10 dB | 140 (70.0 %) | 107 (53.5 %) | 78 (39.0 %) |
| MCS3, 11 dB | 71 (35.5 %) | 37 (18.5 %) | 31 (15.5 %) |
| MCS3, 13 dB | 22 (11.0 %) | 4 (2.0 %) | 10 (5.0 %) |
| MCS7, 18 dB | 200 (100 %) | 200 (100 %) | 195 (97.5 %) |
| MCS7, 20 dB | 154 (77.0 %) | 116 (58.0 %) | 98 (49.0 %) |
| MCS7, 22 dB | 68 (34.0 %) | 48 (24.0 %) | 40 (20.0 %) |
| MCS7, 25 dB | 20 (10.0 %) | 18 (9.0 %) | 17 (8.5 %) |

The Wilson 95 % intervals are in `expected_cpp_per.csv` (`wilson95_low`, `wilson95_high`).  A fresh campaign is the
same experiment executed again on the same stimuli; whether every packet outcome is reproduced bit for bit on another
machine and Vivado version has not been checked.

## Adaptations of the as-run scripts

The scripts are the workspace scripts after `tools/scrub_paths.py` (workstation paths, user and host names removed)
with these mechanical edits; everything else is byte-identical:

1. `scripts/system_error_rate_backend.py`: `TREE = ROOT/"cesim_min"`, the template directory is `sim_template/`; Vivado
   from `--vivado`, else `$VIVADO`/`$CF_VIVADO`/`$HWAXI_VIVADO` or `PATH` (install directory, `vivado.bat` or `bin`);
   `@VIVADO@`/`@VITERBI_FUNCSIM@` tokens in the compile lists; `xsim.ini` from the Vivado
   install when the template has none; default weights = `cesim_min/ce_dpi/ce_core_weights_s16mr_pc.h`.
2. The frozen C++ source names `claude_work/ce_core/ce_core_model.cpp|ce_core.h` became `cesim_min/ce_dpi/...` in the
   three `prepare_*_campaign`, `build_tgnb_mcs3_dense_combined_report` and `prepare_tgnb_receiver_training` (same bytes).
3. `generate_system_waveforms.py`, `generate_tgnb_channel_bank.py`, `prepare_tgnb_*_assets.py`: MATLAB executable from
   `--matlab` (install directory or `matlab.exe`, checked before any output is created), else
   `$MATLAB`/`$MATLAB_ROOT`/`$RGBRN_MATLAB`, else `matlab` on `PATH` (the dense asset script needs no MATLAB); the
   reference stimulus is `1_dataset_generation/data_generation/reference_iq.txt` (byte-identical to the receiver test
   input used before).
4. `paper_experiments/cpp_reference.py`: `CORE = cesim_min/ce_dpi`, compiler discovery: `--compiler`, `$CXX`, `g++` on
   `PATH`, then the MinGW of Vivado (`$VIVADO`/`$CF_VIVADO`/`$HWAXI_VIVADO`/`$VIVADO_HOME` or `vivado` on `PATH`).
5. `tests/test_system_error_rate_backend.py`: the one test that called `prepare_backend` uses the fake-Vivado fixture.

Not included: the figure helpers of the earlier paper draft (`plot_*`, `build_paper_results.py`) and the training-run
orchestrators.  `prepare_tgnb_receiver_training.py` and `run_tgnb_receiver_training.py` are shipped only because every
campaign script imports small helpers from them (`atomic`, `load`, `sha`, `stamp`, `declared_input_files`,
`protected_files`, `runner_lock`, `process_identity`); their training entry points import modules that live elsewhere
(`receiver_training`, `tgnb_receiver_data` in `2_training/`, `evaluate_tgnb_receiver_model` in `3_simulation/baselines/`) and
are not used by a PER campaign.  The legacy modules that the campaigns still import (`run_system_error_rate.py`,
`prepare_system_error_newmodel.py`, `verify_newmodel_system_error_campaign.py`, `build_system_error_report.py`) are included.
A scan of all imports of `scripts/` and `paper_experiments/` finds no other module that is missing from this directory.

## Not verified

* No XSim run, no Vivado step, no MATLAB run and no campaign was executed while packaging this directory.
* The Vivado-regenerated IP wrappers and the Viterbi netlist (2025.2) were not compared with the files of the research run
  (Viterbi netlist generated by Vivado 2024.2 there); `div_gen_xlslice_0_0` is an RTL equivalent (`cesim_min/README.md`).
* The gated pipeline needs the earlier-generation launch evidence that is not released (above).
