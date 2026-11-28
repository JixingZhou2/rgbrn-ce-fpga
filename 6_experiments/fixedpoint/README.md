# Fixed-point (integer datapath) accuracy of RG-BRN: integer model versus floating point on the full TGn-B test set

Paper claim supported: the integer datapath that the RTL implements changes the accuracy of the estimator by +0.0136 dB macro NMSE on the headline test set
(13,824 pairs, TGn-B, SNR 0:5:40 dB), i.e. the hardware numerics are accuracy-equivalent to the floating-point model that produced the headline
number. Recorded 2026-11-25 on the CPU of the packaging workstation (no GPU, no Vivado, no board); every number below is read from `results.csv` / `summary.json`
of this folder.

Where the manuscript uses it: Sec. VI-B (closing sentences: the integer model, which the RTL reproduces bit for bit, reaches -22.55 dB macro NMSE, 0.014 dB from its floating-point evaluation, 95 % interval 0.002-0.026 dB; no row of Table II)
and Sec. V (the floating-point checkpoint deviates from the integer model by -34.6 dB NMSE on average and -27.4 dB at the 99th percentile over the 13,824 test pairs; the worst of the 12 co-simulation frames is -36.4 dB).
The network NMSE values of the tables and figures are floating-point evaluations (Sec. VI-A).

## Result in numbers

NMSE definition identical to the headline: per-sample NMSE against `href` on the 52 active tones, per-SNR linear mean, macro = equal-weight mean of the nine
linear means, in dB (1,536 pairs per SNR) [`results.csv`].

| SNR (dB) | float PyTorch FP32 | C++ double | C++ double + int16 output rounding | integer model | integer - float (dB) |
|---|---|---|---|---|---|
| 0 | -15.2686 | -15.2686 | -15.2676 | -15.2594 | +0.0092 |
| 5 | -19.5366 | -19.5366 | -19.5345 | -19.5197 | +0.0170 |
| 10 | -23.4548 | -23.4548 | -23.4490 | -23.4560 | -0.0013 |
| 15 | -26.7166 | -26.7166 | -26.7053 | -26.6787 | +0.0380 |
| 20 | -29.3419 | -29.3418 | -29.3205 | -29.3197 | +0.0222 |
| 25 | -32.0488 | -32.0487 | -32.0115 | -31.9858 | +0.0630 |
| 30 | -34.9367 | -34.9370 | -34.8528 | -34.8470 | +0.0897 |
| 35 | -38.0418 | -38.0418 | -37.8848 | -37.8906 | +0.1512 |
| 40 | -40.5572 | -40.5571 | -40.2900 | -40.2961 | +0.2611 |
| **macro** | **-22.56586** | **-22.56586** | -22.56130 | **-22.55225** | **+0.0136** |

* **Float path reproduces the headline**: macro -22.565859 dB against the published -22.565856 dB (`summary.json`, `headline_reproduction`: difference -2.7e-6 dB;
  largest per-SNR deviation from `7_paper_results/data/nmse_by_snr.csv` 7.1e-5 dB). C++ double equals the FP64 PyTorch macro to 12 digits.
* **Integer minus float = +0.0136 dB** (paired bootstrap over physical channels, 1,000 resamples, 95 % interval [+0.0018, +0.0259] dB; `summary.json`,
  `diff_integer_minus_float_db*`). Largest per-SNR difference 0.2611 dB (40 dB); at SNR <= 30 dB every difference is <= 0.0897 dB, at 10 dB the integer model is 0.0013 dB better.
* **Attribution**: rounding the float estimate to int16 alone (column 4) accounts for +0.0046 dB macro and for most of the 35-40 dB gap (40 dB: +0.2672 dB);
  the integer model against that rounded double estimate is +0.0091 dB macro and -0.0058 / -0.0061 dB at 35 / 40 dB (`results.csv`, `diff_integer_minus_cpp_double_int16io_db`).
  The 40 dB gap is the output resolution of the integer H interface (LSB = 1 unit of `href`), not accumulated datapath error.
* **Deviation of the integer estimate from the float estimate** (NMSE of `integer - float` relative to the float estimate, 13,824 samples; `summary.json`,
  `deviation_nmse_of_estimates.int_vs_float_fp32`): mean -34.62 dB, median -37.83 dB, 99th percentile -27.44 dB, maximum -23.78 dB (one sample at 0 dB SNR);
  per-SNR mean -29.11 dB (0 dB) ... -48.29 dB (40 dB) (`results.csv`, `dev_int_vs_float_mean_db`).
