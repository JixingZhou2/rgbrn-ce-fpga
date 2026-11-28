# Validation record — `3_simulation/`

Commands actually executed while packaging this directory, with exit codes, key
outputs and the items that remain unverified. Logs and run directories were
generated outside version control; the RTL run directory was removed after the
evidence below was extracted (it is reproducible with one command and is ignored
by git). Nothing here is a new scientific measurement.

Environment used for packaging:

| Item | Value |
|---|---|
| OS | Windows (PowerShell 7) |
| Python | 3.12.14 (`<python>`) |
| NumPy / PyTorch | 2.5.2 / 2.14.0+cu130 (CPU execution) |
| C++ compiler | Vivado-bundled MinGW GCC 6.2.0 (`.../Vivado/tps/mingw/6.2.0/win64.o/nt/bin/g++.exe`; no system `g++` on `PATH`) |
| Vivado / XSim | 2025.2 (SW build 6299465) |
| Checkpoint | `2_training/checkpoints/paper_model/model.pt`, SHA-256 `3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d` (portable V3 serialization; original scientific checkpoint SHA-256 `b329c62f…`, see `2_training/checkpoints/paper_model/provenance.json`) |

All commands below were run from the repository root unless stated otherwise.

## 1. Entry points and clean imports

| # | Command | Exit | Key output |
|---|---|---|---|
| 1.1 | `python -B 3_simulation/run_eval.py --help` | 0 | 60-line usage text (flow A options) |
| 1.2 | `python -B 3_simulation/run_cpp_check.py --help` | 0 | 75-line usage text (flow B options) |
| 1.3 | `python -B 3_simulation/rtl_cosim/run_rtl_sim.py --help` | 0 | 51-line usage text (flow C options) |
| 1.4 | `python -B 3_simulation/run_rtl_sim.py --help` (convenience launcher) | 0 | same usage text |
| 1.5 | `python -B -c "import sys; sys.path.insert(0,'3_simulation'); import paper_experiments.data, ...models, ...export_cpp, ...cpp_reference, ...cpp_check, ...evaluate, ...receiver_data; print('IMPORTS_OK')"` | 0 | `IMPORTS_OK 0.1.0` |

## 2. Flow A — PyTorch evaluation (`run_eval.py`)

The real TGn-B CE test set is produced by `1_dataset_generation/` (needs
MATLAB WLAN Toolbox) and is not shipped, so flow A was exercised end-to-end on a
small **artificial** smoke dataset generated ad hoc with the repository's own
`paper_experiments.data.generate_dataset` (Plane A, 6 profiles × 2 channels ×
8 SNRs = 96 pairs, `split=test`, seed 20261002). It is not a paper measurement
and is not shipped.

```powershell
python -B 3_simulation/run_eval.py `
  --data $env:TEMP\rgbrn_pkg_validation\synthetic_ce_test.npz `
  --checkpoint 2_training\checkpoints\paper_model\model.pt `
  --out $env:TEMP\rgbrn_pkg_validation\ce_eval `
  --no-plots --allow-domain-shift --bootstrap 100
```

Exit code **0**. Methods `ls` and `RG-BRN`; macro linear NMSE (dB) on the
artificial data: `ls = -10.44`, `RG-BRN = -12.30`; sample_count 96,
unique_channels 12. Outputs written: `summary.csv`, `macro_summary.csv`,
`per_sample_errors.csv`, `manifest.json` (`--no-plots`, so no `nmse.png`;
`training_seed_summary.csv` is only produced when several training seeds are
compared). `--allow-domain-shift` was required because the artificial dataset
declares Plane A rather than the V3 checkpoint's
`receiver_lltf_replay_approx_v1` domain; the default (no flag) domain-mismatch
rejection was exercised earlier and raised the expected error.

## 3. Flow B — C++ reference (`run_cpp_check.py`)

### 3.1 Compilation

