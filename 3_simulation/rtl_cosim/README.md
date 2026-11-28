# Channel-first (`cf2r2`) RTL co-simulation package

Self-contained numerical verification of the channel-first RG-BRN CE engine:
a trained `.pt` is exported to the six fixed-point parameter memories, the real
RTL is simulated with Vivado XSim 2025.2, and every result is checked against an
independent Python integer model and against FP64 PyTorch inference on the same
retained CE inputs.

## Layout

```
rtl_cosim/
  openwifi-hw-cf2r2/
    channel_first/
      rtl/         14 active grouped-core RTL files (+ the unused paired-
                   baseline cf_block.sv kept next to them)
      sim/         tb_cf_pipeline.sv and the other channel-first testbenches
      tests/       grouped-binding/entry checks (not run by this wrapper)
      scripts/     run.py, verify.py, verify_stream.py, check_integer_model.py,
                   check_integer_maps.py, cf2_shared_config.py
      ip/          18 Block Memory Generator cores, `.xci` sources only
      model/       reference export snapshot (v6 parameter set): six MEM files,
                   bnn_params.json, fixed/float C++ headers, normalized
                   checkpoint and export manifest (see "Reference model" below)
    ce_dpi/        ce_core.h, ce_core_dpi.cpp, ce_core_model.cpp
    results/bnn_r/ retained CE L-LTF fixtures used as simulation inputs
  scripts/         verify_rtl.py (tool runner) and rtl_checkpoint_export.py
                   (validated checkpoint -> header -> MEM exporter)
  data/            lts_vectors_meta.txt (L-LTF sign map used by the PyTorch gate)
  run_rtl_sim.py   the launcher documented below
  verification/    created on first run; ignored by git
```

The package depends on `../../paper_experiments` (the PyTorch model/exporter),
`../../tools/rtl_export` (quantized MEM helpers) and the checkpoint shipped in
`2_training/`. It does not need the development workspace, the full receiver
tree or MATLAB.

## Prerequisites

* Windows host (the generated Vivado/xsc/xsim batch launchers use `cmd.exe`).
* A checkout path without `)` (for example not a download folder ending in `(1)`):
  the Vivado 2025.2 launchers fail below such a folder, and `run.py` refuses it.
  Spaces in the path are fine.
* AMD Vivado/XSim **2025.2** including its bundled MinGW GCC for `xsc`.
  Point `VIVADO` (or `CF_VIVADO` / `HWAXI_VIVADO`) at the install directory,
  put `vivado` on `PATH`, or pass `--vivado` (install directory, `vivado.bat` or
  its `bin` folder):

  ```powershell
  $env:CF_VIVADO = '<Vivado>'
  ```

  ```bash
  export CF_VIVADO=/path/to/Vivado/2025.2
  ```
* Python 3.11+ with `torch` and `numpy` (packaging used Python 3.12.14,
  PyTorch 2.14.0, NumPy 2.5.2).
* A checkpoint compatible with the fixed architecture: 64 channels, 7 residual
  blocks, mixed dilations, circular padding, PC reliability gate, BatchNorm
  epsilon 1e-5. The exporter rejects anything else, and rejects parameters that
  would overflow the fixed-point formats.

## Run

From the repository root:

```powershell
python 3_simulation\rtl_cosim\run_rtl_sim.py `
  --checkpoint 2_training\checkpoints\paper_model\model.pt --frames 12
```

```bash
python 3_simulation/rtl_cosim/run_rtl_sim.py \
  --checkpoint 2_training/checkpoints/paper_model/model.pt --frames 12