* **No bit-identity with the rounded double estimate is claimed**: 0 of 13,824 samples are identical; 29.8 % of the 1,437,696 output components are identical; 9.75 % of the
  samples are within 1 LSB on every component; maximum component difference 59 LSB (`summary.json`, `exactness_vs_rounded_double_cpp`). The claim is accuracy equivalence in NMSE.
* Internal scalars (integer model against C++ double): SNR feature max error 0.0312 dB (Q4 quantisation), gate max error 1.5e-5, RMS relative error max 5.0e-7
  (`summary.json`, `integer_model_internal_vs_cpp_double`).

Wording the numbers support: *the integer datapath implemented by the RTL changes the TGn-B macro NMSE by +0.014 dB (-22.566 to -22.552 dB; 13,824 pairs; 95 % interval of
the change [+0.002, +0.026] dB), by at most 0.09 dB at SNR <= 30 dB and 0.26 dB at 40 dB.*

## Boundary of the claim (quote it with the claim)

* The "integer model" is the independent pure-Python integer reference of the RTL verification (`check_integer_model.py::infer`, with `check_integer_maps.py::block`), not RTL output. It
  runs raw int16 L-LTF samples through the fixed SNR / noise / gate, RMS normalisation (reciprocal, Q-formats), stem, seven blocks, BN / head and the H reconstruction with int16
  saturation, driven by the six V3 MEM files. **The RTL is bit-exact against this model on 12 and 60 frames** (per the RTL verification records; the 12-frame co-simulation
  records are part of this repository: `3_simulation/rtl_cosim/` and the eight design-space runs `../dse/results/rtl_latency/<tag>/summary.json` (0 mismatches over 393,216 map values, 1,536 H components and 36 scalars,
  worst frame NMSE against FP64 -36.36 dB); **neither run was repeated for this experiment**; no xsim run and no board run belong to it).
* The C++ core has no fixed-point mode; its PER model is double precision. The C++ numbers here are the floating references (double / float, int16 interface only).
* Input = the exact integer receiver observations `y = H * LTS_sign` (dataset `h1`, `h2` are integer valued, max |y| 1666, no int16 saturation), scale 1; output = the integer H on the
  52 active tones in the units of `href`.
* Conditional on the modelled detection and the noiseless dual-L-LTF reference of the headline evaluation; unchanged here. No statement about data outside the TGn-B test split.
* `rms_q` and the other internal-scalar diagnostics compare against C++ double only.

## What is tracked here

| Path | Content |
|---|---|
| `results.csv`, `summary.json`, `per_sample.npz` (4.27 MB) | the recorded result of the paper run: per-SNR + macro table; all derived numbers; per-sample NMSE ratios of every method, deviations, integer gate / SNR / RMS words and the integer H of all 13,824 pairs (the basis of the reproduction check) |
| `check_subset_record.json` | record of the reproduction check below |
| `logs/` | `float_cpp_meta.json` (timings, compiler, C++ command lines), `analyze_log.txt`, `float_cpp_log.txt`, `integer_part0_log.txt`, `throughput64_log.txt` of the paper run (stored as `.txt` because `.log` files are not tracked) |
| `common.py` | locations (repository root through `tools/repo_root.py`, environment variables below) and shared helpers |
| `run_integer.py`, `launch_integer_workers.ps1` | the integer model on a row set / the 5-worker launcher of the full run |
| `run_float_cpp.py` | PyTorch fp32 / fp64 and C++ double / float references on all pairs |
| `analyze.py` | aggregation into `results.csv`, `summary.json`, `per_sample.npz` (writes only to `--out`, refuses this folder and existing results) |
| `check_subset.py` | the reproduction check (stratified subset, bit-for-bit comparison with `per_sample.npz`) |

`<WS>` / `<AMD_TOOLS>` inside `summary.json` and `logs/float_cpp_meta.json` are the scrub placeholders for the research-workspace paths and the compiler location (provenance only; no script reads them).

The large raw outputs of the paper run (`integer_part*.npz` 14.7 MB, `float_cpp/predictions*.npz` 56 MB, the C++ build trees with their input / output blobs) are not shipped: they are
regenerated by the full run below.

## Inputs