The Vivado-bundled MinGW GCC 6.2.0 compiled `3_simulation/cpp/ce_core_model.cpp`
plus `3_simulation/paper_experiments/cpp/runner.cpp` for both precision modes
inside the check below (`build_manifest.json` in each compiled-reference
directory; `compile_returncode` absent = success). Compiler command used by the
wrapper (Windows):

```
g++.exe -O2 -std=c++11 -static -static-libgcc -static-libstdc++ \
  -DCE_WEIGHTS_H="<repo>/3_simulation/cpp/receiver_checkpoint_weights.h" \
  -DCE_REAL=double|float -I <repo>/3_simulation/cpp \
  <repo>/3_simulation/paper_experiments/cpp/runner.cpp \
  <repo>/3_simulation/cpp/ce_core_model.cpp -o ce_reference.exe
```

A manual `g++` invocation with the same flags from a PowerShell array failed
only because PowerShell strips the inner quotes of
`-DCE_WEIGHTS_H="…"`; the wrapper (Python `subprocess` list) passes the argument
correctly and both precisions compiled and ran.

### 3.2 Numerical check on the artificial smoke dataset

```powershell
$env:CXX = '<Vivado>\tps\mingw\6.2.0\win64.o\nt\bin\g++.exe'
python -B 3_simulation/run_cpp_check.py `
  --data $env:TEMP\rgbrn_pkg_validation\synthetic_ce_test.npz `
  --checkpoint 2_training\checkpoints\paper_model\model.pt `
  --out $env:TEMP\rgbrn_pkg_validation\cpp_check
```

Exit code **0**, `report.json` `"passed": true`; all checks true:

| Check | Value |
|---|---|
| `double_pointwise` (C++ double vs PyTorch FP64) | true; max normalized component error `1.22e-13` (< 1e-9 gate) |
| `float_aggregate_nmse` (C++ float vs PyTorch FP32/FP64) | true; largest per-SNR delta `3.3e-4 dB` (< 0.005 dB gate) |
| `int16_io_round_clip_double` / `_float` | true (exact round-to-even/clip on the INT16 interface) |
| `all_predictions_finite` | true |

Samples: 96; Torch 2.14.0+cu130; per-SNR NMSE table written to
`nmse_by_snr.csv` (e.g. double NMSE −6.65 dB at 0 dB SNR, −26.01 dB at 35 dB on
the artificial data — not comparable to paper figures). The optional
`--trace-activations` path was not executed during packaging (it was exercised
in the earlier release process; see the repository docs).

### 3.3 Packaged floating header binding (`--weights`)

The bundled `cpp/receiver_checkpoint_weights.h` (SHA-256
`56777ed3…b1844d`) and its adjacent `export_cpp` manifest were validated end to
end against the shipped V3 checkpoint on the same artificial dataset:

```powershell
$env:CXX = '<Vivado>\tps\mingw\6.2.0\win64.o\nt\bin\g++.exe'
python -B 3_simulation/run_cpp_check.py `
  --data $env:TEMP\rgbrn_pkg_validation\synthetic_ce_test.npz `
  --checkpoint 2_training\checkpoints\paper_model\model.pt `
  --weights 3_simulation/cpp/receiver_checkpoint_weights.h `
  --out $env:TEMP\rgbrn_pkg_validation\cpp_check_packaged_weights
```

Exit code **0**, `report.json` `"passed": true` with all five checks true; the
report's `weight_binding` records `checkpoint_sha256 =
3d531722…` and a matching `weights_sha256`. This proves the packaged header and
manifest correspond to the shipped checkpoint; the numerical result is the same
kind of artificial-data smoke check as 3.2, not a paper measurement.

## 4. Flow C — `.pt` → RTL parameters → RTL co-simulation (`rtl_cosim/`)

### 4.1 Full 12-frame RTL run (background job)

```powershell
$env:CF_VIVADO = '<Vivado>'
python -B 3_simulation\rtl_cosim\run_rtl_sim.py `
  --checkpoint 2_training\checkpoints\paper_model\model.pt --frames 12
```

