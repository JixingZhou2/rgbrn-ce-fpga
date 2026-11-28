# 3 — Simulation: PyTorch, C++ reference and channel-first RTL equivalence

This directory contains the *channel-estimation (CE)* simulation part of the
repository. It offers seven independently runnable flows (A-D: CE numerics and RTL; E-G: baselines, model
complexity and the paper's C++ full-PHY packet error rate):

| Flow | Entry point | What it establishes |
|---|---|---|
| **A** PyTorch evaluation | `run_eval.py` | NMSE of a trained `.pt` checkpoint on a TGn-B CE test dataset (the paper's CE metric) |
| **B** C++ numerical reference | `run_cpp_check.py` | C++ double/float inference agrees with PyTorch on identical INT16-quantized inputs; INT16 I/O round/clip is exact |
| **C** Model → RTL parameter export and RTL co-simulation | `rtl_cosim/run_rtl_sim.py` | The six quantized parameter memories exported from a `.pt` are simulated by the real channel-first `cf2r2` RTL, and the RTL output is bit-exact against an independent Python integer model and within the fixed-point gates against FP64 PyTorch |
| **D** Full-receiver RTL PER | `full_receiver_per/run_rtl_per.py` | The complete 100 MHz openofdm receiver + 200 MHz CF2 accelerator is simulated end to end on retained TGn-B packet batches, and PER/BER are measured from the RTL record stream (RTL cross-check of the paper's C++ PER; needs a Viterbi IP licence) |
| **E** NMSE baselines | `baselines/check_macro_nmse.py`, `baselines/evaluate_*.py` | The macro NMSE of LS (-11.91 dB), openwifi L-LTF smoothing (-16.34 dB), and RG-BRN V3 (-22.57 dB) on the TGn-B test split, with the as-run evaluators behind them; further realizable estimators: `6_experiments/baselines_tgnb/` |
| **F** Model complexity | `python -B -m paper_experiments.complexity` | 179,544 parameters (172,032 binary), 62,816 B packed inference storage, 11,010,048 binary products and 124,160 real MACs per 64-tone estimate - counted from the shipped C++ header and from the checkpoint |
| **G** C++ full-PHY PER | `system_per_cpp/` | The paper's system PER of LS, the native openwifi estimator and RG-BRN V3 on identical TGn-B transmissions (MCS3 and MCS7, 200 packets per point), run through the full receiver RTL with the C++ estimator model linked by DPI-C |

`VALIDATION.md` records the commands that were actually executed while packaging
this directory, their exit codes, key outputs and the items that were **not**
verified.

## 1. Prerequisites

* Python 3.11+ with `numpy`, `torch` and (optionally) `matplotlib`; packaging
  used Python 3.12.14 with PyTorch 2.14.0 and NumPy 2.5.2 (CPU is sufficient).
  See the repository-level `requirements.txt`.
* A CE test dataset produced by `1_dataset_generation/` (an `.npz` archive with
  metadata `split: test`). Flows A and B accept the same dataset format; a small
  subset is enough for a smoke check.
* The paper (V3) checkpoint `2_training/checkpoints/paper_model/model.pt` with
  its adjacent `data_identity.npz` provenance file (shipped in `2_training/`).
  The evaluator refuses a test split that overlaps the checkpoint's recorded
  training/validation identities.
* Flow B needs a C++11 `g++`. On the packaging host no system compiler was on
  `PATH`; the Vivado-bundled MinGW GCC 6.2.0 was used (see below).
* Flow C needs AMD Vivado/XSim **2025.2** (including the bundled `xsc` C++ DPI
  compiler) and a Windows host for the generated batch launchers. Set
  `VIVADO`, `CF_VIVADO` or `HWAXI_VIVADO` to the Vivado install directory (for
  example `$env:CF_VIVADO` or `export CF_VIVADO`), put `vivado` on `PATH`, or
  pass `--vivado`.
* Flow D needs the same Vivado/XSim 2025.2, a Windows host, about 1-2 GB of disk
  per run and an **AMD Viterbi IPC licence** for the openofdm receiver (the
  flow regenerates the Viterbi functional simulation model locally; no AMD
  model is shipped).  One retained 10-packet smoke batch is included; the 16
  batches of the paper's RTL cohort are listed in `full_receiver_per/cases/cases_cohort16.json` and live in the
  release asset `iq_cohort_8x200` (extract to `5_board/per_campaign/iq_cohort`).
* Flow G needs the same Vivado/XSim 2025.2 and Viterbi licence, the trimmed simulator tree
  `system_per_cpp/cesim_min` (shipped; its Vivado-generated IP wrappers are created by
  `cesim_min/tools/prepare_cesim_min.py`).  Single stimulus batches need only the asset `iq_cohort_8x200`; the frozen inputs of
  the full campaigns are not released (`system_per_cpp/README.md`, "Inputs").

No MATLAB and no full-PHY receiver tree are needed for flows A–D.

## 2. Flow A — PyTorch CE evaluation

```powershell
python 3_simulation\run_eval.py `
  --data work\data\test\dataset.npz `
  --checkpoint 2_training\checkpoints\paper_model\model.pt `
  --out work\ce_evaluation
```

```bash
python 3_simulation/run_eval.py \
  --data work/data/test/dataset.npz \
  --checkpoint 2_training/checkpoints/paper_model/model.pt \
  --out work/ce_evaluation
```

The wrapper calls `paper_experiments.evaluate`: it evaluates paired LS and the
RG-BRN checkpoint, computes per-sample linear NMSE on the 52 active tones, then
writes per-SNR tables with bootstrap intervals. `--no-plots` skips the figure;
`--save-predictions` stores the prediction arrays.

Expected outputs inside the new `--out` directory:
`summary.csv`, `macro_summary.csv`, `per_sample_errors.csv`, `nmse.png` and
`nmse.pdf` (unless `--no-plots`), `predictions.npz` (only with
`--save-predictions`) and `manifest.json`, which binds every output to the
dataset and checkpoint (`training_seed_summary.csv` appears only when several
training seeds are compared).

Runtime: about 1-3 minutes on CPU for the full 13,824-pair test split (one
model, batch 128; matplotlib adds a few seconds). Section 6 records a run on the
full test split (73 s on a CPU with 2 threads).

The evaluator checks the dataset's declared reference plane / target / SNR
definition against the checkpoint's `run_config.training_domain` and aborts on a
mismatch; `--allow-domain-shift` is an explicit opt-in for a differently
declared dataset. Do not use that flag to present cross-domain numbers as the
paper metric.

## 3. Flow B — C++ double/float reference and INT16 interface

```powershell
$env:CXX = '<Vivado>\tps\mingw\6.2.0\win64.o\nt\bin\g++.exe'
python 3_simulation\run_cpp_check.py `
  --data work\data\test\dataset.npz `
  --checkpoint 2_training\checkpoints\paper_model\model.pt `
  --out work\cpp_check
```

```bash
export CXX=/path/to/g++   # or pass --compiler
python 3_simulation/run_cpp_check.py \
  --data work/data/test/dataset.npz \
  --checkpoint 2_training/checkpoints/paper_model/model.pt \
  --out work/cpp_check
```

The wrapper compiles `cpp/ce_core_model.cpp` + `paper_experiments/cpp/runner.cpp`
with the floating header `cpp/receiver_checkpoint_weights.h` (or a header
exported from `--checkpoint` when `--weights` is omitted) once per precision and
runs both binaries on the identical, explicitly quantized inputs. It reports:

* `cpp_double_vs_torch_double` — pointwise agreement (default gate: normalized
  component error `< 1e-9`),
* `cpp_float_vs_torch_float` and `cpp_float_vs_torch_double` — per-SNR aggregate
  NMSE deltas (default gate `< 0.005 dB`),
* `int16_io_round_clip_*` — the INT16 round-to-even/clip interface is exact,
* all predictions finite.

Expected outputs: a `reference_check_*/` sub-directory containing `report.json`
(`"passed": true` when every gate holds), `nmse_by_snr.csv`,
`per_sample_errors.csv`, `all_predictions.npz`, the two compiled-reference
directories with `build_manifest.json`/`run_manifest.json`, and the generated
`checkpoint_weights.h`. Runtime: two short compiles, then about 11 s of C++ inference per precision plus the PyTorch
reference on the full 13,824-sample test split (381 s in total on a 12-core desktop CPU with the Vivado MinGW 10.0.0
compiler: `passed: true`, C++ double vs PyTorch FP64 largest normalised component error 1.5e-13, `outlier_count` 0); a small
subset (`--data` of a few hundred samples) takes seconds. The `nmse_by_snr.csv` of this check is measured **at the INT16
interface** (scale 256, which saturates many inputs and outputs of this dataset) and is therefore not the paper NMSE: the
paper NMSE of the checkpoint is produced by `run_eval.py` / `baselines/check_macro_nmse.py` (-22.566 dB).

`--weights` can bind an already exported header (for example
`cpp/receiver_checkpoint_weights.h`); the wrapper then still verifies that the
header's manifest matches the checkpoint. The INT16 interface is only an I/O
quantization: both C++ references keep floating-point internal arithmetic. This
flow is the paper's floating reference, **not** the fixed-point RTL.

## 4. Flow C — `.pt` → RTL parameters → channel-first RTL co-simulation

```powershell
$env:CF_VIVADO = '<Vivado>'
python 3_simulation\rtl_cosim\run_rtl_sim.py `
  --checkpoint 2_training\checkpoints\paper_model\model.pt --frames 12
```

Outputs land in a fresh `3_simulation/rtl_cosim/verification/run_<timestamp>/`
directory (the only writable validation root that the channel-first entry point
accepts). A successful run prints `CF-RUN-PASS-SIMULATION` and the outer
`summary.json` contains `"status": "PASS_SIMULATION"`.

The co-simulation exports the six MEM parameter files from the checkpoint,
regenerates the Block Memory Generator simulation models from the bundled `.xci`
sources, compiles the C++ DPI model with `xsc`, elaborates the real RTL with
XSim and checks the RTL layer maps, final H, noise/SNR/gate scalars, the
complete independent Python integer network and the FP64 PyTorch accuracy gates.
Runtime: about 5 minutes on an idle workstation (measured 278.6 s for the
12-frame reference run during packaging); allow 8-15 minutes under heavy
parallel Vivado load. Disk use is a few hundred MB inside the ignored run
directory.
Details, artifacts and limitations: `rtl_cosim/README.md`.

### Standalone parameter export (used by the FPGA part)

`tools/export_rtl_parameters.py` converts an already exported floating header
into the six fixed-point MEM files plus the same-MEM C++ fixed-point header
without running a simulation:

```powershell
python 3_simulation\tools\export_rtl_parameters.py `
  --header 3_simulation\cpp\receiver_checkpoint_weights.h --out work\rtl_params
```

This validates the fixed RTL geometry, mixed dilations, tone/sign map, parameter
widths and saturation, and writes `export_manifest.json` with per-MEM word
hashes. `rtl_cosim/run_rtl_sim.py` performs the checkpoint → header → MEM export
internally with the same helpers, so the two paths cannot silently diverge.

## 5. Flow D - full-receiver RTL PER (optional, licence-gated)

Flow D in `full_receiver_per/` measures system PER in the actual receiver
datapath: the shipped openofdm receiver RTL plus the 200 MHz channel-first CF2
accelerator and CF adapter, driven by retained TGn-B packet batches, with a
checkpoint exported to the six fixed-point MEM images.  PER/BER are computed
from the RTL record stream by the retained paper metric code.  It is the RTL
cross-check of the paper's C++ behavioural PER; the development-workspace
campaign reported 8 SNR points, 160 packets and 94.4 % packet-paired agreement
with C++.

```powershell
$env:CF_VIVADO = '<Vivado>'
python 3_simulation\full_receiver_per\run_rtl_per.py --out work\full_receiver_per\smoke --workers 1
```

One retained 10-packet smoke batch is shipped.  The 16 batches of the paper's RTL cohort (2 batches at each of the 8
SNR points: MCS3 at 9/10/11/13 dB, MCS7 at 18/20/22/25 dB) are listed in `full_receiver_per/cases/cases_cohort16.json`; the
stimuli are the release asset `iq_cohort_8x200` (extract it to `5_board/per_campaign/iq_cohort`), and

```powershell
python 3_simulation\full_receiver_per\run_rtl_per.py --cases 3_simulation\full_receiver_per\cases\cases_cohort16.json --out work\full_receiver_per\cohort --workers 6
```

runs them.  Any cases JSON pointing at retained `stimulus.txt` + `packet_manifest.json` batches is accepted.  Needs Vivado
2025.2, Windows and an AMD Viterbi IP licence (the flow regenerates the Viterbi functional simulation model locally).
Behavioural XSim simulation only: not a board measurement, no RF chain.  The ZCU102 bitstream of the paper board tests is
built with the V3 weights (`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3`); this flow exports the V3 checkpoint
into six MEM images of the same format (their byte-equality with `params_v3` was not checked here).
See `full_receiver_per/README.md` and `full_receiver_per/VALIDATION.md`.

## 6. Flow E/F - NMSE baselines and model complexity

```powershell
python -B 3_simulation\baselines\check_macro_nmse.py --data work\data\test\dataset.npz     # LS and openwifi L-LTF from the test set
python -B 3_simulation\run_eval.py --data work\data\test\dataset.npz --method-name tgnb_adapted --out work\ce_evaluation
python -B 3_simulation\baselines\check_macro_nmse.py --macro-csv work\ce_evaluation\macro_summary.csv
python -B -m unittest discover -s 3_simulation\tests -v                                     # 15 tests: complexity counts, baseline tooling, flow-D case lists
```

```powershell
Set-Location 3_simulation                                                                  # complexity.py is a module of paper_experiments
python -B -m paper_experiments.complexity --out ..\work\complexity.json                    # counted from the shipped C++ header
python -B -m paper_experiments.complexity --checkpoint ..\2_training\checkpoints\paper_model\model.pt --out ..\work\complexity_ckpt.json
```

Expected (`baselines/expected_macro_nmse.json`, read from the finished evaluations): macro NMSE LS -11.906 dB, openwifi L-LTF
-16.336 dB, RG-BRN V3 -22.566 dB (paper: -11.91 / -16.34 / -22.57).  Complexity
(`complexity.py`, executed during packaging on the shipped header and checkpoint, both routes agree; results in
`results/complexity_header_paper_model.json` and `results/complexity_checkpoint_paper_model.json`): 179,544 trainable
parameters of which 172,032 binary, 62,816 B (61.34 KiB) packed unfused inference storage, 11,010,048 binary products
(172,032 x 64 tones) and 124,160 real stem/head MACs per 64-tone estimate; operation counts cover convolution dot products
only.  The LS/openwifi/RG-BRN evaluators of the paper run and their data needs are described in `baselines/README.md`.
The baseline acceptance was executed on the real test split (asset `data_tgnb_v3`, `test/dataset.npz`, 13,824 pairs) in the integration pass: `check_macro_nmse.py --data` gives LS
-11.906135 dB and openwifi L-LTF -16.336392 dB (difference 0), and `run_eval.py` with the shipped `paper_model/model.pt` gives -22.565859 dB (recorded -22.565856 dB; 73 s on a CPU with 2 threads).
The evaluators of the openwifi comparison (`baselines/evaluate_*.py`) were not re-run.

## 7. Flow G - C++ full-PHY PER campaigns

`system_per_cpp/` contains the campaign drivers, the XSim backend, the window guard, the verifiers, the report builders and
the control scripts that produced the paper's C++ PER (MCS3 at 9/10/11/13 dB, MCS7 at 18/20/22/25 dB, 200 packets per
point, three receivers), and `cesim_min/`, the 66-file / 1.1 MB part of the 327 MiB research simulator tree that the
backend actually opens.  What is trimmed, what Vivado must regenerate and the exact commands are in
`system_per_cpp/README.md` and `system_per_cpp/cesim_min/README.md`.  Checks that need no Vivado:

```powershell
python -B -m unittest discover -s 3_simulation\system_per_cpp\tests -v                # 22 tests, incl. the full `prepare` step on a copy of cesim_min
python -B 3_simulation\system_per_cpp\cesim_min\tools\check_tree.py                    # every file the backend opens is shipped or declared generated
python -B 3_simulation\system_per_cpp\check_cpp_per.py --require-all <3 x cumulative200\summary.csv>   # a finished campaign vs the 24 recorded cells
```

Expected packet errors out of 200 (LS / original openwifi CE / RG-BRN V3): MCS3 9 dB 194 / 177 / 140; 10 dB 140 / 107 / 78;
11 dB 71 / 37 / 31; 13 dB 22 / 4 / 10; MCS7 18 dB 200 / 200 / 195; 20 dB 154 / 116 / 98; 22 dB 68 / 48 / 40; 25 dB 20 / 18 / 17
(`system_per_cpp/expected_cpp_per.csv`).  No XSim, Vivado or MATLAB step of this flow was executed during packaging.

## 8. Scope / not included

* The paper's PER simulations used **C++ double internal arithmetic with an
  INT16 receiver interface**. Flow B is exactly that floating reference. It is
  not a fixed-point network; flow D is the measurement that checks how the
  fixed-point RTL's system PER compares with that C++ curve on identical
  transmissions. Flow C's 12-frame equivalence remains a CE-level, not a
  system-level, check.
* This directory is simulation only: it produces no FPGA board measurement, no
  measured power, no implemented bitstream and no timing signoff.  The bitstream
  builds belong to `4_fpga/` and the hardware tree, the board tests to `5_board/`
  and the measured power (PL rails 2.706-3.043 W on the ZCU102) to `6_experiments/power`.
* Flow C's 12 frame inputs are retained, previously validated CE L-LTF records
  (see `rtl_cosim/openwifi-hw-cf2r2/results/bnn_r/`). They exercise pipeline
  fill/drain, inter-frame overlap, output backpressure and reset cancellation;
  they are not new independent channel/noise samples and cannot be used as a
  BER/PER statistic.
* `rtl_cosim/scripts/verify_rtl.py` imports two helper modules that are not part of this repository
  (`rtl_model_checks`, `rtl_long_sim`) on its optional paths only (`--cases`, model export); the documented
  flow C (`rtl_cosim/run_rtl_sim.py`) does not use these options.

## 9. Directory map

```
3_simulation/
  paper_experiments/   evaluate, cpp_check, cpp_reference, export_cpp, metrics,
                       data, models, receiver_data, baselines, diagnostics,
                       threshold_diagnostics, system_stimuli, complexity
                       + cpp/runner.cpp
  baselines/           flow E: the as-run evaluators behind the LS / openwifi L-LTF /
                       RG-BRN macro NMSE, expected_macro_nmse.json,
                       check_macro_nmse.py, gate_diag_tgnb_v3.py, README.md
  system_per_cpp/      flow G: C++ full-PHY PER campaigns (scripts/, paper_experiments/
                       snapshot, cesim_min/ trimmed simulator tree, tests/,
                       expected_cpp_per.csv, check_cpp_per.py, README.md)
  results/             complexity_header_paper_model.json, complexity_checkpoint_paper_model.json
  tests/               test_complexity.py, test_baselines.py, test_full_receiver_cases.py (CPU, seconds)
  cpp/                 ce_core.h, ce_core_model.cpp, receiver_checkpoint_weights.h
                       (+ export_cpp manifest)
  tools/               export_rtl_parameters.py + rtl_export/ (parameter MEM export)
  rtl_cosim/           self-contained channel-first cf2r2 RTL co-simulation package
    openwifi-hw-cf2r2/
      channel_first/   rtl/, sim/, tests/, scripts/ (pruned to run.py's needs),
                       ip/ (BMG .xci only), model/ (reference v6 export snapshot)
      ce_dpi/          C++ DPI model sources (headers come from the per-run export)
      results/bnn_r/   retained CE input fixtures used by the verification TB
    scripts/           verify.py-side helpers (Runner, checkpoint exporter)
    run_rtl_sim.py     the co-simulation launcher
    README.md          flow C details, artifacts and adaptations
  full_receiver_per/   flow D: full-receiver RTL PER (code, docs, one smoke batch)
    run_rtl_per.py       campaign entry point (private XSim project from the
                         shipped RTL/IP, PER/BER from the record stream)
    compare_to_cpp.py    optional packet-paired RTL-vs-C++ comparison
    plot_per.py          optional PER figure
    system_error_metrics.py, rtl_per_metrics.py  retained paper metric code
    smoke/               one retained 10-packet TGn-B batch + C++ reference rows
    cases/               cases_cohort16.json: the 16 batches of the paper's RTL cohort
    README.md            flow D details and data policy
    VALIDATION.md        executed packaging run for flow D
  run_eval.py          flow A wrapper
  run_cpp_check.py     flow B wrapper
  README.md            this file
  VALIDATION.md        executed commands, exit codes and open items
```