| Input | Where | Note |
|---|---|---|
| TGn-B test dataset (13,824 pairs) | release asset **`data_tgnb_v3`** (`data_tgnb_v3.zip`, SHA-256 `1284226b6e4948fed45713f524fd8eed45c14fab5e9afe0498894c8f8b76783c`), member `test/dataset.npz`; `python -B tools/fetch_assets.py --extract --only data_tgnb_v3` unpacks it to `work/data/`; override with `--data` or `$env:RGBRN_FIXEDPOINT_DATA` | the dataset of `release/assets.json` is the scrubbed copy (member SHA-256 `e4d6aad4ec78b3dff8c7783bc07c520aaa0947b0a65e35af7ce432e51673fc05`; the research file it was copied from has `ff2680797d7157ee9603b30d48908e32428888e4a0a92c7ef4feae800e173e5d`, `release/assets.json` `source_sha256`); the arrays are the same (sample ids equal to `per_sample.npz`, all 13,824; results reproduce exactly) |
| V3 MEM parameters | `hardware/openwifi-hw-cf2r2/channel_first/model/params_v3/` (tracked; override `--params` / `$env:RGBRN_FIXEDPOINT_PARAMS`) | the weights compiled into the paper bitstream; they parse to the same word arrays (0 differing words of 2688 / 896 / 896 / 960 / 2008 / 128) as the fresh export from the checkpoint that the paper run used. The other tracked sets (`3_simulation/rtl_cosim/.../model/params`, `hardware/.../params_v6`, `params_mixed_af`) differ from the V3 words in almost every word and must not be used for this experiment |
| Integer model | `3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first/scripts/check_integer_model.py`, `check_integer_maps.py` (SHA-256 `e5c61c46...a2fef4`, `6b28a5f0...a5f49`, identical to the files of the paper run) | |
| Checkpoint (float paths) | `2_training/checkpoints/paper_model/model.pt` (SHA-256 `3d531722...2a83d`, the exact-tensor copy of the paper checkpoint `b329c62f...876ca`) | the paper run loaded the original `best.pt`; the float estimate of the portable copy reproduces the recorded one with 0.0 dB deviation on the check subset |
| C++ reference | `3_simulation/cpp/ce_core_model.cpp`, `paper_experiments/cpp/runner.cpp`, header `3_simulation/cpp/receiver_checkpoint_weights.h` | the repository copy of `ce_core_model.cpp` differs from the research file in one line only (the default value of the `CE_WEIGHTS_H` macro, which the build overrides with `-DCE_WEIGHTS_H`); the header differs in the checkpoint hash comment |
| Published per-SNR table | `7_paper_results/data/nmse_by_snr.csv` (method `tgnb_adapted`) | only for the headline cross-check in `analyze.py` |

Requirements: Python 3.12 with NumPy and PyTorch (CPU is enough; recorded with NumPy 2.5.2, PyTorch 2.14.0+cu130); the repository-level `requirements.txt` covers them. The C++ references need a
C++11 `g++` (`--compiler`, `$env:CXX`, `g++` on `PATH`, or the Vivado-bundled MinGW of `$env:VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO` / `VIVADO_HOME` or of the `vivado` on `PATH`; the paper run used g++ 8.3.0, `-static -O2 -std=c++11 -fno-fast-math`); the integer model,
the float PyTorch paths and the reproduction check need no compiler.

## Reproduction check (about 80 s, CPU, 1 thread)

```powershell
python -B tools\fetch_assets.py --extract --only data_tgnb_v3             # once; or point $env:RGBRN_FIXEDPOINT_DATA at the extracted test\dataset.npz
python -B 6_experiments\fixedpoint\check_subset.py --dry                  # selection and input check only (seconds)
python -B 6_experiments\fixedpoint\check_subset.py --float                # writes work\fixedpoint\check_subset\check_subset.json
```

The script picks 32 evenly spaced pairs of each of the nine SNR points (288 pairs; row indices are printed by `--dry`), runs the integer model on them from the raw int16 observations and the V3 MEM files, and
compares with the recorded per-sample outputs of the same sample ids. `--float` adds the PyTorch fp32 estimate of the repository checkpoint on the same pairs. Exit status 0 only if every integer output is bit-identical.

Result recorded in the packaging session (`check_subset_record.json`; command `python -B 6_experiments/fixedpoint/check_subset.py --float` from the repository root, dataset from the extracted `data_tgnb_v3` asset,
Python 3.12.14, NumPy 2.5.2, PyTorch 2.14.0, one core):