Exit code **0**, wall clock **278.6 s**; the launcher printed
`CF-RUN-PASS-SIMULATION …\verification\run_20261118_232828\summary.json`.
Run directory size 179 MB (removed after evidence extraction; git-ignored and
regenerated by the same command).

Tool chain (recorded by the run, `simulation/commands.json`, all exit 0):
`xsc` DPI compile 2.0 s, `xsc` link 0.8 s, Vivado batch project +
IP simulation-target regeneration 118.1 s, `xvlog` 1.1 s, `xelab` 74.2 s,
`xsim` 73.3 s.

Key results:

```
outer summary.json : status = PASS_SIMULATION, frames = 12, traffic = saturated,
                     checkpoint_sha256 = 3d531722c673fdcee005939ca73ead7fc7253a497bf6a6f0500e2db1ad52a83d
inner summary.json : status = PASS, cpp_bit_exact = true,
                     spatial_coverage columns/committed = 6144/6144, lane_columns = 3072/3072
                     overlap: both engines busy with queued work 1280/1024 cycles,
                              108/108/108 logical jobs admitted/started/completed,
                              reset cancellation: 2 engines interrupted, 1 queued job cancelled, 0 stale events
python_integer_comparison.json      : status PASS, compared_values 344064 (= 12*7*4096), mismatches 0
python_full_integer_comparison.json : status PASS, reference independent_python_integer_complete_ce,
                                      map_values 393216 (= 12*8*4096), h_components 1536,
                                      scalar_values 36, mismatches 0
python_comparison.json              : passed true, worst NMSE -36.356 dB (< -30 gate),
                                      max SNR difference 0.0286 dB (< 0.04 gate),
                                      max gate difference 1.5e-5 (< 1e-4 gate)
```

Exported V3 parameter hashes recorded by the run (file-level SHA-256):
`bnn_weights 4ba536a4…`, `bnn_rsign d77a7ad4…`, `bnn_rprelu 27f206c5…`,
`bnn_affine 50e21890…`, `bnn_fp_layers 91c71f37…`, `bnn_snr 2c4f4af3…`
(full values in the summary excerpt in section 4.4). The run also confirms the
simulated parameters are byte-identical to the exported model
(`parameter_sha256` re-checked by `run.py`).

The 12 frames are the retained CE L-LTF fixtures
`rtl_cosim/openwifi-hw-cf2r2/results/bnn_r/{r_i2m2_ref,r_i2m2_v25}/ce_y_in.txt`
(SHA-256 recorded in `simulation/input_manifest.json`); they are cycled for
longer runs and are not new independent samples.

### 4.2 Parameter-export cross-check

`tools/export_rtl_parameters.py` was run on the bundled floating header
(SHA-256 `56777ed3…`, bound to the same portable V3 checkpoint):

```powershell
python -B 3_simulation\tools\export_rtl_parameters.py `
  --header 3_simulation\cpp\receiver_checkpoint_weights.h --out $env:TEMP\rgbrn_pkg_validation\rtl_params