```

`3_simulation/run_rtl_sim.py` is an equivalent convenience launcher.

`--frames` must be between 12 and 4096 (12 is the minimum that exercises
pipeline fill/drain, inter-frame overlap and output backpressure). The default
output directory is a new `rtl_cosim/verification/run_<YYYYmmdd_HHMMSS>/`; the
outer `run.py` entry point only accepts new directories below
`rtl_cosim/verification` (`--out` is validated against that root). The wrapper
also accepts `--traffic isolated`, `--banks` (one count or fifteen alternating
full/binary-map counts), `--engine-pe 64,64|32,32|...` and `--vivado`.

A single run performs, in order:

1. checkpoint validation and export of `normalized_checkpoint.pt`, the floating
   C++ header and the six MEM files (plus `ce_params_fx.h`),
2. copy of the RTL, testbenches, `.xci` IP sources and DPI sources into the
   private run directory,
3. `xsc` compile/link of the C++ DPI model,
4. a Vivado batch project that reads the `.xci` cores, **regenerates only their
   simulation output products** (`generate_target simulation`) inside the
   private copy and writes the XSim scripts,
5. `xvlog`/`xelab`/`xsim` on the real RTL testbench.

No generated Vivado binary is needed in the repository: the BMG simulation
models are reproduced from `.xci` in the run directory.

## Expected result

Success is:

```
CF-RUN-PASS-SIMULATION <...>/verification/run_.../summary.json
```

with the outer `summary.json` containing `"status": "PASS_SIMULATION"` and the
inner `simulation/summary.json` containing `"status": "PASS"`. The following
gates must also hold (the outer entry point re-verifies them and their hashes):

| Gate | Expected |
|---|---|
| RTL vs C++ DPI fixed-point model | bit-exact (`cpp_bit_exact: true`) |
| Independent Python integer body (8 maps) | `python_integer_comparison.json`: `PASS`, `compared_values = frames*7*4096`, `mismatches = 0` |
| Complete Python integer network from raw inputs | `python_full_integer_comparison.json`: `PASS`, `map_values = frames*8*4096`, `h_components = frames*128`, `scalar_values = frames*3`, `mismatches = 0` |
| PyTorch FP64 accuracy | `python_comparison.json`: `passed: true`, per-frame NMSE `< -30 dB`, SNR difference `< 0.04 dB`, gate difference `< 1e-4` |
| Parameters | the hashes of the exported MEMs equal the hashes of the parameters the RTL actually simulated (`parameter_sha256` in the outer summary) |

Runtime: about 5 minutes of wall clock on an idle workstation (the 12-frame
reference run during packaging took 278.6 s); allow 8-15 minutes when other
Vivado jobs run in parallel on the same machine.
directory (`p/`, `source/`, logs), plus the compiled DPI. The run directory is
ignored by git.

Key artifacts, all inside the run directory:

| Path | Contents |
|---|---|
| `summary.json` (outer) | status, checkpoint hash, frame/bank/traffic configuration, per-MEM parameter hashes |
| `simulation/summary.json` | full verification evidence: architecture, coverage/overlap counters, integer comparisons, PyTorch gates, timing cycles |
| `simulation/model/` | private normalized checkpoint, floating/fixed C++ headers, six MEMs, `export_manifest.json` |
| `simulation/source/` | frozen RTL/TB/IP/DPI snapshot and `source_manifest.json` |
| `simulation/inputs.npy` / `inputs.mem` / `input_manifest.json` | actual frames and their retained-fixture provenance |
| `simulation/maps.txt`, `outputs.csv`, `latency.csv` | RTL layer maps, final H per frame, cycle counts |
| `simulation/python_comparison.json`, `python_integer_comparison.json`, `python_full_integer_comparison.json` | the numeric gates |
| `simulation/simulate.log`, `p/cf_sim.sim/sim_1/behav/xsim/*.log` | simulator logs and command records (`commands.json`) |

## Reference model snapshot (`channel_first/model/`)

`model/` is a frozen export of the **v6 receiver checkpoint** taken from an
earlier validated run: six MEM files, `bnn_params.json`, both C++ parameter
headers, `normalized_checkpoint.pt` and `export_manifest.json`. It documents the
earlier v6 parameter set (the default of the standalone-core and PS-based build
wrappers, `4_fpga/README.md`) and is bound by hashes in the manifest
(development-workspace absolute paths in that historical manifest were replaced
by `<DEVELOPMENT_WORKSPACE>` placeholders).

It is **not** used by `run_rtl_sim.py`: every run re-exports the parameters from
the given `--checkpoint` into its own private directory. Parameter export is
deterministic, and the run records the original checkpoint SHA-256, so
repeating a run with the same `.pt` reproduces the same MEM words. The paper's
TGn-B NMSE/PER numbers and its board runs use the V3 checkpoint
(`2_training/checkpoints/paper_model/model.pt`; parameter files in
`hardware/openwifi-hw-cf2r2/channel_first/model/params_v3/`) and, for Sec. VI-G,
the TGn A-F mixture parameters (`.../params_mixed_af/`); both differ from the v6
snapshot.

## Adaptations relative to the development workspace

The verification sources were written for a larger development workspace. This
package changes only paths and packaging, never the arithmetic or the checks:

* `run.py`/`verify.py`/`verify_stream.py`: `--vivado` defaults to `$env:VIVADO` /
  `$env:CF_VIVADO` / `$env:HWAXI_VIVADO`, else `vivado` on `PATH` (no workstation
  tool path embedded); `default --checkpoint` points at
  `2_training/checkpoints/paper_model/model.pt`.
* `verify.py`: adds the sibling `paper_experiments` package to `sys.path`, reads
  the L-LTF sign metadata from `rtl_cosim/data/lts_vectors_meta.txt`, and
  regenerates the BMG simulation output products before `launch_simulation`.
* `scripts/rtl_checkpoint_export.py`: resolves `paper_experiments` and the
  `tools/rtl_export` helpers relative to `3_simulation/`, keeps the records
  portable (no absolute paths in recorded source hashes), and compares exported
  words against the shipped reference MEM set.
* `scripts/verify_rtl.py`: the historical workspace-root relocation regex now
  matches any drive letter instead of one workstation path; only its `Runner`
  and `tool_args` helpers are used here.
* Only the channel-first scripts needed by `run.py`/`verify.py` are shipped;
  `ce_dpi/` ships sources only (`.a`/`.o` and generated headers come from the
  per-run export).
* `ip/` ships only the 18 `.xci` sources; `hdl/`, `synth/`, `sim/` output
  products are regenerated inside each run.

## Limitations

* The 12 (or more) frames reuse the retained, previously validated CE L-LTF
  records in `openwifi-hw-cf2r2/results/bnn_r/` (their SHA-256 is recorded in
  `input_manifest.json`). Longer runs cycle these records; that tests pipeline
  behaviour and frame isolation, **not** new channel/noise statistics.
* Agreement is established for the exercised inputs between RTL and its
  fixed-point references (bit-exact) and to the FP64 PyTorch model within the
  quoted gates. Fixed-point rounding/saturation remains, so RTL is not
  bit-identical to floating point.
* No board measurement, no timing/resource signoff, no full-PHY PER. The
  `--implement` option of `run.py` (synthesis/place/route) is intentionally not
  exposed by this wrapper; implementation belongs to `4_fpga/`.
* The wrapper needs Windows for the generated batch launchers and relies on the
  Vivado 2025.2 XSim/`xsc` toolset; other Vivado versions are untested.