| Item | Result |
|---|---|
| Duration | 78.6 s wall (integer model 68.1 s = 0.236 s per pair; float fp32 on the subset 1.8 s) |
| Sample ids of the 288 selected rows equal the recorded ids | yes |
| Integer H against `per_sample.npz` (`integer_h`), 288 pairs x 64 bins x (re, im) | **max deviation 0 LSB; 288 of 288 pairs bit-identical** |
| Integer scalars `noise`, `snr_q4`, `g_q15`, `rms_q` | 0 mismatches in each |
| Per-sample NMSE of the integer estimate against the recorded one | max deviation 0.0 dB |
| Float fp32 (repository checkpoint) against the recorded fp32 NMSE | max deviation 0.0 dB |
| Verdict | **PASS** |

The subset macro NMSE is -22.2932 dB for the integer model and -22.2818 dB for float (integer minus float -0.0114 dB on these 288 pairs); the subset is a reproduction check, not an estimate of the
full-set difference (+0.0136 dB above).

Additional packaging check (not repeatable from the repository, because it reads the raw outputs of the research run, which are not shipped): `analyze.py` was run on those raw outputs
(`--run-dir` pointing at the research run, 6.8 s). It reproduced `results.csv` text-identically, `summary.json` with 0 numeric deviation, and `per_sample.npz` array-identically; only the four
provenance fields (`checkpoint`, `checkpoint_sha256`, `dataset`, `dataset_sha256`) differ, because the repository run names the portable checkpoint and the scrubbed dataset.

## Full run (about 12 minutes on 5 workers; CPU, <= 6 processes, < 3 GB in total)

```powershell
python -B tools\fetch_assets.py --extract --only data_tgnb_v3
.\6_experiments\fixedpoint\launch_integer_workers.ps1 -Out work\fixedpoint        # 5 workers x 2,765 pairs (last 2,764): 745-750 s each, 747 s wall in the paper run
python -B 6_experiments\fixedpoint\run_float_cpp.py --out work\fixedpoint         # one process (torch 1 thread), runs beside the workers: fp32 107 s, fp64 218 s, C++ double / float 29 s each; needs g++
python -B 6_experiments\fixedpoint\analyze.py --run-dir work\fixedpoint --out work\fixedpoint\analysis   # seconds; only after all workers have ended
```

The launcher returns as soon as the workers run, and `analyze.py` needs all five `integer_part*.npz`. With `-Wait` the launcher returns when every
worker has ended (exit 1 if one failed); `repro.py exp-fixedpoint --run` passes it, so its float and C++ step starts after the workers.

`--skip-cpp` limits `run_float_cpp.py` to the PyTorch paths (then `analyze.py` has no C++ columns and fails: it needs `float_cpp\predictions.npz` with the C++ arrays). Outputs: `integer_part0..4.npz` and logs
in `work\fixedpoint`, `float_cpp\` (predictions, C++ build trees, `float_cpp_meta.json`), and in `analysis\` the files `results.csv`, `summary.json`, `per_sample.npz`, which must equal the tracked ones (numbers; provenance
fields as described above). Single process the integer model needs about 55 minutes (`logs/throughput64_log.txt`: 64 pairs in 15.36 s). Nothing writes into this tracked folder.

Environment variables: `RGBRN_ROOT` (repository root), `RGBRN_FIXEDPOINT_DATA`, `RGBRN_FIXEDPOINT_PARAMS`, `RGBRN_FIXEDPOINT_CKPT`, `RGBRN_PYTHON` / `CF_PYTHON` / `HWAXI_PYTHON` (interpreter of the launcher, else `python` on `PATH`), `CXX`, `VIVADO` / `CF_VIVADO` / `HWAXI_VIVADO` / `VIVADO_HOME` (C++ compiler).

## Not verified

* RTL bit-exactness (12 and 60 frames) is taken from the RTL verification records and is not re-run here; the 60-frame record is not part of this repository. No xsim and no board run belongs to this experiment.
* The full 13,824-pair integer run and the C++ builds were not repeated from the repository; the reproduction is the 288-pair subset (bit-identical) plus the analysis re-run on the research raw outputs described above. `run_float_cpp.py` was
  executed from the repository only as a PyTorch smoke test (`--skip-cpp --limit 128`); the C++ part was not run from the repository (no `g++` on `PATH` of the packaging workstation; the Vivado-bundled MinGW was not used) and `launch_integer_workers.ps1` was not launched
  on the real model: it was run with stand-in workers only (with and without `-Wait`; it starts the same `run_integer.py` that the check exercises).
* The C++ numbers of `results.csv` were produced by g++ 8.3.0 (`logs/float_cpp_meta.json`); other compilers are not claimed to give identical last digits.
* The C++ PER model of the paper is double precision; the effect of the integer datapath on packet error rate is not measured by this experiment.