```

Exit code **0**; wrote six MEM files, `bnn_params.json`, `ce_core_params_fx.h`
and `export_manifest.json` (`saturated values: none`). Canonical parameter-word
hashes matched the parameters exported by the RTL run exactly (all six MEMs):

```
weights   e1f6c5a1…   rsign  a7e2ab64…   rprelu 38410bc9…
affine    86f548d0…   fp    24a32f2b…   snr    789511ce…
```

This shows the checkpoint exporter used by the co-simulation and the standalone
header exporter produce the same fixed-point parameter words for V3.

The exported V3 words differ from the reference v6 snapshot in
`rtl_cosim/openwifi-hw-cf2r2/channel_first/model/` (expected: that snapshot is
the earlier v6 receiver parameter set; the exported run manifest correctly reports
`matches_canonical_parameters: false`).  The paper's TGn-B board
bitstream (`bitstream_v3_full_200`) was built with the V3 parameter set
(`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3`); the v6 snapshot is the earlier parameter set that the
standalone core flows keep as their default.

## 5. Flow D - full-receiver RTL PER smoke campaign (`full_receiver_per/`)

One retained 10-packet TGn-B batch is included as a smoke input (the 16-batch paper cohort is listed in
`full_receiver_per/cases/cases_cohort16.json`; its stimuli are the release asset `iq_cohort_8x200`).  The smoke run was
executed end to end:

```powershell
$env:CF_VIVADO = '<Vivado>'
python -B 3_simulation/full_receiver_per/run_rtl_per.py --viterbi-funcsim <locally generated model> --out work/full_receiver_per/smoke3 --workers 1
```

Exit code **0**, end-to-end wall clock **22.2 min**.  Stages: Viterbi functional
simulation model generation about 4 min (AMD evaluation licence; done once and
reused via `--viterbi-funcsim`), private Vivado project + IP simulation targets
145.4 s, DPI compile/link 3.1/3.0 s, `xvlog` 4.8 s, `xvhdl` 2.8 s,
`xelab` 239.2 s, XSim case 929.2 s.

`summary.json`: `status = PASS`, `failed_cases = 0`; the testbench reported
`TB-FULL-DONE reason=EOF input_samples=16200 ... received_fcs=10` and the CF
adapter `CF-RX-PARAM-PASS words=7576` with 10 completed CE checks.

Measured result for the retained batch (MCS7, 20 dB, 10 packets):
**PER 30.0 %** (3 errors, Wilson 95 % 10.8-60.3 %), payload BER 7.17 %, payload
coverage 100 %.  The same batch in the development-workspace V3 campaign gave the
same 3/10 errors, so the packaged flow reproduces the workspace RTL result on the
same input.  Paired comparison with the bundled C++ rows for these 10 packets:
RTL 30.0 % vs C++ 20.0 %, packet agreement 90 %, 1 RTL-only error, exact McNemar
p = 1.000.  `plot_per.py` produced the figure from the same tables.

Run directory size: 440 MB (private project, DPI library, simulator snapshot and
one worker).  The six exported MEM data-line SHA-256 values equal the
development-workspace V3 RTL run.  Details and the not-verified list are in
`full_receiver_per/VALIDATION.md`.

## 6. Not verified during packaging

The following items were **not** executed and must not be claimed as verified:

1. Flows A and B on the real TGn-B CE test dataset (13,824 pairs). That dataset
   is produced by `1_dataset_generation/` with MATLAB WLAN Toolbox and is not
   shipped here; the paper's absolute NMSE values are therefore not re-measured
   in this package. The artificial 96-pair dataset above validates the code
   path only.
2. Any new BNN training/checkpoint; this directory consumes the shipped V3
   checkpoint unchanged.
3. `--implement` (synthesis/place-and-route of the stream engine) and the FPGA
   board flow; the RTL wrapper intentionally does not expose it. No bitstream,
   timing/resource report or board measurement was produced by this directory
   (the paper's board tests and measured power are in `5_board/` and
   `6_experiments/power`).
4. The C++ full-PHY MCS3/MCS7 PER campaigns were not re-run by this packaging; their code
   and the trimmed receiver tree are in `system_per_cpp/` (section 8).  The paper's PER
   used C++ double internal arithmetic with an INT16 interface.  Flow D (section 5)
   is the RTL full-receiver cross-check: only one retained 10-packet batch was
   simulated during packaging, not the full SNR campaign.
5. The bash command examples in the READMEs (the host is Windows; only the
   PowerShell forms were executed). Linux Vivado host behaviour is untested.
6. Vivado versions other than 2025.2; the packaged `ip/` ships `.xci` sources
   only and regenerates the BMG simulation products in each run (executed in the
   successful run above).
7. The development unit tests for board/GUI/grouped-binding policy that need the
   larger receiver trees; they are intentionally not shipped (see
   `rtl_cosim/openwifi-hw-cf2r2/channel_first/tests/README.md`).
8. `check_integer_maps.py` as a standalone tool on arbitrary dumps — during the
   RTL run it executed the per-map diagnostics (`compared_values 344064`,
   0 mismatches), which is recorded above.

## 7. Re-running the checks

The artificial smoke dataset can be recreated with:

```powershell
python -B -c "import sys; sys.path.insert(0, r'3_simulation'); from paper_experiments.data import generate_dataset, save_dataset; save_dataset(generate_dataset(split='test', seed=20261002, channels_per_profile=2, snrs=(0,5,10,15,20,25,30,35), reference_plane='A'), r'$env:TEMP\synthetic_ce_test.npz')"
```

The RTL run is one command (section 4.1) and takes about 5 minutes on an idle
workstation; allow 8–15 minutes under load. Flows A/B need the CE test dataset
from `1_dataset_generation/`; pass it with `--data`.

## 8. Addendum - baselines, complexity and the C++ PER tree (repository consolidation)

Added after the sections above; all commands were run on the packaging host with the Python of the experiment
environment (CPU only; no Vivado, XSim, MATLAB or board access, no experiment re-run).

| # | Command (from the repository root unless stated) | Result |
|---|---|---|
| 1 | `python -B -m paper_experiments.complexity --out ../work/complexity_header_paper_model.json` (in `3_simulation`; the recorded outputs of rows 1 and 2 are the files of `results/`) | exit 0: 179,544 trainable parameters (172,032 binary latent + 7,512 other), 62,816 B packed unfused inference storage, 11,010,048 logical binary products, 124,160 real stem/head MACs per 64-tone estimate |
| 2 | same module with `--checkpoint 2_training/checkpoints/paper_model/model.pt --out ../work/complexity_checkpoint_paper_model.json` | exit 0: the same five numbers from the PyTorch model (718,176 B of parameter tensors, 725,976 B persistent state) |
| 3 | `python -B -m unittest discover -s 3_simulation/tests -v` | 15 tests OK, 1 skipped (needs the extracted `iq_cohort_8x200`): complexity numbers, baseline tooling on synthetic data, `prepare_cases` on the shipped smoke batch, the 16-batch cohort list against the board case list |
| 4 | `python -B -m unittest discover -s 3_simulation/system_per_cpp/tests -v` | 22 tests OK: whole `prepare_backend` step for both estimators on a copy of `cesim_min` with a fake Vivado directory, the reviewed window guard on both snapshots, frozen-source names of the three campaigns, no workstation literals |
| 5 | `python -B 3_simulation/system_per_cpp/cesim_min/tools/check_tree.py` | exit 0: 0 missing files; 8 IP wrappers and the Viterbi netlist are declared generated |
| 6 | `python -B 3_simulation/system_per_cpp/check_cpp_per.py --require-all` on the three finished research `reports/cumulative200/summary.csv` (read only) | 24 of 24 recorded cells equal |
| 7 | `python -B 3_simulation/baselines/check_macro_nmse.py --macro-csv ...` on the finished macro_summary.csv of the openwifi/LS/RG-BRN comparison (read only) | LS, openwifi L-LTF and RG-BRN V3 equal `expected_macro_nmse.json` |
| 8 | AST parse of all 102 `.py` files and the PowerShell parser on the 3 `.ps1` files of `3_simulation`; `python -B tools/scrub_paths.py --check 3_simulation` | 0 errors; 0 violations in 260 files |

Not executed: Vivado/XSim steps of `system_per_cpp` (`prepare_cesim_min.py`, backend compile and run, campaigns), the baseline
evaluators on the real TGn-B test set, MATLAB asset regeneration, any new training.